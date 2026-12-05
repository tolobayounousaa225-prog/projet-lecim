import datetime
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, models, storage
from ..card_pdf import generate_card_pdf, generate_card_pdf_recto, generate_card_pdf_verso
from ..database import get_db
from ..deps import require_cartes_gestion_web, require_login_web
from ..notifications import notify, notify_cartes_gestionnaires
from .admin_files import ALLOWED_PHOTO_EXT

router = APIRouter(prefix="/admin", tags=["admin-cartes"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

CARTES_PHOTOS_DIR = "cartes_photos"


def _next_numero_carte(db: Session, is_delegation: bool = False) -> str:
    """Génère un numéro de carte imprévisible (espace aléatoire, pas un compteur
    séquentiel) — un numéro devinable permettrait d'énumérer /verify/{numero}/photo
    et d'aspirer les photos/noms de tous les membres. La contrainte d'unicité en
    base (numero_carte) est le filet de sécurité final contre toute collision.

    Préfixe distinct pour les présidents de délégation (LECIM-DEL-...) afin que
    leur numéro de carte ne puisse pas être confondu avec ceux du Bureau
    Exécutif National (LECIM-...)."""
    prefix = "LECIM-DEL-" if is_delegation else "LECIM-"
    for _ in range(10):
        candidate = f"{prefix}{secrets.token_hex(4).upper()}"
        exists = db.query(models.CarteMembre.id).filter(models.CarteMembre.numero_carte == candidate).first()
        if not exists:
            return candidate
    raise RuntimeError("Impossible de générer un numéro de carte disponible")


# Memes limites que les colonnes de cartes_membres (models.py) — sans ce controle,
# un champ trop long declenche un StringDataRightTruncation non rattrape par
# psycopg2 (500 brut), exactement comme le bug deja corrige sur le formulaire
# "membre de delegation" (delegation_portal.py).
_CARTE_FIELD_LIMITS = {
    "Nom complet": ("full_name", 255),
    "Lieu de naissance": ("lieu_naissance", 255),
    "Ville": ("ville", 255),
    "Téléphone": ("telephone", 50),
    "N° CNI": ("cni_numero", 50),
    "Adresse": ("adresse", 255),
    "Contact d'urgence (nom)": ("contact_urgence_nom", 255),
    "Contact d'urgence (téléphone)": ("contact_urgence_telephone", 50),
    "E-mail personnel": ("email_personnel", 255),
}


def _carte_field_too_long(**champs: str) -> str | None:
    """Retourne un message d'erreur si un champ depasse sa limite en base,
    sinon None. `champs` est passe par nom de colonne (cf. _CARTE_FIELD_LIMITS)."""
    for label, (key, limit) in _CARTE_FIELD_LIMITS.items():
        value = champs.get(key)
        if value and len(value) > limit:
            return f"« {label} » dépasse la longueur autorisée ({limit} caractères)."
    return None


# Echeance commune a toutes les cartes (pas un decompte de N annees depuis la
# delivrance) — alignee sur le prochain cycle de renouvellement de la LECIM.
# N'affiche que le mois et l'annee sur la carte (voir card_pdf.py), cette date
# precise ne sert qu'a la comparaison d'expiration (verify.py).
CARTE_DATE_VALIDITE = datetime.date(2028, 4, 30)


def _date_validite_carte() -> datetime.date:
    return CARTE_DATE_VALIDITE


# ---------- Espace personnel : ma carte ----------

@router.get("/cartes/mine")
def carte_mine(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    carte = (
        db.query(models.CarteMembre)
        .filter(models.CarteMembre.user_id == user.id)
        .order_by(models.CarteMembre.date_soumission.desc())
        .first()
    )
    can_request = carte is None or carte.status == "rejetee"
    return templates.TemplateResponse(
        request,
        "admin/carte_mine.html",
        {
            "admin": user,
            "carte": carte,
            "can_request": can_request,
            "today": datetime.date.today(),
            "active": "carte_mine",
            "error": None,
        },
    )


@router.post("/cartes/mine/new")
async def carte_mine_create(
    request: Request,
    full_name: str = Form(...),
    date_naissance: str = Form(""),
    lieu_naissance: str = Form(""),
    ville: str = Form(""),
    adresse: str = Form(""),
    telephone: str = Form(""),
    cni_numero: str = Form(""),
    contact_urgence_nom: str = Form(""),
    contact_urgence_telephone: str = Form(""),
    email_personnel: str = Form(""),
    photo: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    existing = (
        db.query(models.CarteMembre)
        .filter(models.CarteMembre.user_id == user.id)
        .order_by(models.CarteMembre.date_soumission.desc())
        .first()
    )
    if existing is not None and existing.status != "rejetee":
        # Une demande est déjà en cours ou aboutie : pas de nouvelle soumission tant
        # qu'elle n'a pas été rejetée (cohérent avec l'affichage du formulaire).
        return RedirectResponse(url="/admin/cartes/mine", status_code=status.HTTP_303_SEE_OTHER)

    def _mine_error(message: str):
        return templates.TemplateResponse(
            request,
            "admin/carte_mine.html",
            {
                "admin": user,
                "carte": None,
                "can_request": True,
                "today": datetime.date.today(),
                "active": "carte_mine",
                "error": message,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    too_long = _carte_field_too_long(
        full_name=full_name, lieu_naissance=lieu_naissance, ville=ville, telephone=telephone,
        cni_numero=cni_numero, adresse=adresse, contact_urgence_nom=contact_urgence_nom,
        contact_urgence_telephone=contact_urgence_telephone, email_personnel=email_personnel,
    )
    if too_long:
        return _mine_error(too_long)

    photo_path = None
    if photo is not None and photo.filename:
        try:
            stored_name, _original = await storage.save_upload(db, photo, CARTES_PHOTOS_DIR, ALLOWED_PHOTO_EXT)
            photo_path = f"cartes_photos/{stored_name}"
        except ValueError as exc:
            return _mine_error(str(exc))

    carte = models.CarteMembre(
        user_id=user.id,
        full_name_snapshot=full_name,
        photo_path=photo_path,
        date_naissance=datetime.date.fromisoformat(date_naissance) if date_naissance else None,
        lieu_naissance=lieu_naissance or None,
        ville=ville or None,
        adresse=adresse or None,
        telephone=telephone or None,
        cni_numero=cni_numero or None,
        contact_urgence_nom=contact_urgence_nom or None,
        contact_urgence_telephone=contact_urgence_telephone or None,
        email_personnel=email_personnel or None,
        status="soumise",
    )
    db.add(carte)
    notify_cartes_gestionnaires(
        db,
        f"Nouvelle demande de carte de membre de {user.full_name} ({user.poste_label}).",
        link="/admin/cartes",
    )
    db.commit()
    return RedirectResponse(url="/admin/cartes/mine", status_code=status.HTTP_303_SEE_OTHER)


# ---------- Gestion des cartes (secrétaire administratif) ----------

@router.get("/cartes/new")
def carte_new_form(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    # Comptes du Bureau Exécutif National uniquement — les présidents de délégation
    # ont leur propre espace dédié (voir /admin/cartes/delegations/new) pour ne pas
    # les mélanger avec les membres nationaux dans cette liste.
    candidats = (
        db.query(models.User)
        .filter(models.User.etablissement_id.is_(None), models.User.delegation_id.is_(None))
        .order_by(models.User.full_name)
        .all()
    )
    return templates.TemplateResponse(
        request,
        "admin/carte_nouvelle.html",
        {"admin": user, "candidats": candidats, "active": "cartes", "error": None},
    )


@router.post("/cartes/new")
async def carte_new_create(
    request: Request,
    user_id: int = Form(...),
    full_name: str = Form(...),
    date_naissance: str = Form(""),
    ville: str = Form(""),
    adresse: str = Form(""),
    telephone: str = Form(""),
    cni_numero: str = Form(""),
    contact_urgence_nom: str = Form(""),
    contact_urgence_telephone: str = Form(""),
    email_personnel: str = Form(""),
    photo: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    """Création directe d'une carte par le secrétariat (président, délégué...),
    sans attendre que la personne la demande elle-même — contrairement à
    `carte_mine_create`, celle-ci est immédiatement validée (le secrétariat qui
    la crée est de facto celui qui l'aurait validée de toute façon)."""

    def _form_error(message: str):
        candidats = (
            db.query(models.User)
            .filter(models.User.etablissement_id.is_(None), models.User.delegation_id.is_(None))
            .order_by(models.User.full_name)
            .all()
        )
        return templates.TemplateResponse(
            request,
            "admin/carte_nouvelle.html",
            {"admin": user, "candidats": candidats, "active": "cartes", "error": message},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    target = db.get(models.User, user_id)
    if not target:
        return _form_error("Compte introuvable.")

    existing = (
        db.query(models.CarteMembre)
        .filter(models.CarteMembre.user_id == target.id)
        .order_by(models.CarteMembre.date_soumission.desc())
        .first()
    )
    if existing is not None and existing.status != "rejetee":
        return _form_error(f"{target.full_name} a déjà une carte en cours ou délivrée.")

    too_long = _carte_field_too_long(
        full_name=full_name, ville=ville, telephone=telephone, cni_numero=cni_numero,
        adresse=adresse, contact_urgence_nom=contact_urgence_nom,
        contact_urgence_telephone=contact_urgence_telephone, email_personnel=email_personnel,
    )
    if too_long:
        return _form_error(too_long)

    photo_path = None
    if photo is not None and photo.filename:
        try:
            stored_name, _original = await storage.save_upload(db, photo, CARTES_PHOTOS_DIR, ALLOWED_PHOTO_EXT)
            photo_path = f"cartes_photos/{stored_name}"
        except ValueError as exc:
            return _form_error(str(exc))
    # Cette creation valide immediatement la carte (pas de brouillon "soumise")
    # — une carte officielle sans photo est inutilisable a l'impression.
    if not photo_path:
        return _form_error("La photo est obligatoire pour créer une carte.")

    carte = models.CarteMembre(
        user_id=target.id,
        full_name_snapshot=full_name,
        photo_path=photo_path,
        date_naissance=datetime.date.fromisoformat(date_naissance) if date_naissance else None,
        ville=ville or None,
        adresse=adresse or None,
        telephone=telephone or None,
        cni_numero=cni_numero or None,
        contact_urgence_nom=contact_urgence_nom or None,
        contact_urgence_telephone=contact_urgence_telephone or None,
        email_personnel=email_personnel or None,
        status="validee",
        numero_carte=_next_numero_carte(db),
        date_validation=datetime.datetime.utcnow(),
        date_validite=_date_validite_carte(),
        validated_by_id=user.id,
    )
    db.add(carte)
    db.flush()
    notify(
        db, target.id,
        "Une carte de membre a été créée pour vous par le secrétariat — elle est prête.",
        link="/admin/cartes/mine",
    )
    audit.log(
        db, user, "create", "Carte de membre", carte.id,
        f"A créé et validé directement la carte de {target.full_name} ({target.poste_label})",
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _form_error("Conflit sur le numéro de carte généré — veuillez réessayer.")
    return RedirectResponse(url=f"/admin/cartes/{carte.id}", status_code=status.HTTP_303_SEE_OTHER)


# ---------- Espace dédié : cartes des présidents de délégation régionale ----------
# Numéro de carte prefixé différemment (LECIM-DEL-...) pour ne jamais être
# confondu avec un numéro du Bureau Exécutif National (LECIM-...).

def _delegation_titulaires_candidats(db: Session) -> list[models.User]:
    return (
        db.query(models.User)
        .filter(models.User.delegation_id.isnot(None), models.User.is_delegation_titulaire.is_(True))
        .order_by(models.User.full_name)
        .all()
    )


@router.get("/cartes/delegations/new")
def carte_delegation_new_form(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    return templates.TemplateResponse(
        request,
        "admin/carte_nouvelle_delegation.html",
        {"admin": user, "candidats": _delegation_titulaires_candidats(db), "active": "cartes", "error": None},
    )


@router.post("/cartes/delegations/new")
async def carte_delegation_new_create(
    request: Request,
    user_id: int = Form(...),
    full_name: str = Form(...),
    date_naissance: str = Form(""),
    lieu_naissance: str = Form(""),
    ville: str = Form(""),
    adresse: str = Form(""),
    telephone: str = Form(""),
    cni_numero: str = Form(""),
    contact_urgence_nom: str = Form(""),
    contact_urgence_telephone: str = Form(""),
    email_personnel: str = Form(""),
    photo: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    """Même principe que carte_new_create, mais restreint aux titulaires de
    délégation (présidents de délégation régionale) — espace dédié demandé pour
    ne pas les mélanger avec les comptes du Bureau Exécutif National."""

    def _form_error(message: str):
        return templates.TemplateResponse(
            request,
            "admin/carte_nouvelle_delegation.html",
            {"admin": user, "candidats": _delegation_titulaires_candidats(db), "active": "cartes", "error": message},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    target = db.get(models.User, user_id)
    if not target or not target.delegation_id or not target.is_delegation_titulaire:
        return _form_error("Compte introuvable ou n'est pas un président de délégation.")

    existing = (
        db.query(models.CarteMembre)
        .filter(models.CarteMembre.user_id == target.id)
        .order_by(models.CarteMembre.date_soumission.desc())
        .first()
    )
    if existing is not None and existing.status != "rejetee":
        return _form_error(f"{target.full_name} a déjà une carte en cours ou délivrée.")

    too_long = _carte_field_too_long(
        full_name=full_name, lieu_naissance=lieu_naissance, ville=ville, telephone=telephone,
        cni_numero=cni_numero, adresse=adresse, contact_urgence_nom=contact_urgence_nom,
        contact_urgence_telephone=contact_urgence_telephone, email_personnel=email_personnel,
    )
    if too_long:
        return _form_error(too_long)

    photo_path = None
    if photo is not None and photo.filename:
        try:
            stored_name, _original = await storage.save_upload(db, photo, CARTES_PHOTOS_DIR, ALLOWED_PHOTO_EXT)
            photo_path = f"cartes_photos/{stored_name}"
        except ValueError as exc:
            return _form_error(str(exc))
    # Cette creation valide immediatement la carte (pas de brouillon "soumise")
    # — une carte officielle sans photo est inutilisable a l'impression (cas
    # reel constate : une carte de president de delegation validee sans photo,
    # imprimable avec un simple cercle gris "PHOTO" a la place du visage).
    if not photo_path:
        return _form_error("La photo est obligatoire pour créer une carte.")

    carte = models.CarteMembre(
        user_id=target.id,
        full_name_snapshot=full_name,
        photo_path=photo_path,
        date_naissance=datetime.date.fromisoformat(date_naissance) if date_naissance else None,
        lieu_naissance=lieu_naissance or None,
        ville=ville or None,
        adresse=adresse or None,
        telephone=telephone or None,
        cni_numero=cni_numero or None,
        contact_urgence_nom=contact_urgence_nom or None,
        contact_urgence_telephone=contact_urgence_telephone or None,
        email_personnel=email_personnel or None,
        status="validee",
        numero_carte=_next_numero_carte(db, is_delegation=True),
        date_validation=datetime.datetime.utcnow(),
        date_validite=_date_validite_carte(),
        validated_by_id=user.id,
    )
    db.add(carte)
    db.flush()
    notify(
        db, target.id,
        "Une carte de membre a été créée pour vous par le secrétariat — elle est prête.",
        link="/admin/cartes/mine",
    )
    audit.log(
        db, user, "create", "Carte de membre", carte.id,
        f"A créé et validé directement la carte de {target.full_name} ({target.poste_label})",
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _form_error("Conflit sur le numéro de carte généré — veuillez réessayer.")
    return RedirectResponse(url=f"/admin/cartes/{carte.id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/cartes")
def cartes_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    items = db.query(models.CarteMembre).order_by(models.CarteMembre.date_soumission.desc()).all()
    items_ben = [i for i in items if not i.user.delegation_id]
    items_delegations = [i for i in items if i.user.delegation_id]
    return templates.TemplateResponse(
        request,
        "admin/cartes_gestion_list.html",
        {"admin": user, "items_ben": items_ben, "items_delegations": items_delegations, "active": "cartes"},
    )


@router.get("/cartes/{carte_id}")
def carte_detail(
    carte_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/carte_detail.html",
        {"admin": user, "carte": carte, "active": "cartes"},
    )


@router.get("/cartes/{carte_id}/edit")
def carte_edit_form(
    carte_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/carte_edit.html",
        {"admin": user, "carte": carte, "active": "cartes", "error": None},
    )


@router.post("/cartes/{carte_id}/edit")
async def carte_edit_submit(
    carte_id: int,
    request: Request,
    full_name: str = Form(...),
    date_naissance: str = Form(""),
    lieu_naissance: str = Form(""),
    ville: str = Form(""),
    adresse: str = Form(""),
    telephone: str = Form(""),
    cni_numero: str = Form(""),
    contact_urgence_nom: str = Form(""),
    contact_urgence_telephone: str = Form(""),
    email_personnel: str = Form(""),
    photo: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    """Correction par le secretariat d'une information saisie par le demandeur
    (ex. photo d'une autre personne televersee par erreur) — modifie la demande
    en place, quel que soit son statut ; a l'admin de retelecharger le PDF si la
    carte etait deja validee/imprimee."""
    carte = db.get(models.CarteMembre, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)

    def _edit_error(message: str):
        return templates.TemplateResponse(
            request,
            "admin/carte_edit.html",
            {"admin": user, "carte": carte, "active": "cartes", "error": message},
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    too_long = _carte_field_too_long(
        full_name=full_name, lieu_naissance=lieu_naissance, ville=ville, telephone=telephone,
        cni_numero=cni_numero, adresse=adresse, contact_urgence_nom=contact_urgence_nom,
        contact_urgence_telephone=contact_urgence_telephone, email_personnel=email_personnel,
    )
    if too_long:
        return _edit_error(too_long)

    if photo is not None and photo.filename:
        try:
            stored_name, _original = await storage.save_upload(db, photo, CARTES_PHOTOS_DIR, ALLOWED_PHOTO_EXT)
        except ValueError as exc:
            return _edit_error(str(exc))
        storage.delete_stored_file(db, carte.photo_path)
        carte.photo_path = f"{CARTES_PHOTOS_DIR}/{stored_name}"

    carte.full_name_snapshot = full_name
    carte.date_naissance = datetime.date.fromisoformat(date_naissance) if date_naissance else None
    carte.lieu_naissance = lieu_naissance or None
    carte.ville = ville or None
    carte.adresse = adresse or None
    carte.telephone = telephone or None
    carte.cni_numero = cni_numero or None
    carte.contact_urgence_nom = contact_urgence_nom or None
    carte.contact_urgence_telephone = contact_urgence_telephone or None
    carte.email_personnel = email_personnel or None

    audit.log(
        db, user, "update", "Carte de membre", carte.id,
        f"A corrige les informations de la carte de {carte.full_name_snapshot}",
    )
    db.commit()
    return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/cartes/{carte_id}/photo")
def carte_photo(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte or not carte.photo_path:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    if not (user.is_admin or user.can_manage_cartes or user.id == carte.user_id):
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    stored = storage.get_stored_file(db, carte.photo_path)
    if not stored:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    return Response(content=stored.data, media_type=stored.content_type)


@router.post("/cartes/{carte_id}/valider")
def carte_valider(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if carte and carte.status == "soumise" and not carte.photo_path:
        # Une carte officielle sans photo est inutilisable a l'impression —
        # le demandeur a pu soumettre sans en joindre une (champ optionnel sur
        # `carte_mine_create`) ; a l'admin de la corriger via "Modifier" avant
        # de valider.
        notify(
            db, user.id,
            f"Impossible de valider la carte de {carte.full_name_snapshot} : aucune photo n'est jointe. "
            "Ajoutez-en une via « Modifier » avant de valider.",
            link=f"/admin/cartes/{carte_id}",
        )
        db.commit()
        return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)
    if carte and carte.status == "soumise":
        carte.status = "validee"
        carte.date_validation = datetime.datetime.utcnow()
        carte.date_validite = _date_validite_carte()
        carte.validated_by_id = user.id
        if not carte.numero_carte:
            carte.numero_carte = _next_numero_carte(db, is_delegation=bool(carte.user.delegation_id))
        notify(
            db,
            carte.user_id,
            "Votre demande de carte de membre a été validée — elle est en cours d'impression.",
            link="/admin/cartes/mine",
        )
        audit.log(db, user, "update", "Carte de membre", carte.id, f"A validé la carte de {carte.full_name_snapshot}")
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            notify(db, user.id, "Conflit sur le numéro de carte généré — veuillez réessayer la validation.", link=f"/admin/cartes/{carte_id}")
            db.commit()
    return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/cartes/{carte_id}/rejeter")
def carte_rejeter(
    carte_id: int,
    commentaire_rejet: str = Form(""),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if carte and carte.status == "soumise":
        carte.status = "rejetee"
        carte.commentaire_rejet = commentaire_rejet or None
        carte.validated_by_id = user.id
        message = "Votre demande de carte de membre a été rejetée."
        if commentaire_rejet:
            message += f" Motif : {commentaire_rejet}"
        message += " Vous pouvez soumettre une nouvelle demande."
        notify(db, carte.user_id, message, link="/admin/cartes/mine")
        audit.log(db, user, "update", "Carte de membre", carte.id, f"A rejeté la carte de {carte.full_name_snapshot}")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/cartes/{carte_id}/imprimer")
def carte_imprimer(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if carte and carte.status == "validee":
        carte.status = "imprimee"
        carte.date_impression = datetime.datetime.utcnow()
        notify(
            db,
            carte.user_id,
            "Votre carte de membre a été imprimée.",
            link="/admin/cartes/mine",
        )
        audit.log(db, user, "update", "Carte de membre", carte.id, f"A marqué la carte de {carte.full_name_snapshot} comme imprimée")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/cartes/{carte_id}/disponible")
def carte_disponible(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if carte and carte.status == "imprimee":
        carte.status = "disponible"
        carte.date_disponibilite = datetime.datetime.utcnow()
        notify(
            db,
            carte.user_id,
            "Votre carte de membre est disponible — vous pouvez la récupérer auprès du secrétariat.",
            link="/admin/cartes/mine",
        )
        audit.log(db, user, "update", "Carte de membre", carte.id, f"A marqué la carte de {carte.full_name_snapshot} comme disponible")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/cartes/{carte_id}/pdf")
def carte_pdf(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    stored_photo = storage.get_stored_file(db, carte.photo_path)
    pdf_bytes = generate_card_pdf(carte, stored_photo.data if stored_photo else None)
    filename = f"carte_{carte.numero_carte or carte.id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/cartes/{carte_id}/pdf/recto")
def carte_pdf_recto(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    stored_photo = storage.get_stored_file(db, carte.photo_path)
    pdf_bytes = generate_card_pdf_recto(carte, stored_photo.data if stored_photo else None)
    filename = f"carte_{carte.numero_carte or carte.id}_recto.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/cartes/{carte_id}/pdf/verso")
def carte_pdf_verso(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_gestion_web),
):
    carte = db.get(models.CarteMembre, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes", status_code=status.HTTP_303_SEE_OTHER)
    pdf_bytes = generate_card_pdf_verso(carte)
    filename = f"carte_{carte.numero_carte or carte.id}_verso.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- Notifications ----------

@router.get("/notifications")
def notifications_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    items = (
        db.query(models.Notification)
        .filter(models.Notification.user_id == user.id)
        .order_by(models.Notification.created_at.desc())
        .all()
    )
    return templates.TemplateResponse(
        request,
        "admin/notifications.html",
        {"admin": user, "items": items, "active": "notifications"},
    )


@router.post("/notifications/{notification_id}/read")
def notification_mark_read(
    notification_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    notif = db.get(models.Notification, notification_id)
    if notif and notif.user_id == user.id:
        notif.is_read = True
        db.commit()
    return RedirectResponse(url="/admin/notifications", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/notifications/read-all")
def notifications_mark_all_read(
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    db.query(models.Notification).filter(
        models.Notification.user_id == user.id, models.Notification.is_read.is_(False)
    ).update({"is_read": True})
    db.commit()
    return RedirectResponse(url="/admin/notifications", status_code=status.HTTP_303_SEE_OTHER)
