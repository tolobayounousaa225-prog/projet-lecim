import datetime

from app import charts, models

from .conftest import client_for, make_faitiere, make_user


def test_bars_escape_text_scale_and_describe():
    svg = str(charts.bars([("<script>alert(1)</script>", 10), ("B", 5), ("C", 0)], "Élèves"))
    assert "<script>" not in svg and "&lt;script&gt;" in svg
    assert 'role="img"' in svg and "<title>Élèves</title>" in svg and "<desc>" in svg
    assert svg.count("<rect") == 2                                       # une valeur nulle ne dessine pas de barre
    assert charts.bars([], "x") == ""


def test_stacked_and_line_degrade_gracefully():
    svg = str(charts.stacked([("A", [3, 7])], ["Fr", "Ar"], "Personnel"))
    assert "c2" in svg
    assert charts.line([("2025", 10)], "x") == ""                        # une seule année : pas de courbe
    assert charts.line([("2025", None), ("2026", None)], "x") == ""
    svg = str(charts.line([("2024", 100), ("2025", 150.5), ("2026", 120)], "Élèves"))
    assert "<path" in svg and "150.5" in svg and svg.count("<circle") == 3


def test_stacked_has_clickable_legend_and_segment_tooltips():
    svg = str(charts.stacked([("A", [3, 7])], ["Fr", "Ar"], "Personnel"))
    assert svg.count('class="legend-item"') == 2 and 'data-series="1"' in svg and 'data-series="2"' in svg
    assert "<title>A — Fr : 3</title>" in svg and "<title>A — Ar : 7</title>" in svg
    assert 'tabindex="0"' in svg and 'role="button"' in svg
    assert "<script" not in svg                                           # pur SVG, aucun script embarqué


def test_line_multi_compares_two_series_with_legend():
    assert charts.line_multi([("Seule", [("2025", 10)])], "x") == ""      # une seule série : pas de comparaison
    svg = str(charts.line_multi(
        [("LECIM", [("2024", 80.0), ("2025", 90.0)]), ("Moyenne", [("2024", 70.0), ("2025", 75.0)])],
        "Taux de réussite", " %"))
    assert svg.count('class="legend-item"') == 2
    assert 'class="ln1"' in svg and 'class="ln2"' in svg
    assert svg.count("<path") == 2 and "<circle" in svg
    assert "LECIM — 2025 : 90 %" in svg and "Moyenne — 2024 : 70 %" in svg
    assert "<script" not in svg

    rows_a = [{"annee": 2024, "taux": 80.0}, {"annee": 2025, "taux": 90.0}]
    rows_b = [{"annee": 2024, "taux": 70.0}, {"annee": 2025, "taux": 75.0}]
    from_helper = str(charts.line_multi_from([("LECIM", rows_a), ("Moyenne", rows_b)], "annee", "taux", "Taux de réussite", " %"))
    assert from_helper == svg


def test_statistics_pages_embed_the_charts_without_any_script(db):
    a, b = make_faitiere(db, "LECIM"), make_faitiere(db, "IQRA")
    make_user(db, "rep@psie.ci", "faitiere", faitiere_id=a.id)
    make_user(db, "den@psie.ci", "den")
    rep = client_for("rep@psie.ci")
    year = datetime.date.today().year
    rep.post(f"/faitieres/{a.id}/ecoles", data={"nom": "École A"})
    e = db.query(models.Ecole).one()
    for y in (year - 1, year):
        rep.post(f"/faitieres/{a.id}/ecoles/{e.id}/recensement", data={"annee": str(y), "eleves": str(100 + y % 7), "ens_francophone": "3", "ens_arabisant": "2"})
    for y in (year - 1, year):
        rep.post(f"/faitieres/{a.id}/ecoles/{e.id}/examens", data={"annee": str(y), "examen": "cepe", "inscrits": "20", "admis": "15"})
    for page in (rep.get(f"/faitieres/{a.id}/statistiques").text, client_for("den@psie.ci").get("/statistiques").text):
        assert "<svg" in page and 'role="img"' in page and page.count("<script") == 1 and "psie.js" in page
    own = rep.get(f"/faitieres/{a.id}/statistiques").text
    assert "75 %" in own
    assert 'class="ln2"' in own and "École A" not in own and "IQRA" not in own   # comparaison vs moyenne, sans nommer les autres
    assert 'class="ln2"' not in client_for("den@psie.ci").get("/statistiques").text   # pas de comparaison sur la vue d'ensemble
