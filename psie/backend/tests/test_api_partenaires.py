"""API publique documentée (`/api/v1/...`) et gestion des cles API revocables (`/api-keys`)."""
import re

from app import models

from .conftest import client_for, make_user


def _create_key(admin, label="Partenaire test"):
    page = admin.post("/api-keys", data={"label": label}).text
    m = re.search(r"<code>(psie_[^<]+)</code>", page)
    assert m, page
    return m.group(1)


def test_admin_only_can_reach_api_keys_page(db):
    make_user(db, "admin@psie.ci", "admin")
    make_user(db, "den@psie.ci", "den")
    admin = client_for("admin@psie.ci")
    den = client_for("den@psie.ci")
    assert admin.get("/api-keys").status_code == 200
    assert den.get("/api-keys").status_code == 403
    assert den.post("/api-keys", data={"label": "x"}).status_code == 403


def test_create_shows_plaintext_key_once_never_again(db):
    make_user(db, "admin@psie.ci", "admin")
    admin = client_for("admin@psie.ci")
    plain = _create_key(admin)
    assert plain.startswith("psie_")

    listing = admin.get("/api-keys").text
    assert plain not in listing
    key = db.query(models.ApiKey).one()
    assert key.key_hash != plain
    assert key.key_prefix == plain[:12]


def test_valid_key_grants_access_to_the_three_partner_endpoints(db):
    make_user(db, "admin@psie.ci", "admin")
    admin = client_for("admin@psie.ci")
    plain = _create_key(admin)
    headers = {"X-API-Key": plain}

    r = admin.get("/api/v1/statistiques", headers=headers)
    assert r.status_code == 200
    assert set(r.json()) >= {"annee", "nb_faitieres", "ecoles", "eleves", "personnel", "taux_reussite", "taux_recouvrement"}

    assert admin.get("/api/v1/manuels-homologues", headers=headers).status_code == 200
    assert admin.get("/api/v1/faitieres", headers=headers).status_code == 200

    key = db.query(models.ApiKey).one()
    assert key.last_used_at is not None


def test_missing_or_invalid_key_is_rejected(db):
    make_user(db, "admin@psie.ci", "admin")
    admin = client_for("admin@psie.ci")
    _create_key(admin)

    assert admin.get("/api/v1/statistiques").status_code == 401
    assert admin.get("/api/v1/statistiques", headers={"X-API-Key": "psie_n-importe-quoi"}).status_code == 401


def test_revoked_key_stops_working(db):
    make_user(db, "admin@psie.ci", "admin")
    admin = client_for("admin@psie.ci")
    plain = _create_key(admin)
    key = db.query(models.ApiKey).one()

    r = admin.get("/api/v1/statistiques", headers={"X-API-Key": plain})
    assert r.status_code == 200

    admin.post(f"/api-keys/{key.id}/revoke")
    page = admin.get("/api-keys").text
    assert f"/api-keys/{key.id}/revoke" not in page       # plus de bouton « révoquer » pour une clé déjà révoquée

    r = admin.get("/api/v1/statistiques", headers={"X-API-Key": plain})
    assert r.status_code == 401


def test_summary_data_never_names_a_single_faitiere(db):
    """Les mêmes garanties de vie privée que la vitrine publique (`stats.public_summary`) : aucun
    chiffre par faîtière dans la réponse de /api/v1/statistiques."""
    make_user(db, "admin@psie.ci", "admin")
    admin = client_for("admin@psie.ci")
    plain = _create_key(admin)
    data = admin.get("/api/v1/statistiques", headers={"X-API-Key": plain}).json()
    assert "faitiere" not in str(data).lower() or "nb_faitieres" in data
    assert all(not isinstance(v, (list, dict)) for v in data.values())
