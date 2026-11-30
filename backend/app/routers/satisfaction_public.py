"""Réponse publique à un sondage de satisfaction post-réunion/formation — accessible
via un jeton non devinable envoyé par e-mail aux participants, sans authentification.
Réponses anonymes : aucune donnée personnelle du répondant n'est enregistrée."""

from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..rate_limit import rate_limiter

router = APIRouter(tags=["satisfaction"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))


def _voted_cookie_name(token: str) -> str:
    return f"sondage_satisfaction_voted_{token}"


@router.get("/sondage-satisfaction/{token}")
def satisfaction_form(token: str, request: Request, db: Session = Depends(get_db)):
    sondage = db.query(models.SondageSatisfaction).filter(models.SondageSatisfaction.token == token).first()
    deja_vote = request.cookies.get(_voted_cookie_name(token)) == "1"
    return templates.TemplateResponse(
        request,
        "satisfaction_form.html",
        {"sondage": sondage, "token": token, "envoye": deja_vote},
    )


@router.post(
    "/sondage-satisfaction/{token}",
    dependencies=[Depends(rate_limiter("satisfaction-submit", 10, 300))],
)
def satisfaction_submit(
    token: str,
    request: Request,
    note: int = Form(...),
    commentaire: str = Form(""),
    db: Session = Depends(get_db),
):
    sondage = db.query(models.SondageSatisfaction).filter(models.SondageSatisfaction.token == token).first()
    # Un seul envoi par navigateur, meme lien partage entre plusieurs
    # participants a la reunion — evite qu'une meme personne ne fausse la
    # moyenne en soumettant plusieurs fois.
    deja_vote = request.cookies.get(_voted_cookie_name(token)) == "1"
    if sondage and not deja_vote and 1 <= note <= 5:
        db.add(models.SondageSatisfactionReponse(sondage_id=sondage.id, note=note, commentaire=commentaire or None))
        db.commit()
    html = templates.get_template("satisfaction_form.html").render(
        {"request": request, "sondage": sondage, "token": token, "envoye": True}
    )
    response = Response(content=html, media_type="text/html")
    response.set_cookie(
        _voted_cookie_name(token), "1", max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax",
    )
    return response
