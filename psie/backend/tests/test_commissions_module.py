"""Module commissions techniques : calendrier des examens/concours (CNECI) et manuels
scolaires homologues (CNVSP, dont la liste active est publique)."""
import pytest

from app import models

from .conftest import client_for, make_faitiere, make_user


@pytest.fixture
def setup(db):
    a = make_faitiere(db, "LECIM", "fondateur")
    make_user(db, "den@psie.ci", "den")
    make_user(db, "exam@psie.ci", "examens")
    make_user(db, "admin@psie.ci", "admin")               # lecture seule sur commissions
    make_user(db, "com@psie.ci", "communication")          # aucun acces a commissions
    make_user(db, "rep-a@psie.ci", "faitiere", faitiere_id=a.id)
    return a


def test_examens_cneci_add_and_toggle_statut(db, setup):
    c = client_for("exam@psie.ci")
    r = c.post("/commissions/examens", data={"intitule": "Concours entree 6e arabe-francais", "type": "concours",
                                              "niveau": "6e", "date_debut": "2027-06-10", "date_fin": "2027-06-11", "lieu": "Abidjan"})
    assert r.status_code == 303
    e = db.query(models.ExamenCNECI).one()
    assert e.intitule.startswith("Concours") and e.type == "concours" and e.statut == "prevu"
    page = c.get("/commissions")
    assert "Concours entree 6e arabe-francais" in page.text and "Abidjan" in page.text

    r = c.post(f"/commissions/examens/{e.id}/statut", data={"statut": "clos"})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(models.ExamenCNECI, e.id).statut == "clos"


def test_examens_cneci_validates_dates_and_required_fields(db, setup):
    c = client_for("exam@psie.ci")
    assert c.post("/commissions/examens", data={"intitule": "", "date_debut": "2027-06-10"}).status_code == 400
    assert c.post("/commissions/examens", data={"intitule": "Examen", "date_debut": ""}).status_code == 400
    assert c.post("/commissions/examens", data={"intitule": "Examen", "date_debut": "2027-06-10",
                                                 "date_fin": "2027-06-01"}).status_code == 400
    assert c.post("/commissions/examens", data={"intitule": "Examen", "date_debut": "2027-06-10",
                                                 "type": "autre"}).status_code == 400


def test_manuels_homologues_add_and_deactivate_hides_from_public_list(db, setup):
    c = client_for("exam@psie.ci")
    r = c.post("/commissions/manuels", data={"titre": "Grammaire arabe niveau 1", "matiere": "Arabe", "niveau": "CP",
                                             "editeur": "Editions PSIE", "date_homologation": "2026-09-01",
                                             "reference_decision": "CNVSP-2026-014"})
    assert r.status_code == 303
    m = db.query(models.ManuelHomologue).one()
    assert m.actif is True

    page = c.get("/manuels-homologues")       # un compte connecte voit aussi la page publique
    assert page.status_code == 200 and "Grammaire arabe niveau 1" in page.text
    data = c.get("/api/public/vitrine.json").json()
    assert any(row["titre"] == "Grammaire arabe niveau 1" for row in data["manuels_homologues"])

    r = c.post(f"/commissions/manuels/{m.id}/statut", data={})   # case decochee -> actif=""
    assert r.status_code == 303
    db.expire_all()
    assert db.get(models.ManuelHomologue, m.id).actif is False
    assert "Grammaire arabe niveau 1" not in c.get("/manuels-homologues").text
    data = c.get("/api/public/vitrine.json").json()
    assert not any(row["titre"] == "Grammaire arabe niveau 1" for row in data["manuels_homologues"])


def test_commissions_access_rules(db, setup, anon):
    assert client_for("den@psie.ci").get("/commissions").status_code == 200
    assert client_for("exam@psie.ci").get("/commissions").status_code == 200
    assert client_for("admin@psie.ci").get("/commissions").status_code == 200          # lecture seule
    assert client_for("com@psie.ci").get("/commissions").status_code == 403            # pas la rubrique
    assert client_for("rep-a@psie.ci").get("/commissions").status_code == 403          # pas un organe interne
    assert anon.get("/commissions").status_code == 303

    assert client_for("admin@psie.ci").post("/commissions/examens",
        data={"intitule": "X", "date_debut": "2027-01-01"}).status_code == 403          # lecture seule : pas d'ecriture
    assert client_for("com@psie.ci").post("/commissions/examens",
        data={"intitule": "X", "date_debut": "2027-01-01"}).status_code == 403

    assert client_for("rep-a@psie.ci").get("/manuels-homologues").status_code == 200   # page publique : accessible a tous
    assert anon.get("/manuels-homologues").status_code == 200
