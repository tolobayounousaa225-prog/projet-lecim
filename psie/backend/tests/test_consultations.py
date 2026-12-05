"""Consultations legeres entre faitieres (sondage simple, hors Assemblee Generale) : pas de quorum,
pas de proces-verbal, une reponse par faitiere, remplacable tant que la consultation est ouverte."""
import pytest

from app import models

from .conftest import client_for, make_faitiere, make_user


@pytest.fixture
def setup(db):
    a, b = make_faitiere(db, "LECIM"), make_faitiere(db, "IQRA")
    make_user(db, "sec@psie.ci", "secretaire")
    make_user(db, "com@psie.ci", "communication")
    make_user(db, "rep-a@psie.ci", "faitiere", faitiere_id=a.id)
    make_user(db, "rep-b@psie.ci", "faitiere", faitiere_id=b.id)
    return a, b


def test_consultation_lifecycle_with_options(db, setup):
    a, b = setup
    sec = client_for("sec@psie.ci")
    r = sec.post("/consultations", data={"titre": "Horaire des examens 2027", "description": "Avis rapide",
                                         "options": "Matin\nApres-midi"})
    assert r.status_code == 303
    c = db.query(models.Consultation).one()
    assert c.statut == "ouverte" and c.options_list == ["Matin", "Apres-midi"]

    rep_a = client_for("rep-a@psie.ci")
    assert rep_a.post(f"/consultations/{c.id}/repondre", data={"reponse": "Soir"}).status_code == 400   # pas une option proposee
    assert rep_a.post(f"/consultations/{c.id}/repondre", data={"reponse": "Matin", "commentaire": "Plus simple"}).status_code == 303
    assert db.query(models.ReponseConsultation).count() == 1

    assert rep_a.post(f"/consultations/{c.id}/repondre", data={"reponse": "Apres-midi"}).status_code == 303   # remplace, ne duplique pas
    db.expire_all()
    assert db.query(models.ReponseConsultation).count() == 1
    assert db.query(models.ReponseConsultation).one().reponse == "Apres-midi"

    page = sec.get("/consultations")
    assert page.status_code == 200 and "Apres-midi" in page.text and "LECIM" in page.text

    assert sec.post(f"/consultations/{c.id}/statut", data={"statut": "cloturee"}).status_code == 303
    db.expire_all()
    assert db.get(models.Consultation, c.id).statut == "cloturee"
    rep_b = client_for("rep-b@psie.ci")
    assert rep_b.post(f"/consultations/{c.id}/repondre", data={"reponse": "Matin"}).status_code == 400   # cloturee


def test_consultation_free_text_without_options(db, setup):
    a, _ = setup
    sec = client_for("sec@psie.ci")
    sec.post("/consultations", data={"titre": "Avis sur le futur siege"})
    c = db.query(models.Consultation).one()
    assert c.options_list == []

    rep_a = client_for("rep-a@psie.ci")
    assert rep_a.post(f"/consultations/{c.id}/repondre", data={"reponse": "Favorable, sous condition de proximite"}).status_code == 303
    assert rep_a.post(f"/consultations/{c.id}/repondre", data={"reponse": ""}).status_code == 400


def test_consultation_access_rules(db, setup, anon):
    assert client_for("sec@psie.ci").post("/consultations", data={"titre": "X"}).status_code == 303
    assert client_for("com@psie.ci").post("/consultations", data={"titre": "Y"}).status_code == 403      # pas la rubrique « membres »
    assert client_for("rep-a@psie.ci").post("/consultations", data={"titre": "Z"}).status_code == 403    # pas un organe interne
    assert anon.get("/consultations").status_code == 303

    c = db.query(models.Consultation).one()
    assert client_for("com@psie.ci").post(f"/consultations/{c.id}/repondre", data={"reponse": "Oui"}).status_code == 403   # un organe interne ne repond pas
