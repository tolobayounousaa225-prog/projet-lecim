"""Export Excel (.xlsx) : meme contenu que les exports CSV deja testes, verifie avec openpyxl."""
import datetime
import io

from openpyxl import load_workbook

from app import models

from .conftest import client_for, make_faitiere, make_user

XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _sheet_values(content: bytes) -> list[list]:
    wb = load_workbook(io.BytesIO(content))
    return [list(row) for row in wb.active.iter_rows(values_only=True)]


def test_statistiques_xlsx(db):
    a = make_faitiere(db, "LECIM")
    db.add(models.Ecole(faitiere_id=a.id, nom="Ecole A", niveau="primaire"))
    db.commit()
    make_user(db, "den@psie.ci", "den")
    r = client_for("den@psie.ci").get("/statistiques.xlsx")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX_MEDIA
    rows = _sheet_values(r.content)
    assert rows[0][0] == "Faîtière" and any(row[0] == "LECIM" for row in rows[1:])

    rep = make_user(db, "rep@psie.ci", "faitiere", faitiere_id=a.id)
    assert client_for("rep@psie.ci").get("/statistiques.xlsx").status_code == 403


def test_ecoles_export_xlsx(db):
    a = make_faitiere(db, "LECIM")
    e = models.Ecole(faitiere_id=a.id, nom="Ecole A", niveau="primaire")
    db.add(e)
    db.commit()
    rep = client_for(make_user(db, "rep@psie.ci", "faitiere", faitiere_id=a.id).email)
    r = rep.get(f"/faitieres/{a.id}/export-ecoles.xlsx")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX_MEDIA
    rows = _sheet_values(r.content)
    assert rows[0][0] == "École" and rows[1][0] == "Ecole A"

    # Garde globale (visibility_guard) : la rubrique est « ecoles », pas « membres » — un organe qui a
    # l'une sans l'autre doit etre traite pareil pour le .xlsx que pour le .csv deja protege.
    formation = client_for(make_user(db, "form@psie.ci", "formation").email)   # ecoles:2, pas de "membres"
    assert formation.get(f"/faitieres/{a.id}/export-ecoles.xlsx").status_code == 200
    assert formation.get(f"/faitieres/{a.id}/export-ecoles.csv").status_code == 200


def test_cotisations_export_xlsx(db):
    a = make_faitiere(db, "LECIM")
    annee = datetime.date.today().year
    db.add(models.Echeance(faitiere_id=a.id, type="annuelle", annee=annee, libelle="Cotisation", montant_du=100000))
    db.commit()
    make_user(db, "fin@psie.ci", "finances")
    r = client_for("fin@psie.ci").get(f"/cotisations/export.xlsx?annee={annee}")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX_MEDIA
    rows = _sheet_values(r.content)
    assert rows[0][0] == "Faîtière" and any(row[0] == "LECIM" and row[2] == 100000 for row in rows[1:])


def test_etat_financier_xlsx(db):
    make_user(db, "fin@psie.ci", "finances")
    annee = datetime.date.today().year
    r = client_for("fin@psie.ci").get(f"/etat-financier.xlsx?annee={annee}")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX_MEDIA
    rows = _sheet_values(r.content)
    assert "RECETTES" in rows[2]


def test_audit_export_xlsx(db):
    make_user(db, "admin@psie.ci", "admin")
    r = client_for("admin@psie.ci").get("/audit.xlsx")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX_MEDIA
    rows = _sheet_values(r.content)
    assert rows[0][:2] == ["Date", "Personne"]

    den = client_for(make_user(db, "den@psie.ci", "den").email)
    assert den.get("/audit.xlsx").status_code == 403
