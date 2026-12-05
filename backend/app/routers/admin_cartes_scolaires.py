import datetime
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .. import audit, models, storage
from ..card_pdf import generate_student_card_pdf, generate_student_card_pdf_recto, generate_student_card_pdf_verso
from ..database import get_db
from ..deps import require_cartes_scolaires_access_web
from ..notifications import notify
from .admin_files import ALLOWED_PHOTO_EXT

router = APIRouter(prefix="/admin/cartes-scolaires", tags=["admin-cartes-scolaires"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

CARTE_VALIDITE_ANNEES = 1
CARTES_SCOLAIRES_PHOTOS_DIR = "cartes_scolaires"


def _next_matricule(db: Session) -> str:
    """Matricule imprévisible (espace aléatoire) — un matricule séquentiel
    permettrait d'énumérer /verify-eleve/{matricule}/photo et d'aspirer les photos
    et identités de tous les élèves. Contrainte d'unicité en base en filet final."""
    for _ in range(10):
        candidate = f"LECIM-EL-{secrets.token_hex(4).upper()}"
        exists = db.query(models.CarteScolaire.id).filter(models.CarteScolaire.matricule == candidate).first()
        if not exists:
            return candidate
    raise RuntimeError("Impossible de générer un matricule disponible")


def _validite_dans_n_ans(depuis: datetime.date, annees: int) -> datetime.date:
    try:
        return depuis.replace(year=depuis.year + annees)
    except ValueError:
        return depuis.replace(month=2, day=28, year=depuis.year + annees)


@router.get("")
def cartes_scolaires_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    items = (
        db.query(models.CarteScolaire)
        .options(joinedload(models.CarteScolaire.etablissement))
        .order_by(models.CarteScolaire.date_soumission.desc())
        .all()
    )
    return templates.TemplateResponse(
        request,
        "admin/cartes_scolaires_list.html",
        {"admin": user, "items": items, "active": "cartes_scolaires"},
    )


@router.get("/{carte_id}")
def carte_scolaire_detail(
    carte_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/carte_scolaire_detail.html",
        {"admin": user, "carte": carte, "active": "cartes_scolaires"},
    )


@router.get("/{carte_id}/edit")
def carte_scolaire_edit_form(
    carte_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/carte_scolaire_edit.html",
        {"admin": user, "carte": carte, "active": "cartes_scolaires", "error": None},
    )


@router.post("/{carte_id}/edit")
async def carte_scolaire_edit_submit(
    carte_id: int,
    request: Request,
    eleve_nom: str = Form(...),
    eleve_sexe: str = Form(""),
    eleve_date_naissance: str = Form(""),
    classe: str = Form(...),
    annee_scolaire: str = Form(...),
    photo: UploadFile | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    """Correction par le BEN d'une information saisie par l'etablissement (ex.
    photo d'un autre eleve televersee par erreur) — modifie la demande en
    place, quel que soit son statut."""
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)

    if photo is not None and photo.filename:
        try:
            stored_name, _original = await storage.save_upload(db, photo, CARTES_SCOLAIRES_PHOTOS_DIR, ALLOWED_PHOTO_EXT)
        except ValueError as exc:
            return templates.TemplateResponse(
                request,
                "admin/carte_scolaire_edit.html",
                {"admin": user, "carte": carte, "active": "cartes_scolaires", "error": str(exc)},
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        storage.delete_stored_file(db, carte.photo_path)
        carte.photo_path = f"{CARTES_SCOLAIRES_PHOTOS_DIR}/{stored_name}"

    carte.eleve_nom = eleve_nom
    carte.eleve_sexe = eleve_sexe or None
    carte.eleve_date_naissance = datetime.date.fromisoformat(eleve_date_naissance) if eleve_date_naissance else None
    carte.classe = classe
    carte.annee_scolaire = annee_scolaire

    audit.log(
        db, user, "update", "Carte scolaire", carte.id,
        f"A corrige les informations de la carte de {carte.eleve_nom}",
    )
    db.commit()
    return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{carte_id}/photo")
def carte_scolaire_photo(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte or not carte.photo_path:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    stored = storage.get_stored_file(db, carte.photo_path)
    if not stored:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    return Response(content=stored.data, media_type=stored.content_type)


@router.post("/{carte_id}/valider")
def carte_scolaire_valider(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if carte and carte.status == "soumise" and not carte.photo_path:
        # Meme garde-fou que pour les cartes de membre (voir admin_cartes.py,
        # carte_valider) — une carte officielle sans photo est inutilisable a
        # l'impression ; l'etablissement a pu soumettre sans en joindre une
        # (champ optionnel sur etablissement_portal.etablissement_cartes_scolaires_create).
        notify(
            db, user.id,
            f"Impossible de valider la carte de {carte.eleve_nom} : aucune photo n'est jointe. "
            "Demandez a l'etablissement d'en ajouter une via « Modifier » avant de valider.",
            link=f"/admin/cartes-scolaires/{carte_id}",
        )
        db.commit()
        return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)
    if carte and carte.status == "soumise":
        carte.status = "validee"
        carte.date_validation = datetime.datetime.utcnow()
        carte.date_validite = _validite_dans_n_ans(datetime.date.today(), CARTE_VALIDITE_ANNEES)
        carte.validated_by_id = user.id
        if not carte.matricule:
            carte.matricule = _next_matricule(db)
        if carte.requested_by_id:
            notify(
                db, carte.requested_by_id,
                f"La carte scolaire de {carte.eleve_nom} a été validée — elle est en cours d'impression.",
                link="/etablissement/cartes-scolaires",
            )
        audit.log(db, user, "update", "Carte scolaire", carte.id, f"A validé la carte scolaire de {carte.eleve_nom} ({carte.etablissement.nom})")
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if carte.requested_by_id:
                notify(db, carte.requested_by_id, "Conflit sur le matricule généré — veuillez réessayer la validation.", link=f"/admin/cartes-scolaires/{carte_id}")
                db.commit()
    return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{carte_id}/rejeter")
def carte_scolaire_rejeter(
    carte_id: int,
    commentaire_rejet: str = Form(""),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if carte and carte.status == "soumise":
        carte.status = "rejetee"
        carte.commentaire_rejet = commentaire_rejet or None
        carte.validated_by_id = user.id
        if carte.requested_by_id:
            message = f"La demande de carte scolaire de {carte.eleve_nom} a été rejetée."
            if commentaire_rejet:
                message += f" Motif : {commentaire_rejet}"
            notify(db, carte.requested_by_id, message, link="/etablissement/cartes-scolaires")
        audit.log(db, user, "update", "Carte scolaire", carte.id, f"A rejeté la carte scolaire de {carte.eleve_nom} ({carte.etablissement.nom})")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{carte_id}/imprimer")
def carte_scolaire_imprimer(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if carte and carte.status == "validee":
        carte.status = "imprimee"
        carte.date_impression = datetime.datetime.utcnow()
        if carte.requested_by_id:
            notify(db, carte.requested_by_id, f"La carte scolaire de {carte.eleve_nom} a été imprimée.", link="/etablissement/cartes-scolaires")
        audit.log(db, user, "update", "Carte scolaire", carte.id, f"A marqué la carte scolaire de {carte.eleve_nom} comme imprimée")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{carte_id}/disponible")
def carte_scolaire_disponible(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if carte and carte.status == "imprimee":
        carte.status = "disponible"
        carte.date_disponibilite = datetime.datetime.utcnow()
        if carte.requested_by_id:
            notify(
                db, carte.requested_by_id,
                f"La carte scolaire de {carte.eleve_nom} est disponible — elle peut être récupérée auprès du secrétariat.",
                link="/etablissement/cartes-scolaires",
            )
        audit.log(db, user, "update", "Carte scolaire", carte.id, f"A marqué la carte scolaire de {carte.eleve_nom} comme disponible")
        db.commit()
    return RedirectResponse(url=f"/admin/cartes-scolaires/{carte_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{carte_id}/pdf")
def carte_scolaire_pdf(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    stored_photo = storage.get_stored_file(db, carte.photo_path)
    stored_logo = storage.get_stored_file(db, carte.etablissement.logo_path)
    pdf_bytes = generate_student_card_pdf(
        carte,
        stored_photo.data if stored_photo else None,
        stored_logo.data if stored_logo else None,
    )
    filename = f"carte_scolaire_{carte.matricule or carte.id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{carte_id}/pdf/recto")
def carte_scolaire_pdf_recto(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    stored_photo = storage.get_stored_file(db, carte.photo_path)
    stored_logo = storage.get_stored_file(db, carte.etablissement.logo_path)
    pdf_bytes = generate_student_card_pdf_recto(
        carte,
        stored_photo.data if stored_photo else None,
        stored_logo.data if stored_logo else None,
    )
    filename = f"carte_scolaire_{carte.matricule or carte.id}_recto.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{carte_id}/pdf/verso")
def carte_scolaire_pdf_verso(
    carte_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_cartes_scolaires_access_web),
):
    carte = db.get(models.CarteScolaire, carte_id)
    if not carte or carte.status not in {"validee", "imprimee", "disponible"}:
        return RedirectResponse(url="/admin/cartes-scolaires", status_code=status.HTTP_303_SEE_OTHER)
    pdf_bytes = generate_student_card_pdf_verso(carte)
    filename = f"carte_scolaire_{carte.matricule or carte.id}_verso.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
