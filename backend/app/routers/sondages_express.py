"""Micro-sondages anonymes de la vitrine (avis du grand public, distinct des
sondages du BEN réservés aux membres connectés)."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..rate_limit import rate_limiter

router = APIRouter(prefix="/api/sondages-express", tags=["sondages-express"])


def _voted_cookie_name(sondage_id: int) -> str:
    return f"sondage_express_voted_{sondage_id}"


@router.get("/actif", response_model=schemas.SondageExpressOut | None)
def sondage_express_actif(db: Session = Depends(get_db)):
    return (
        db.query(models.SondageExpress)
        .filter(models.SondageExpress.is_active.is_(True))
        .order_by(models.SondageExpress.created_at.desc())
        .first()
    )


@router.post(
    "/{sondage_id}/vote",
    response_model=schemas.SondageExpressOut,
    dependencies=[Depends(rate_limiter("sondage-express-vote", 10, 300))],
)
def sondage_express_vote(
    sondage_id: int,
    payload: schemas.SondageExpressVoteIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    sondage = db.get(models.SondageExpress, sondage_id)
    if not sondage or not sondage.is_active:
        raise HTTPException(status_code=404, detail="Sondage introuvable ou clos")
    # Un seul vote par navigateur (cookie), en plus de la limite de debit — la
    # combinaison des deux rend le bourrage de votes scripte peu rentable sans
    # empecher un vrai visiteur de voter une fois (ni bloquer d'autres
    # visiteurs partageant le meme reseau, puisque la limite est par navigateur).
    if request.cookies.get(_voted_cookie_name(sondage_id)) == "1":
        raise HTTPException(status_code=409, detail="Vous avez déjà voté à ce sondage.")
    option = (
        db.query(models.SondageExpressOption)
        .filter(
            models.SondageExpressOption.id == payload.option_id,
            models.SondageExpressOption.sondage_id == sondage_id,
        )
        .with_for_update()
        .first()
    )
    if not option:
        raise HTTPException(status_code=404, detail="Option introuvable")
    option.votes += 1
    db.commit()
    db.refresh(sondage)
    response.set_cookie(
        _voted_cookie_name(sondage_id), "1", max_age=60 * 60 * 24 * 365,
        httponly=True, samesite="lax", secure=True,
    )
    return sondage
