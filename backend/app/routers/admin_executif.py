import datetime
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .. import audit, models, storage
from ..database import get_db
from ..deps import require_executif_access_web
from ..security_utils import safe_content_disposition
from ..reports import (
    _period_data,
    _solde_cumule_au,
    bilan_moral_president,
    comparatif_regions,
    current_annee_scolaire,
    etablissements_en_retard,
    etablissements_growth_by_year,
    generate_annual_report_pdf,
    generate_bilan_moral_pdf,
    generate_comparatif_regions_pdf,
    generate_impact_report_pdf,
    money,
)

router = APIRouter(prefix="/admin/executif", tags=["admin-executif"])

templates_dir = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))


@router.get("")
def executif_dashboard(
    request: Request,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    today = datetime.date.today()
    debut_annee = datetime.date(today.year if today.month >= 9 else today.year - 1, 9, 1)

    finances = _period_data(db, debut_annee, today)
    solde_cumule = _solde_cumule_au(db, today)
    en_retard = etablissements_en_retard(db)

    mandats_a_surveiller = [
        m
        for m in db.query(models.Membre).filter(models.Membre.delegation_id.is_(None)).all()
        if m.mandat_status in ("expire", "bientot")
    ]

    reunions_nationales = (
        db.query(models.Reunion).filter(models.Reunion.delegation_id.is_(None)).count()
    )
    reunions_locales = (
        db.query(models.Reunion).filter(models.Reunion.delegation_id.isnot(None)).count()
    )
    membres_ben = db.query(models.Membre).filter(models.Membre.delegation_id.is_(None)).count()
    membres_locaux = db.query(models.Membre).filter(models.Membre.delegation_id.isnot(None)).count()

    cartes = {
        "soumise": db.query(models.CarteMembre).filter(models.CarteMembre.status == "soumise").count(),
        "validee": db.query(models.CarteMembre).filter(models.CarteMembre.status == "validee").count(),
        "imprimee": db.query(models.CarteMembre).filter(models.CarteMembre.status == "imprimee").count(),
        "disponible": db.query(models.CarteMembre).filter(models.CarteMembre.status == "disponible").count(),
    }

    partenaires_actifs = db.query(models.Partenaire).filter(models.Partenaire.statut == "actif").count()
    partenaires_total = db.query(models.Partenaire).count()

    projets_en_cours = db.query(models.Projet).filter(models.Projet.statut == "en_cours").count()
    projets_total = db.query(models.Projet).count()
    patrimoine_total = db.query(models.Patrimoine).count()

    demandes_en_attente = (
        db.query(models.DemandeAssistance)
        .filter(models.DemandeAssistance.statut.in_(["nouvelle", "en_cours"]))
        .count()
    )
    demandes_total = db.query(models.DemandeAssistance).count()

    documents_total = db.query(models.Document).count()
    publications_total = db.query(models.PublicationPublique).count()
    etablissements_total = db.query(models.Etablissement).count()
    growth_data = etablissements_growth_by_year(db)
    growth_chart_width, growth_chart_height = 760, 160
    growth_baseline = growth_chart_height
    growth_max = max([1] + [d["cumule"] for d in growth_data])
    growth_year_width = growth_chart_width / len(growth_data) if growth_data else growth_chart_width
    growth_bar_width = growth_year_width * 0.5
    growth_bars = []
    growth_labels = []
    for i, d in enumerate(growth_data):
        bar_x = i * growth_year_width + growth_year_width * 0.25
        bar_h = (d["cumule"] / growth_max) * growth_chart_height
        growth_bars.append({
            "x": bar_x, "y": growth_baseline - bar_h, "width": growth_bar_width, "height": bar_h,
            "value": d["cumule"],
        })
        growth_labels.append({"x": bar_x + growth_bar_width / 2, "y": growth_baseline + 18, "text": d["annee"]})

    delegations = db.query(models.Delegation).order_by(models.Delegation.nom).all()
    delegations_comptes = db.query(models.User).filter(models.User.delegation_id.isnot(None)).count()

    return templates.TemplateResponse(
        request,
        "admin/executif_dashboard.html",
        {
            "admin": user,
            "active": "executif",
            "annee_scolaire": current_annee_scolaire(),
            "finances": finances,
            "solde_cumule": solde_cumule,
            "en_retard_count": len(en_retard),
            "mandats_a_surveiller": mandats_a_surveiller,
            "reunions_nationales": reunions_nationales,
            "reunions_locales": reunions_locales,
            "membres_ben": membres_ben,
            "membres_locaux": membres_locaux,
            "cartes": cartes,
            "partenaires_actifs": partenaires_actifs,
            "partenaires_total": partenaires_total,
            "projets_en_cours": projets_en_cours,
            "projets_total": projets_total,
            "patrimoine_total": patrimoine_total,
            "demandes_en_attente": demandes_en_attente,
            "demandes_total": demandes_total,
            "documents_total": documents_total,
            "publications_total": publications_total,
            "etablissements_total": etablissements_total,
            "growth_data": growth_data,
            "growth_chart_width": growth_chart_width,
            "growth_chart_height": growth_chart_height,
            "growth_bars": growth_bars,
            "growth_labels": growth_labels,
            "delegations": delegations,
            "delegations_comptes": delegations_comptes,
            "money": money,
        },
    )


@router.get("/comparatif-regions")
def executif_comparatif_regions(
    request: Request,
    annee_scolaire: str | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    annee = annee_scolaire or current_annee_scolaire()
    data = comparatif_regions(db, annee)

    # Barres comparatives — meme technique SVG faite main que les pages
    # finances/evolution et admin/dashboard (pas de dependance JS externe).
    reussite_rows = sorted(
        [d for d in data if d["taux_reussite"] is not None],
        key=lambda d: d["taux_reussite"],
        reverse=True,
    )
    reussite_bar_width = 440
    for r in reussite_rows:
        r["bar_width"] = round(r["taux_reussite"] / 100 * reussite_bar_width)
        r["bar_color"] = (
            "var(--green)" if r["taux_reussite"] >= 60
            else ("var(--gold)" if r["taux_reussite"] >= 40 else "#c0392b")
        )

    ecoles_rows = sorted(data, key=lambda d: d["ecoles"], reverse=True)
    ecoles_max = max([1] + [d["ecoles"] for d in ecoles_rows])
    ecoles_bar_width = 440
    for r in ecoles_rows:
        r["bar_width"] = round((r["ecoles"] / ecoles_max) * ecoles_bar_width)

    return templates.TemplateResponse(
        request,
        "admin/executif_comparatif_regions.html",
        {
            "admin": user,
            "active": "executif",
            "data": data,
            "annee_scolaire": annee,
            "reussite_rows": reussite_rows,
            "reussite_bar_width": reussite_bar_width,
            "ecoles_rows": ecoles_rows,
            "ecoles_bar_width": ecoles_bar_width,
        },
    )


@router.get("/comparatif-regions/export.pdf")
def executif_comparatif_regions_export_pdf(
    annee_scolaire: str | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    annee = annee_scolaire or current_annee_scolaire()
    data = comparatif_regions(db, annee)
    pdf_bytes = generate_comparatif_regions_pdf(data, annee)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="comparatif-regions.pdf"'},
    )


@router.get("/bilan-moral")
def executif_bilan_moral(
    request: Request,
    annee_scolaire: str | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    today = datetime.date.today()
    annee = annee_scolaire or current_annee_scolaire()
    debut_annee = datetime.date(today.year if today.month >= 9 else today.year - 1, 9, 1)
    bilan = bilan_moral_president(db, annee, debut_annee, today)
    return templates.TemplateResponse(
        request,
        "admin/bilan_moral.html",
        {"admin": user, "active": "executif", "bilan": bilan},
    )


@router.get("/bilan-moral.pdf")
def executif_bilan_moral_pdf(
    annee_scolaire: str | None = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    today = datetime.date.today()
    annee = annee_scolaire or current_annee_scolaire()
    debut_annee = datetime.date(today.year if today.month >= 9 else today.year - 1, 9, 1)
    bilan = bilan_moral_president(db, annee, debut_annee, today)
    pdf_bytes = generate_bilan_moral_pdf(bilan, user)
    # annee vient d'un paramètre de requête (annee_scolaire), potentiellement
    # fourni par l'appelant — assaini avant d'être reflété dans l'en-tête
    # Content-Disposition (contrairement aux deux routes voisines ci-dessous,
    # dont l'année est soit calculée côté serveur, soit déjà validée par regex).
    filename = safe_content_disposition(f"lecim-bilan-moral-{annee}.pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/rapport-annuel")
def executif_rapport_annuel(
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    today = datetime.date.today()
    annee_scolaire = current_annee_scolaire()
    debut_annee = datetime.date(today.year if today.month >= 9 else today.year - 1, 9, 1)

    pdf_bytes = generate_annual_report_pdf(db, annee_scolaire, debut_annee, today, user=user)
    filename = f"lecim-rapport-annuel-{annee_scolaire}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- Rapport d'impact public (chiffres clés, sans détail comptable) ----------

@router.get("/rapport-impact")
def executif_rapport_impact_form(
    request: Request,
    user: models.User = Depends(require_executif_access_web),
):
    annee_courante = current_annee_scolaire()
    annee_precedente_debut = int(annee_courante[:4]) - 1
    annee_precedente = f"{annee_precedente_debut}-{annee_precedente_debut + 1}"
    return templates.TemplateResponse(
        request,
        "admin/rapport_impact_form.html",
        {
            "admin": user,
            "active": "executif",
            "annees": [annee_courante, annee_precedente],
            "default_annee": annee_courante,
        },
    )


@router.post("/rapport-impact")
def executif_rapport_impact_generate(
    annee_scolaire: str = Form(...),
    publier: bool = Form(False),
    db: Session = Depends(get_db),
    user: models.User = Depends(require_executif_access_web),
):
    if not re.fullmatch(r"\d{4}-\d{4}", annee_scolaire):
        raise HTTPException(status_code=400, detail="Année scolaire invalide.")
    pdf_bytes = generate_impact_report_pdf(db, annee_scolaire)
    filename = f"lecim-rapport-impact-{annee_scolaire}.pdf"

    if publier:
        stored_name = storage.store_bytes(db, "publications", pdf_bytes, "application/pdf")
        db.add(
            models.PublicationPublique(
                title=f"Rapport d'impact {annee_scolaire}",
                category="rapport_impact",
                description="Chiffres clés de l'année : établissements, élèves, enseignants, taux de réussite.",
                file_path=f"publications/{stored_name}",
                original_filename=filename,
                published_at=datetime.date.today(),
                is_published=True,
                uploaded_by_id=user.id,
            )
        )
        audit.log(db, user, "create", "Publication", None, f"A publié le rapport d'impact {annee_scolaire}")
        db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
