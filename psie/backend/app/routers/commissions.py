"""Commissions techniques : calendrier des examens et concours (CNECI) et liste des manuels
scolaires homologués (CNVSP). La liste des manuels actifs est reprise sur la vitrine publique
(voir `routers/public.py`)."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .. import models
from ..audit import log_action
from ..database import get_db
from ..deps import require_commissions_write, require_internal
from ..web import clean, parse_date, render

router = APIRouter()


def _text(value: str, label: str, required: bool = False, limit: int = 255) -> str | None:
    v = clean(value)
    if required and not v:
        raise HTTPException(status_code=400, detail=f"{label} : champ obligatoire")
    if v and len(v) > limit:
        raise HTTPException(status_code=400, detail=f"{label} : texte trop long")
    return v


@router.get("/commissions")
def commissions_page(request: Request, user: models.User = Depends(require_internal), db: Session = Depends(get_db)):
    examens = db.query(models.ExamenCNECI).order_by(models.ExamenCNECI.date_debut.desc()).all()
    manuels = db.query(models.ManuelHomologue).order_by(models.ManuelHomologue.actif.desc(), models.ManuelHomologue.titre).all()
    return render(request, "commissions.html", user, examens=examens, manuels=manuels,
                 types_examen=models.TYPES_EXAMEN, can_write=user.can("commissions", True))


# ---------- CNECI : examens et concours ----------

@router.post("/commissions/examens")
def examen_add(intitule: str = Form(""), type: str = Form("examen"), niveau: str = Form(""),
               date_debut: str = Form(""), date_fin: str = Form(""), lieu: str = Form(""), notes: str = Form(""),
               user: models.User = Depends(require_commissions_write), db: Session = Depends(get_db)):
    if type not in models.TYPES_EXAMEN:
        raise HTTPException(status_code=400, detail="Type invalide")
    debut = parse_date(date_debut)
    if not debut:
        raise HTTPException(status_code=400, detail="Date de début à indiquer")
    fin = parse_date(date_fin)
    if fin and fin < debut:
        raise HTTPException(status_code=400, detail="La date de fin ne peut pas précéder le début")
    e = models.ExamenCNECI(intitule=_text(intitule, "Intitulé", True), type=type, niveau=_text(niveau, "Niveau", limit=50),
                           date_debut=debut, date_fin=fin, lieu=_text(lieu, "Lieu"), notes=_text(notes, "Notes", limit=3000),
                           created_by_id=user.id)
    db.add(e)
    db.flush()
    log_action(db, user, "creation", "examens_cneci", e.id, e.intitule)
    db.commit()
    return RedirectResponse("/commissions", status_code=303)


@router.post("/commissions/examens/{examen_id}/statut")
def examen_statut(examen_id: int, statut: str = Form(""), user: models.User = Depends(require_commissions_write),
                  db: Session = Depends(get_db)):
    e = db.get(models.ExamenCNECI, examen_id)
    if not e:
        raise HTTPException(status_code=404, detail="Examen introuvable")
    if statut not in models.STATUTS_EXAMEN:
        raise HTTPException(status_code=400, detail="Statut invalide")
    e.statut = statut
    log_action(db, user, "statut", "examens_cneci", e.id, e.statut_label)
    db.commit()
    return RedirectResponse("/commissions", status_code=303)


# ---------- CNVSP : manuels homologués ----------

@router.post("/commissions/manuels")
def manuel_add(titre: str = Form(""), matiere: str = Form(""), niveau: str = Form(""), editeur: str = Form(""),
               date_homologation: str = Form(""), reference_decision: str = Form(""),
               user: models.User = Depends(require_commissions_write), db: Session = Depends(get_db)):
    m = models.ManuelHomologue(titre=_text(titre, "Titre", True), matiere=_text(matiere, "Matière", limit=100),
                               niveau=_text(niveau, "Niveau", limit=50), editeur=_text(editeur, "Éditeur"),
                               date_homologation=parse_date(date_homologation),
                               reference_decision=_text(reference_decision, "Référence de la décision"),
                               created_by_id=user.id)
    db.add(m)
    db.flush()
    log_action(db, user, "creation", "manuels_homologues", m.id, m.titre)
    db.commit()
    return RedirectResponse("/commissions", status_code=303)


@router.post("/commissions/manuels/{manuel_id}/statut")
def manuel_statut(manuel_id: int, actif: str = Form(""), user: models.User = Depends(require_commissions_write),
                  db: Session = Depends(get_db)):
    m = db.get(models.ManuelHomologue, manuel_id)
    if not m:
        raise HTTPException(status_code=404, detail="Manuel introuvable")
    m.actif = bool(actif)
    log_action(db, user, "statut", "manuels_homologues", m.id, "actif" if m.actif else "retiré")
    db.commit()
    return RedirectResponse("/commissions", status_code=303)
