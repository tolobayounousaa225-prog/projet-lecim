"""Flux public de statistiques agregees (ecoles couvertes, reussite aux examens, recouvrement des
cotisations) : jamais de chiffre par faitiere, seulement des totaux (voir stats.public_summary)."""
import datetime

import pytest

from app import models, stats

from .conftest import client_for, make_faitiere, make_user

YEAR = datetime.date.today().year


@pytest.fixture
def setup(db):
    a, b = make_faitiere(db, "LECIM"), make_faitiere(db, "IQRA")
    make_user(db, "rep-a@psie.ci", "faitiere", faitiere_id=a.id)
    make_user(db, "fin@psie.ci", "finances")
    return a, b


def test_public_summary_aggregates_without_naming_a_faitiere(db, setup):
    a, b = setup
    rep = client_for("rep-a@psie.ci")
    rep.post(f"/faitieres/{a.id}/ecoles", data={"nom": "Ecole Al Amine", "niveau": "primaire", "directeur": "M. Kone"})
    e = db.query(models.Ecole).one()
    rep.post(f"/faitieres/{a.id}/ecoles/{e.id}/recensement", data={"annee": str(YEAR), "eleves": "300",
             "admin_francophone": "2", "admin_arabisant": "1", "ens_francophone": "10", "ens_arabisant": "7"})
    rep.post(f"/faitieres/{a.id}/ecoles/{e.id}/examens", data={"annee": str(YEAR), "examen": "cepe", "inscrits": "40", "admis": "30"})

    ech = models.Echeance(faitiere_id=a.id, type="annuelle", annee=YEAR, libelle=f"Cotisation {YEAR}", montant_du=500000)
    db.add(ech)
    db.commit()
    fin = client_for("fin@psie.ci")
    fin.post(f"/echeances/{ech.id}/paiements", data={"montant": "200000", "date_paiement": datetime.date.today().isoformat(), "mode": "virement"})

    data = stats.public_summary(db, YEAR)
    assert data["nb_faitieres"] == 1                       # seule la LECIM a des ecoles
    assert data["ecoles"] == 1 and data["eleves"] == 300 and data["personnel"] == 20
    assert data["taux_reussite"] == 75.0
    assert data["taux_recouvrement"] == 40                 # 200 000 / 500 000
    for row in (data,):
        assert "LECIM" not in str(row) and "IQRA" not in str(row)   # agrege : jamais de nom de faitiere


def test_statistiques_publiques_page_is_open_to_everyone(anon, setup, db):
    a, _ = setup
    rep = client_for("rep-a@psie.ci")
    rep.post(f"/faitieres/{a.id}/ecoles", data={"nom": "Ecole Al Amine", "niveau": "primaire", "directeur": "M. Kone"})

    page = anon.get("/statistiques-publiques")
    assert page.status_code == 200
    assert "Ecole Al Amine" not in page.text                # page agregee : pas de detail par ecole/faitiere

    data = anon.get("/api/public/vitrine.json").json()
    assert "statistiques" in data and data["statistiques"]["annee"] == YEAR


def test_statistiques_publiques_shows_a_multi_year_trend_without_naming_a_faitiere(anon, setup, db):
    a, _ = setup
    rep = client_for("rep-a@psie.ci")
    rep.post(f"/faitieres/{a.id}/ecoles", data={"nom": "Ecole Al Amine", "niveau": "primaire", "directeur": "M. Kone"})
    e = db.query(models.Ecole).one()
    for y in (YEAR - 1, YEAR):
        rep.post(f"/faitieres/{a.id}/ecoles/{e.id}/recensement", data={"annee": str(y), "eleves": "300"})

    page = anon.get("/statistiques-publiques").text
    assert "<svg" in page and "Ecole Al Amine" not in page and "LECIM" not in page and "IQRA" not in page
