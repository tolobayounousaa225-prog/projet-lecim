"""Matrice d'action personnelle de chaque membre du BEN : chaque secretariat
saisit les actions qui relevent de sa charge (action, objectif, resultat
attendu, responsable, echeance...) — la matrice se construit automatiquement
a partir des lignes saisies, sans etape separee. Accessible a tout compte
connecte (comme les taches personnelles), pas de module de permission."""

import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..deps import require_login_web
from ..models import MATRICE_ACTION_STATUTS

router = APIRouter(prefix="/admin/matrice-action", tags=["matrice-action"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))


def _my_ligne_or_none(db: Session, ligne_id: int, user: models.User) -> models.MatriceActionLigne | None:
    """N'importe qui de connecté peut deviner un ID — on ne renvoie jamais la
    ligne d'un autre utilisateur, même en lecture."""
    item = db.get(models.MatriceActionLigne, ligne_id)
    if not item or item.user_id != user.id:
        return None
    return item


def _parse_date(value: str) -> datetime.date | None:
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


@router.get("")
def matrice_action_list(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    items = (
        db.query(models.MatriceActionLigne)
        .filter(models.MatriceActionLigne.user_id == user.id)
        .order_by(models.MatriceActionLigne.echeance)
        .all()
    )
    return templates.TemplateResponse(
        request,
        "admin/matrice_action_list.html",
        {
            "admin": user,
            "items": items,
            "statuts": MATRICE_ACTION_STATUTS,
            "active": "matrice_action",
            "today": datetime.date.today(),
            "error": None,
        },
    )


@router.post("/new")
def matrice_action_create(
    request: Request,
    action: str = Form(...),
    objectif: str = Form(...),
    resultat_attendu: str = Form(...),
    responsable: str = Form(...),
    date_debut: str = Form(""),
    echeance: str = Form(...),
    ressources: str = Form(""),
    observations: str = Form(""),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    echeance_date = _parse_date(echeance)
    if not echeance_date:
        items = (
            db.query(models.MatriceActionLigne)
            .filter(models.MatriceActionLigne.user_id == user.id)
            .order_by(models.MatriceActionLigne.echeance)
            .all()
        )
        return templates.TemplateResponse(
            request,
            "admin/matrice_action_list.html",
            {
                "admin": user,
                "items": items,
                "statuts": MATRICE_ACTION_STATUTS,
                "active": "matrice_action",
                "today": datetime.date.today(),
                "error": "L'échéance est obligatoire et doit être une date valide.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    db.add(
        models.MatriceActionLigne(
            user_id=user.id,
            action=action,
            objectif=objectif,
            resultat_attendu=resultat_attendu,
            responsable=responsable,
            date_debut=_parse_date(date_debut),
            echeance=echeance_date,
            ressources=ressources or None,
            observations=observations or None,
        )
    )
    db.commit()
    return RedirectResponse(url="/admin/matrice-action", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{ligne_id}/edit")
def matrice_action_edit_form(
    ligne_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    item = _my_ligne_or_none(db, ligne_id, user)
    if not item:
        return RedirectResponse(url="/admin/matrice-action", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "admin/matrice_action_edit.html",
        {"admin": user, "item": item, "statuts": MATRICE_ACTION_STATUTS, "active": "matrice_action", "error": None},
    )


@router.post("/{ligne_id}/edit")
def matrice_action_edit_submit(
    ligne_id: int,
    request: Request,
    action: str = Form(...),
    objectif: str = Form(...),
    resultat_attendu: str = Form(...),
    responsable: str = Form(...),
    date_debut: str = Form(""),
    echeance: str = Form(...),
    statut: str = Form("non_demarre"),
    ressources: str = Form(""),
    observations: str = Form(""),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    item = _my_ligne_or_none(db, ligne_id, user)
    if not item:
        return RedirectResponse(url="/admin/matrice-action", status_code=status.HTTP_303_SEE_OTHER)

    echeance_date = _parse_date(echeance)
    if not echeance_date:
        return templates.TemplateResponse(
            request,
            "admin/matrice_action_edit.html",
            {
                "admin": user, "item": item, "statuts": MATRICE_ACTION_STATUTS, "active": "matrice_action",
                "error": "L'échéance est obligatoire et doit être une date valide.",
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    item.action = action
    item.objectif = objectif
    item.resultat_attendu = resultat_attendu
    item.responsable = responsable
    item.date_debut = _parse_date(date_debut)
    item.echeance = echeance_date
    item.statut = statut if statut in MATRICE_ACTION_STATUTS else "non_demarre"
    item.ressources = ressources or None
    item.observations = observations or None
    if item.statut != "realise" and echeance_date >= datetime.date.today():
        # L'echeance a change et n'est plus depassee : on pourra re-rappeler plus tard.
        item.retard_rappel_envoye = False
    db.commit()
    return RedirectResponse(url="/admin/matrice-action", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/{ligne_id}/delete")
def matrice_action_delete(
    ligne_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_login_web),
):
    item = _my_ligne_or_none(db, ligne_id, user)
    if item:
        db.delete(item)
        db.commit()
    return RedirectResponse(url="/admin/matrice-action", status_code=status.HTTP_303_SEE_OTHER)
