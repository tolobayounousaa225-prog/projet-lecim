"""API partenaires (`/api/v1/...`) : les mêmes données agrégées que la vitrine publique
(`/api/public/vitrine.json`), mais réservées aux détenteurs d'une clé API — traçable (voir
`last_used_at`) et révocable à tout moment, contrairement à la vitrine qui reste anonyme.

Documentation : voir la page d'administration `/api-keys`, qui liste ces trois routes, l'en-tête
à envoyer et un exemple `curl`, montrés à la création de chaque clé."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import apikeys, models, stats
from ..database import get_db
from ..rate_limit import rate_limiter

router = APIRouter(prefix="/api/v1")

api_limit = rate_limiter("api-partenaires", 60, 60)


@router.get("/statistiques", dependencies=[Depends(api_limit)])
def statistiques(key: models.ApiKey = Depends(apikeys.require_api_key), db: Session = Depends(get_db)):
    data = stats.public_summary(db)
    db.commit()                                    # enregistre last_used_at
    return data


@router.get("/manuels-homologues", dependencies=[Depends(api_limit)])
def manuels(key: models.ApiKey = Depends(apikeys.require_api_key), db: Session = Depends(get_db)):
    manuels = db.query(models.ManuelHomologue).filter_by(actif=True).order_by(models.ManuelHomologue.titre).all()
    data = [{"titre": m.titre, "matiere": m.matiere, "niveau": m.niveau, "editeur": m.editeur} for m in manuels]
    db.commit()
    return data


@router.get("/faitieres", dependencies=[Depends(api_limit)])
def faitieres(key: models.ApiKey = Depends(apikeys.require_api_key), db: Session = Depends(get_db)):
    items = [
        {"sigle": f.sigle, "nom": f.nom, "categorie": f.categorie}
        for f in db.query(models.Faitiere).order_by(models.Faitiere.categorie, models.Faitiere.sigle)
        if f.is_membre_actif or (f.categorie == "honneur" and f.statut == "actif")
    ]
    db.commit()
    return items
