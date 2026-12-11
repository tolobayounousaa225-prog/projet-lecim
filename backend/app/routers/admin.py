import csv
import datetime
import io
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc
from sqlalchemy.orm import Session

from .. import audit, models
from ..config import settings
from ..attestations_pdf import generate_membre_attestation_pdf
from ..connexion_log import record_login
from ..database import get_db
from ..deps import (
    require_adhesion_examen_access_web,
    require_activities_access_web,
    require_admin_web,
    require_contact_access_web,
    require_login_web,
    require_news_access_web,
)
from ..email_utils import send_email
from ..login_security import AccountLockedError, authenticate_user
from ..push import send_urgent_news_push
from ..rate_limit import rate_limiter
from ..security import (
    TWO_FACTOR_PENDING_MINUTES,
    create_access_token,
    create_two_factor_pending_token,
    generate_otp_code,
    hash_otp_code,
    hash_password,
    password_policy_error,
    verify_password,
)
from ..security_utils import csv_safe, safe_content_disposition
from .. import storage
from .admin_files import ALLOWED_PHOTO_EXT

router = APIRouter(prefix="/admin", tags=["admin-panel"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

NEWS_IMAGES_DIR = "news"


# ---------- Auth ----------

def issue_session_cookie(
    user: models.User, request: Request, db: Session, redirect_url: str, account_portal: str
) -> RedirectResponse:
    """Accorde la session complète (cookie `access_token`) — appelé soit
    directement après le mot de passe (comptes sans double authentification),
    soit depuis `two_factor.py` une fois le second facteur validé. Centralise
    l'audit et le cookie pour que les deux chemins restent identiques."""
    token = create_access_token(subject=user.email)
    audit.log(db, user, "login", "Connexion", user.id, f"{user.full_name} s'est connecté ({account_portal})")
    record_login(db, user, request)
    db.commit()
    response = RedirectResponse(url=redirect_url, status_code=status.HTTP_303_SEE_OTHER)
    # Le cookie ne doit jamais survivre plus longtemps que le JWT qu'il contient —
    # sinon un utilisateur se croit connecté (cookie présent) alors que le jeton
    # est déjà expiré côté serveur, et se fait déconnecter silencieusement.
    response.set_cookie(
        "access_token", token, httponly=True, samesite="lax",
        secure=not settings.debug,
        max_age=settings.access_token_expire_minutes * 60,
    )
    response.delete_cookie("two_factor_pending")
    return response

@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "admin/login.html", {"error": None})


@router.post("/login", dependencies=[Depends(rate_limiter("login", 20, 600))])
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    portal: str = Form("ben"),
    db: Session = Depends(get_db),
):
    try:
        user = authenticate_user(db, email, password)
    except AccountLockedError as exc:
        return templates.TemplateResponse(
            request,
            "admin/login.html",
            {"error": f"Compte temporairement verrouillé après plusieurs échecs. Réessayez dans {exc.minutes_left} min."},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    if not user:
        return templates.TemplateResponse(
            request,
            "admin/login.html",
            {"error": "Identifiants incorrects."},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    account_portal = (
        "delegation" if user.is_delegation_account
        else "etablissement" if user.is_etablissement_account
        else "ben"
    )
    if portal != account_portal:
        login_template = {
            "delegation": "delegation_login.html",
            "etablissement": "etablissement_login.html",
            "ben": "admin/login.html",
        }[account_portal]
        message = {
            "delegation": "Ce compte doit se connecter depuis l'espace délégations régionales.",
            "etablissement": "Ce compte doit se connecter depuis l'espace établissement.",
            "ben": "Ce compte n'a pas accès à cet espace.",
        }[account_portal]
        return templates.TemplateResponse(
            request,
            login_template,
            {"error": message},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    redirect_url = {"delegation": "/delegation", "etablissement": "/etablissement", "ben": "/admin"}[account_portal]

    if user.requires_two_factor:
        # Mot de passe correct, mais la session complète (cookie access_token)
        # n'est pas encore accordée — la connexion n'est auditée qu'une fois la
        # double authentification elle-même passée (voir two_factor.py), pour
        # ne jamais enregistrer une "connexion" qui échoue ensuite au 2ᵉ facteur.
        code = generate_otp_code()
        send_email(
            user.email,
            "LECIM — Code de vérification",
            f"Bonjour {user.full_name},\n\n"
            f"Voici votre code de connexion : {code}\n\n"
            f"Il est valable {TWO_FACTOR_PENDING_MINUTES} minutes. Si vous n'êtes pas à "
            f"l'origine de cette tentative de connexion, contactez immédiatement le "
            f"secrétariat administratif de la LECIM et changez votre mot de passe.",
        )
        pending_token = create_two_factor_pending_token(subject=user.email, code_hash=hash_otp_code(code))
        response = RedirectResponse(url="/admin/2fa/verify", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            "two_factor_pending", pending_token, httponly=True, samesite="lax",
            secure=not settings.debug,
            max_age=TWO_FACTOR_PENDING_MINUTES * 60,
        )
        return response

    return issue_session_cookie(user, request, db, redirect_url, account_portal)


@router.get("/logout")
def logout():
    response = RedirectResponse(url="/admin/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie("access_token")
    return response


@router.get("/mon-compte/mot-de-passe")
def change_password_page(
    request: Request,
    user: models.User = Depends(require_login_web),
):
    return templates.TemplateResponse(request, "admin/change_password.html", {"admin": user, "active": "mon_compte", "error": None, "success": None})


@router.post("/mon-compte/mot-de-passe")
def change_password_submit(
    request: Request,
    mot_de_passe_actuel: str = Form(...),
    nouveau_mot_de_passe: str = Form(...),
    confirmation: str = Form(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    error = None
    if not verify_password(mot_de_passe_actuel, user.hashed_password):
        error = "Mot de passe actuel incorrect."
    elif nouveau_mot_de_passe != confirmation:
        error = "Les deux mots de passe ne correspondent pas."
    else:
        error = password_policy_error(nouveau_mot_de_passe)

    if error:
        return templates.TemplateResponse(
            request,
            "admin/change_password.html",
            {"admin": user, "active": "mon_compte", "error": error, "success": None},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user.hashed_password = hash_password(nouveau_mot_de_passe)
    db.query(models.PasswordResetRequest).filter(
        models.PasswordResetRequest.user_id == user.id, models.PasswordResetRequest.used.is_(False)
    ).update({"used": True, "temp_password": None})
    audit.log(db, user, "update", "Mot de passe", user.id, f"{user.full_name} a changé son mot de passe")
    db.commit()
    return templates.TemplateResponse(
        request,
        "admin/change_password.html",
        {"admin": user, "active": "mon_compte", "error": None, "success": "Mot de passe mis à jour."},
    )


@router.get("/attestation/pdf")
def attestation_membre_pdf(
    user: models.User = Depends(require_login_web),
):
    pdf_bytes = generate_membre_attestation_pdf(user)
    filename = f"attestation_appartenance_{user.id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- Dashboard ----------

@router.get("")
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    counts = {}
    if user.can_manage_reunions:
        counts["reunions"] = db.query(models.Reunion).count()
    if user.can_manage_membres:
        counts["membres"] = db.query(models.Membre).count()
    if user.can_manage_documents:
        counts["documents"] = db.query(models.Document).count()
    if user.can_manage_photos:
        counts["photos"] = db.query(models.Photo).count()
    if user.can_manage_news:
        counts["news"] = db.query(models.NewsPost).count()
    if user.can_manage_activities:
        counts["activities"] = db.query(models.Activity).count()
    if user.can_manage_contact:
        counts["messages"] = db.query(models.ContactMessage).count()
        counts["unread_messages"] = (
            db.query(models.ContactMessage).filter(models.ContactMessage.is_read.is_(False)).count()
        )
    if user.can_examine_adhesions:
        counts["nouvelles_adhesion_requests"] = (
            db.query(models.AdhesionRequest).filter(models.AdhesionRequest.etat_demande == "nouvelle").count()
        )
    if user.is_admin:
        counts["users"] = db.query(models.User).count()

    has_any_module = bool(counts) or user.can_manage_finances

    unread_notifications = (
        db.query(models.Notification)
        .filter(models.Notification.user_id == user.id, models.Notification.is_read.is_(False))
        .order_by(models.Notification.created_at.desc())
        .all()
    )

    ma_carte = (
        db.query(models.CarteMembre)
        .filter(models.CarteMembre.user_id == user.id)
        .order_by(models.CarteMembre.date_soumission.desc())
        .first()
    )

    hour = datetime.datetime.now().hour
    greeting = "Bonjour" if 5 <= hour < 18 else "Bonsoir"

    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        {
            "admin": user,
            "counts": counts,
            "has_any_module": has_any_module,
            "unread_notifications": unread_notifications,
            "ma_carte": ma_carte,
            "greeting": greeting,
            "active": "dashboard",
        },
    )


# ---------- News ----------

@router.get("/news")
def news_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_news_access_web),
):
    items = db.query(models.NewsPost).order_by(desc(models.NewsPost.published_at)).all()
    return templates.TemplateResponse(
        request,
        "admin/news_list.html",
        {"admin": user, "items": items, "active": "news"},
    )


@router.get("/news/new")
def news_new_form(
    request: Request,
    user: models.User = Depends(require_news_access_web),
):
    return templates.TemplateResponse(
        request,
        "admin/news_form.html",
        {
            "admin": user,
            "item": None,
            "today": datetime.date.today(),
            "active": "news",
        },
    )


@router.post("/news/new")
async def news_create(
    request: Request,
    title: str = Form(...),
    excerpt: str = Form(...),
    content: str = Form(""),
    published_at: datetime.date = Form(...),
    is_published: bool = Form(False),
    is_urgent: bool = Form(False),
    image: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_news_access_web),
):
    if len(title.strip()) < 3 or len(excerpt.strip()) < 3:
        return templates.TemplateResponse(
            request,
            "admin/news_form.html",
            {
                "admin": user,
                "item": None,
                "today": datetime.date.today(),
                "active": "news",
                "error": "Le titre et le résumé doivent contenir au moins 3 caractères.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    image_path = None
    if image is not None and image.filename:
        try:
            stored_name, _ = await storage.save_upload(db, image, NEWS_IMAGES_DIR, ALLOWED_PHOTO_EXT)
            image_path = f"news/{stored_name}"
        except ValueError as exc:
            return templates.TemplateResponse(
                request,
                "admin/news_form.html",
                {
                    "admin": user,
                    "item": None,
                    "today": datetime.date.today(),
                    "active": "news",
                    "error": str(exc),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

    news = models.NewsPost(
        title=title,
        excerpt=excerpt,
        content=content,
        published_at=published_at,
        is_published=is_published,
        is_urgent=is_urgent,
        image_path=image_path,
    )
    db.add(news)
    db.commit()
    if news.is_published and news.is_urgent and not news.push_sent_at:
        send_urgent_news_push(db, news)
        news.push_sent_at = datetime.datetime.utcnow()
        db.commit()
    return RedirectResponse(url="/admin/news", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/news/{news_id}/edit")
def news_edit_form(
    news_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_news_access_web),
):
    item = db.get(models.NewsPost, news_id)
    if not item:
        return RedirectResponse(url="/admin/news", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/news_form.html",
        {"admin": user, "item": item, "active": "news"},
    )


@router.post("/news/{news_id}/edit")
async def news_update(
    news_id: int,
    request: Request,
    title: str = Form(...),
    excerpt: str = Form(...),
    content: str = Form(""),
    published_at: datetime.date = Form(...),
    is_published: bool = Form(False),
    is_urgent: bool = Form(False),
    image: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_news_access_web),
):
    news = db.get(models.NewsPost, news_id)
    if news and (len(title.strip()) < 3 or len(excerpt.strip()) < 3):
        return templates.TemplateResponse(
            request,
            "admin/news_form.html",
            {
                "admin": user,
                "item": news,
                "active": "news",
                "error": "Le titre et le résumé doivent contenir au moins 3 caractères.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if news:
        if image is not None and image.filename:
            try:
                stored_name, _ = await storage.save_upload(db, image, NEWS_IMAGES_DIR, ALLOWED_PHOTO_EXT)
            except ValueError as exc:
                return templates.TemplateResponse(
                    request,
                    "admin/news_form.html",
                    {"admin": user, "item": news, "active": "news", "error": str(exc)},
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            storage.delete_stored_file(db, news.image_path)
            news.image_path = f"news/{stored_name}"

        news.title = title
        news.excerpt = excerpt
        news.content = content
        news.published_at = published_at
        news.is_published = is_published
        news.is_urgent = is_urgent
        db.commit()
        if news.is_published and news.is_urgent and not news.push_sent_at:
            send_urgent_news_push(db, news)
            news.push_sent_at = datetime.datetime.utcnow()
            db.commit()
    return RedirectResponse(url="/admin/news", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/news/{news_id}/delete")
def news_delete(
    news_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_news_access_web),
):
    news = db.get(models.NewsPost, news_id)
    if news:
        storage.delete_stored_file(db, news.image_path)
        db.delete(news)
        db.commit()
    return RedirectResponse(url="/admin/news", status_code=status.HTTP_303_SEE_OTHER)


# ---------- Activities ----------

@router.get("/activities")
def activities_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    items = db.query(models.Activity).order_by(models.Activity.event_date).all()
    return templates.TemplateResponse(
        request,
        "admin/activities_list.html",
        {"admin": user, "items": items, "active": "activities"},
    )


@router.get("/activities/new")
def activities_new_form(
    request: Request,
    user: models.User = Depends(require_activities_access_web),
):
    return templates.TemplateResponse(
        request,
        "admin/activities_form.html",
        {"admin": user, "item": None, "active": "activities"},
    )


@router.post("/activities/new")
def activities_create(
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    event_date: datetime.date = Form(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    if len(title.strip()) < 3 or len(description.strip()) < 3:
        return templates.TemplateResponse(
            request,
            "admin/activities_form.html",
            {
                "admin": user,
                "item": None,
                "active": "activities",
                "error": "Le titre et la description doivent contenir au moins 3 caractères.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    activity = models.Activity(title=title, description=description, event_date=event_date)
    db.add(activity)
    db.commit()
    return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/activities/{activity_id}/edit")
def activities_edit_form(
    activity_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    item = db.get(models.Activity, activity_id)
    if not item:
        return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/activities_form.html",
        {"admin": user, "item": item, "active": "activities"},
    )


@router.post("/activities/{activity_id}/edit")
def activities_update(
    activity_id: int,
    request: Request,
    title: str = Form(...),
    description: str = Form(...),
    event_date: datetime.date = Form(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    activity = db.get(models.Activity, activity_id)
    if activity and (len(title.strip()) < 3 or len(description.strip()) < 3):
        activity.title = title
        activity.description = description
        activity.event_date = event_date
        return templates.TemplateResponse(
            request,
            "admin/activities_form.html",
            {
                "admin": user,
                "item": activity,
                "active": "activities",
                "error": "Le titre et la description doivent contenir au moins 3 caractères.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if activity:
        activity.title = title
        activity.description = description
        activity.event_date = event_date
        db.commit()
    return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/activities/{activity_id}/delete")
def activities_delete(
    activity_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    activity = db.get(models.Activity, activity_id)
    if activity:
        db.delete(activity)
        db.commit()
    return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/activities/{activity_id}/inscriptions")
def activities_inscriptions(
    activity_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    activity = db.get(models.Activity, activity_id)
    if not activity:
        return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)
    items = (
        db.query(models.ActivityInscription)
        .filter(models.ActivityInscription.activity_id == activity_id)
        .order_by(models.ActivityInscription.created_at)
        .all()
    )
    return templates.TemplateResponse(
        request,
        "admin/activity_inscriptions.html",
        {"admin": user, "activity": activity, "items": items, "active": "activities"},
    )


@router.get("/activities/{activity_id}/inscriptions.csv")
def activities_inscriptions_csv(
    activity_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_activities_access_web),
):
    activity = db.get(models.Activity, activity_id)
    if not activity:
        return RedirectResponse(url="/admin/activities", status_code=status.HTTP_303_SEE_OTHER)
    items = (
        db.query(models.ActivityInscription)
        .filter(models.ActivityInscription.activity_id == activity_id)
        .order_by(models.ActivityInscription.created_at)
        .all()
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Nom", "Téléphone", "E-mail", "Établissement", "Inscrit le"])
    for item in items:
        writer.writerow([
            csv_safe(item.nom), csv_safe(item.telephone or ""), csv_safe(item.email or ""), csv_safe(item.etablissement or ""),
            item.created_at.strftime("%d/%m/%Y %H:%M"),
        ])
    filename = safe_content_disposition(f"inscriptions-{activity.title[:40]}.csv".replace("/", "-"), "inscriptions.csv")
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- Messages ----------

@router.get("/messages")
def messages_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_contact_access_web),
):
    items = db.query(models.ContactMessage).order_by(desc(models.ContactMessage.created_at)).all()
    return templates.TemplateResponse(
        request,
        "admin/messages_list.html",
        {"admin": user, "items": items, "active": "messages"},
    )


@router.post("/messages/{message_id}/read")
def message_mark_read(
    message_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_contact_access_web),
):
    message = db.get(models.ContactMessage, message_id)
    if message:
        message.is_read = True
        db.commit()
    return RedirectResponse(url="/admin/messages", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/messages/{message_id}/delete")
def message_delete(
    message_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_contact_access_web),
):
    message = db.get(models.ContactMessage, message_id)
    if message:
        db.delete(message)
        db.commit()
    return RedirectResponse(url="/admin/messages", status_code=status.HTTP_303_SEE_OTHER)


# ---------- Demandes d'adhésion ----------

@router.get("/adhesion-requests")
def adhesion_requests_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_adhesion_examen_access_web),
):
    items = db.query(models.AdhesionRequest).order_by(desc(models.AdhesionRequest.created_at)).all()
    return templates.TemplateResponse(
        request,
        "admin/adhesion_requests_list.html",
        {"admin": user, "items": items, "active": "adhesion_requests"},
    )


@router.get("/adhesion-requests/historique-delegations")
def adhesion_historique_delegations(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_adhesion_examen_access_web),
):
    """Vue consolidée des avis donnés par chaque délégation sur les demandes
    d'adhésion — permet au BEN de repérer les écarts (une délégation qui
    rejette systématiquement, ou au contraire ne filtre jamais rien) plutôt
    que de ne voir chaque avis qu'isolément, demande par demande."""
    decisions = (
        db.query(models.AdhesionRequest)
        .filter(models.AdhesionRequest.delegation_avis.isnot(None))
        .order_by(desc(models.AdhesionRequest.delegation_avis_at))
        .all()
    )
    par_delegation: dict[int, dict] = {}
    for d in decisions:
        if not d.delegation_id:
            continue
        entry = par_delegation.setdefault(
            d.delegation_id, {"delegation": d.delegation, "favorable": 0, "defavorable": 0, "decisions": []}
        )
        entry[d.delegation_avis] += 1
        entry["decisions"].append(d)

    groupes = sorted(par_delegation.values(), key=lambda e: e["delegation"].nom if e["delegation"] else "")
    return templates.TemplateResponse(
        request,
        "admin/adhesion_historique_delegations.html",
        {"admin": user, "groupes": groupes, "active": "adhesion_requests"},
    )


@router.get("/adhesion-requests/{request_id}")
def adhesion_request_detail(
    request_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_adhesion_examen_access_web),
):
    item = db.get(models.AdhesionRequest, request_id)
    if not item:
        return RedirectResponse(url="/admin/adhesion-requests", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/adhesion_request_detail.html",
        {
            "admin": user,
            "item": item,
            "active": "adhesion_requests",
            "cycles": models.ADHESION_CYCLES,
            "proprietes": models.ADHESION_PROPRIETES,
            "etats": models.ADHESION_ETATS,
            "avis_labels": models.ADHESION_AVIS,
        },
    )


@router.post("/adhesion-requests/{request_id}/examen")
def adhesion_request_examen(
    request_id: int,
    etat_demande: str = Form(...),
    cycle: str = Form(""),
    type_enseignement: str = Form(""),
    nombre_classes: str = Form(""),
    nombre_garcons: str = Form(""),
    nombre_filles: str = Form(""),
    propriete_terrain: str = Form(""),
    superficie_m2: str = Form(""),
    agree: str = Form(""),
    numero_agrement: str = Form(""),
    date_adhesion: str = Form(""),
    notes_examen: str = Form(""),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_adhesion_examen_access_web),
):
    item = db.get(models.AdhesionRequest, request_id)
    if not item:
        return RedirectResponse(url="/admin/adhesion-requests", status_code=status.HTTP_303_SEE_OTHER)
    if item.delegation_avis == "defavorable":
        # Deja rejetee par la delegation : verrou cote serveur en plus du
        # formulaire masque cote template, pour ne jamais revenir dessus
        # au BEN par une requete manuelle.
        return RedirectResponse(url=f"/admin/adhesion-requests/{request_id}", status_code=status.HTTP_303_SEE_OTHER)

    def _int_or_none(v: str) -> int | None:
        return int(v) if v.strip().isdigit() else None

    if etat_demande in models.ADHESION_ETATS:
        item.etat_demande = etat_demande
    if cycle:
        item.cycle = cycle
    if type_enseignement:
        item.type_enseignement = type_enseignement
    if propriete_terrain:
        item.propriete_terrain = propriete_terrain
    item.nombre_classes = _int_or_none(nombre_classes)
    item.nombre_garcons = _int_or_none(nombre_garcons)
    item.nombre_filles = _int_or_none(nombre_filles)
    item.superficie_m2 = _int_or_none(superficie_m2)
    item.agree = agree == "oui" if agree else None
    item.numero_agrement = numero_agrement or None
    item.notes_examen = notes_examen or None
    if date_adhesion:
        item.date_adhesion = datetime.date.fromisoformat(date_adhesion)

    now = datetime.datetime.utcnow()
    if item.examinee_par_id is None:
        item.examinee_par_id = user.id
        item.examinee_at = now

    if etat_demande == "validee":
        item.valide_par_id = user.id
        item.valide_at = now
        if not item.date_adhesion:
            item.date_adhesion = now.date()

        if item.etablissement_cree_id is None:
            # Cree directement la fiche etablissement a partir de la demande,
            # plutot que de laisser les finances la ressaisir a la main — et
            # rattache au passage la delegation choisie par le demandeur
            # (c'est le seul endroit du code qui renseigne ce lien).
            etablissement = models.Etablissement(
                nom=item.nom_etablissement,
                directeur_nom=item.nom_directeur,
                contact_telephone=item.telephone,
                contact_email=item.email or None,
                bureau_local=item.localite,
                region=item.delegation.region if item.delegation else None,
                delegation_id=item.delegation_id,
                date_adhesion=item.date_adhesion,
            )
            db.add(etablissement)
            db.flush()
            item.etablissement_cree_id = etablissement.id
            audit.log(
                db, user, "create", "Établissement", etablissement.id,
                f"Créé automatiquement depuis la demande d'adhésion de {item.nom_etablissement}",
            )

        if item.email:
            send_email(
                item.email,
                "Votre adhésion à la LECIM est validée",
                "Bonjour,\n\n"
                f"Votre demande d'adhésion ({item.code_demande}) a été validée par la LECIM.\n"
                "Merci de vous présenter au siège de la LECIM (Abobo PK18, Abidjan) pour le "
                "retrait de votre certificat et la suite des formalités.\n\n"
                "Cordialement,\nLe secrétariat LECIM",
            )

    db.commit()
    return RedirectResponse(url=f"/admin/adhesion-requests/{request_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/adhesion-requests/{request_id}/delete")
def adhesion_request_delete(
    request_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_adhesion_examen_access_web),
):
    item = db.get(models.AdhesionRequest, request_id)
    if item:
        db.delete(item)
        db.commit()
    return RedirectResponse(url="/admin/adhesion-requests", status_code=status.HTTP_303_SEE_OTHER)
