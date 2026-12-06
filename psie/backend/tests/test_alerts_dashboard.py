"""Alertes : tuile « consultations ouvertes » sur le tableau de bord interne, et carte « Alertes »
sur la fiche d'une faitiere (echeances en retard, dossier incomplet, consultation sans reponse)."""
import datetime

from app import models

from .conftest import client_for, make_faitiere, make_user


def test_admin_dashboard_shows_open_consultations_tile(db):
    make_user(db, "sec@psie.ci", "secretaire")
    sec = client_for("sec@psie.ci")
    sec.post("/consultations", data={"titre": "Horaire 2027"})
    page = sec.get("/admin").text
    assert '<a href="/consultations">1</a>' in page


def test_faitiere_page_shows_alerts_for_late_dues_missing_dossier_and_pending_consultation(db):
    a = make_faitiere(db, "LECIM")
    rep = client_for(make_user(db, "rep@psie.ci", "faitiere", faitiere_id=a.id).email)
    past = datetime.date.today() - datetime.timedelta(days=10)
    db.add(models.Echeance(faitiere_id=a.id, type="annuelle", annee=past.year, libelle="Cotisation",
                           montant_du=100000, date_limite=past))
    db.commit()
    sec = client_for(make_user(db, "sec@psie.ci", "secretaire").email)
    sec.post("/consultations", data={"titre": "Horaire 2027"})

    page = rep.get(f"/faitieres/{a.id}").text
    assert "alert-card" in page
    assert "échéance(s) impayée(s) ou en retard" in page
    assert "étape(s) du dossier à compléter" in page
    assert "consultation(s) en attente de votre réponse" in page
    assert 'href="#dues"' in page and 'href="#dossier"' in page and 'href="/consultations"' in page


def test_faitiere_page_has_no_alert_card_when_everything_is_fine(db):
    a = make_faitiere(db, "LECIM")
    # Un organe interne sans acces aux rubriques « ecoles » ni « finances » (dash=None, pas d'echeance
    # visible) et sans consultation ouverte ne voit aucune alerte : le cloisonnement ne doit rien inventer.
    com = client_for(make_user(db, "com@psie.ci", "communication").email)
    page = com.get(f"/faitieres/{a.id}").text
    assert "alert-card" not in page
