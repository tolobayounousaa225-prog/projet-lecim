"""Vue d'ensemble, pour l'administrateur, de la matrice d'action de chaque
membre du BEN — suivi global et reperage des echeances depassees, sans avoir
a ouvrir l'espace personnel de chacun."""

import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload

from .. import models
from ..database import get_db
from ..deps import require_admin_web
from ..models import MATRICE_ACTION_STATUTS

router = APIRouter(prefix="/admin/matrices-action", tags=["admin-matrices-action"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))


@router.get("")
def matrices_action_overview(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin_web),
):
    lignes = (
        db.query(models.MatriceActionLigne)
        .options(joinedload(models.MatriceActionLigne.user))
        .order_by(models.MatriceActionLigne.echeance)
        .all()
    )
    par_membre: dict[int, dict] = {}
    for ligne in lignes:
        bucket = par_membre.setdefault(
            ligne.user_id, {"membre": ligne.user, "lignes": []}
        )
        bucket["lignes"].append(ligne)
    # Les secretariats sans aucune ligne saisie restent visibles (compte a zero
    # ligne) pour que l'admin voie aussi qui n'a encore rien soumis.
    tous_membres = (
        db.query(models.User)
        .filter(models.User.etablissement_id.is_(None), models.User.delegation_id.is_(None))
        .order_by(models.User.full_name)
        .all()
    )
    for membre in tous_membres:
        par_membre.setdefault(membre.id, {"membre": membre, "lignes": []})

    groupes = sorted(par_membre.values(), key=lambda g: g["membre"].full_name)

    return templates.TemplateResponse(
        request,
        "admin/matrices_action_overview.html",
        {
            "admin": user,
            "groupes": groupes,
            "statuts": MATRICE_ACTION_STATUTS,
            "active": "matrices_action",
            "today": datetime.date.today(),
        },
    )
