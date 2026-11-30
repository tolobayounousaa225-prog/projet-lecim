"""Migrations idempotentes exécutées à chaque démarrage de l'application — sans
dépendance à un outil de migration externe. Chaque étape se protège elle-même par
une vérification d'état avant d'agir, donc elle n'a plus aucun effet après son
premier passage réussi."""

import logging
import random

from sqlalchemy import inspect, text

from .database import Base, SessionLocal, engine

logger = logging.getLogger("lecim.migrations")


def _add_unique_constraint_if_safe(table: str, columns: list[str], constraint_name: str) -> None:
    """Ajoute une contrainte d'unicité sur une table déjà existante en production,
    seulement si elle n'existe pas déjà ET si aucun doublon actuel ne bloquerait sa
    création — pour ne jamais faire planter le démarrage sur des données réelles.
    Si des doublons sont détectés, la contrainte n'est pas posée et un avertissement
    est loggé (à nettoyer manuellement avant qu'elle puisse être ajoutée)."""
    inspector = inspect(engine)
    if not inspector.has_table(table):
        return
    existing = {c["name"] for c in inspector.get_unique_constraints(table)}
    if constraint_name in existing:
        return
    col_list = ", ".join(columns)
    not_null = " AND ".join(f"{c} IS NOT NULL" for c in columns)
    with engine.connect() as conn:
        dup = conn.execute(text(
            f"SELECT 1 FROM {table} WHERE {not_null} GROUP BY {col_list} HAVING COUNT(*) > 1 LIMIT 1"
        )).first()
    if dup is not None:
        logger.warning(
            "Contrainte unique %s non ajoutée sur %s(%s) : des doublons existent déjà en "
            "base — nettoyez-les manuellement puis redémarrez l'application.",
            constraint_name, table, col_list,
        )
        return
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT {constraint_name} UNIQUE ({col_list})"))
    logger.info("Contrainte unique %s ajoutée sur %s(%s).", constraint_name, table, col_list)


def _fix_users_titulaire_uniqueness() -> None:
    """S'assure qu'au plus un compte titulaire existe par établissement (rétrograde
    en secrétaire tous les titulaires sauf le plus ancien, si plusieurs le sont déjà
    — séquelle possible d'une ancienne race condition), puis pose l'index unique
    partiel qui empêche que cela se reproduise."""
    from . import models

    inspector = inspect(engine)
    if not inspector.has_table("users"):
        return
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("users")}
    if "uq_user_etablissement_titulaire" in existing_indexes:
        return

    db = SessionLocal()
    try:
        etablissement_ids = [
            row[0]
            for row in db.query(models.User.etablissement_id)
            .filter(models.User.etablissement_id.isnot(None), models.User.is_etablissement_titulaire.is_(True))
            .distinct()
            .all()
        ]
        changed = False
        for etab_id in etablissement_ids:
            titulaires = (
                db.query(models.User)
                .filter(models.User.etablissement_id == etab_id, models.User.is_etablissement_titulaire.is_(True))
                .order_by(models.User.created_at)
                .all()
            )
            for extra in titulaires[1:]:
                extra.is_etablissement_titulaire = False
                changed = True
        if changed:
            db.commit()
    finally:
        db.close()

    with engine.begin() as conn:
        conn.execute(text(
            "CREATE UNIQUE INDEX uq_user_etablissement_titulaire ON users (etablissement_id) "
            "WHERE is_etablissement_titulaire = true AND etablissement_id IS NOT NULL"
        ))
    logger.info("Index unique partiel posé sur users (un seul titulaire par établissement).")


def _fix_users_delegation_titulaire_uniqueness() -> None:
    """Même logique que _fix_users_titulaire_uniqueness(), côté délégations : au
    plus un compte titulaire par délégation (tous les comptes délégation existants
    avant cette migration démarrent titulaires par défaut — ne rétrograder que les
    doublons éventuels, le plus ancien compte restant titulaire)."""
    from . import models

    inspector = inspect(engine)
    if not inspector.has_table("users"):
        return
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("users")}
    if "uq_user_delegation_titulaire" in existing_indexes:
        return

    db = SessionLocal()
    try:
        delegation_ids = [
            row[0]
            for row in db.query(models.User.delegation_id)
            .filter(models.User.delegation_id.isnot(None), models.User.is_delegation_titulaire.is_(True))
            .distinct()
            .all()
        ]
        changed = False
        for delegation_id in delegation_ids:
            titulaires = (
                db.query(models.User)
                .filter(models.User.delegation_id == delegation_id, models.User.is_delegation_titulaire.is_(True))
                .order_by(models.User.created_at)
                .all()
            )
            for extra in titulaires[1:]:
                extra.is_delegation_titulaire = False
                changed = True
        if changed:
            db.commit()
    finally:
        db.close()

    with engine.begin() as conn:
        conn.execute(text(
            "CREATE UNIQUE INDEX uq_user_delegation_titulaire ON users (delegation_id) "
            "WHERE is_delegation_titulaire = true AND delegation_id IS NOT NULL"
        ))
    logger.info("Index unique partiel posé sur users (un seul titulaire par délégation).")


def _fix_sondages_express_uniqueness() -> None:
    """S'assure qu'au plus un sondage express est actif à la fois (désactive tous
    les sondages actifs sauf le plus récent si plusieurs le sont déjà, séquelle
    possible d'une ancienne race condition), puis pose l'index unique partiel qui
    empêche que cela se reproduise."""
    from . import models

    inspector = inspect(engine)
    if not inspector.has_table("sondages_express"):
        return
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("sondages_express")}
    if "uq_sondage_express_one_active" in existing_indexes:
        return

    db = SessionLocal()
    try:
        actifs = (
            db.query(models.SondageExpress)
            .filter(models.SondageExpress.is_active.is_(True))
            .order_by(models.SondageExpress.created_at.desc())
            .all()
        )
        if len(actifs) > 1:
            for sondage in actifs[1:]:
                sondage.is_active = False
            db.commit()
    finally:
        db.close()

    with engine.begin() as conn:
        conn.execute(text(
            "CREATE UNIQUE INDEX uq_sondage_express_one_active "
            "ON sondages_express (is_active) WHERE is_active = true"
        ))
    logger.info("Index unique partiel posé sur sondages_express (un seul actif à la fois).")

# Coordonnées approximatives (chef-lieu) des localités de Côte d'Ivoire utilisées
# comme "bureau local" dans les fiches établissement importées. Sert uniquement à
# positionner les écoles sur la carte publique au niveau de la ville/commune —
# une précision au mètre près n'est ni disponible ni nécessaire pour cet usage.
LOCALITE_COORDS: dict[str, tuple[float, float]] = {
    "ABENGOUROU": (6.7297, -3.4964),
    "ABIDJAN/ABOBO": (5.4297, -4.0447),
    "ABOBO": (5.4297, -4.0447),
    "ABOISSO": (5.4703, -3.2058),
    "ADJAME": (5.3599, -4.0247),
    "ADZOPE": (6.1042, -3.8628),
    "ANYAMA": (5.4949, -4.0511),
    "BONDOUKOU": (8.0402, -2.8000),
    "BOUAKE": (7.6906, -5.0300),
    "BOUNA": (9.2667, -3.0000),
    "DABOU": (5.3197, -4.3775),
    "DIANRA": (8.3500, -6.2000),
    "DIVO": (5.8372, -5.3572),
    "FERKE": (9.6000, -5.2000),
    "GBELEBAN": (9.7500, -7.4500),
    "GRAND LAHOU": (5.1414, -5.0197),
    "ISSIA": (6.4886, -6.5850),
    "KORHOGO": (9.4580, -5.6296),
    "KOUMASSI": (5.2939, -3.9569),
    "LAKOTA": (5.8500, -5.6833),
    "MAN": (7.4125, -7.5533),
    "MANKONO": (8.0575, -6.1875),
    "ODIENNE": (9.5062, -7.5654),
    "SAN PEDRO": (4.7485, -6.6363),
    "SEGUELA": (7.9614, -6.6731),
    "SINFRA": (6.6167, -5.9167),
    "SOUBRE": (5.7846, -6.5926),
    "VAVOUA": (7.3833, -6.4667),
    "YAMOUSSOUKRO": (6.8276, -5.2893),
    "YOPOUGON": (5.3453, -4.0725),
    "ZOUKOUGBEU": (6.9667, -6.0500),
}


# Découpage administratif officiel de Côte d'Ivoire : 14 districts au total — 2
# districts autonomes (Abidjan, Yamoussoukro), sans région propre — et 12 districts
# « ordinaires », eux-mêmes subdivisés en 31 régions au total. Chaque région
# appartient à exactement un des 12 districts ordinaires.
REGION_TO_DISTRICT: dict[str, str] = {
    "Agnéby-Tiassa": "District des Lagunes",
    "Grands-Ponts": "District des Lagunes",
    "La Mé": "District des Lagunes",
    "Gbôklé": "District du Bas-Sassandra",
    "Nawa": "District du Bas-Sassandra",
    "San-Pédro": "District du Bas-Sassandra",
    "Indénié-Djuablin": "District de la Comoé",
    "Sud-Comoé": "District de la Comoé",
    "Folon": "District du Denguélé",
    "Kabadougou": "District du Denguélé",
    "Gôh": "District du Gôh-Djiboua",
    "Lôh-Djiboua": "District du Gôh-Djiboua",
    "Bélier": "District des Lacs",
    "Iffou": "District des Lacs",
    "Moronou": "District des Lacs",
    "N'Zi": "District des Lacs",
    "Cavally": "District des Montagnes",
    "Guémon": "District des Montagnes",
    "Tonkpi": "District des Montagnes",
    "Haut-Sassandra": "District du Sassandra-Marahoué",
    "Marahoué": "District du Sassandra-Marahoué",
    "Gbêkê": "District de la Vallée du Bandama",
    "Hambol": "District de la Vallée du Bandama",
    "Bafing": "District du Woroba",
    "Béré": "District du Woroba",
    "Worodougou": "District du Woroba",
    "Bounkani": "District du Zanzan",
    "Gontougo": "District du Zanzan",
    "Bagoué": "District des Savanes",
    "Poro": "District des Savanes",
    "Tchologo": "District des Savanes",
}

# Correspondance commune/ville (valeur de bureau_local) -> (district, region). Les
# communes des 2 districts autonomes n'ont pas de région ; toutes les autres ont
# à la fois leur région et le district ordinaire dont elle dépend (via
# REGION_TO_DISTRICT ci-dessus). Sert uniquement de pré-remplissage au démarrage
# pour les communes reconnues ; toute commune absente de cette table laisse
# district/région vides, à compléter manuellement par l'admin.
COMMUNE_DISTRICT_REGION: dict[str, tuple[str | None, str | None]] = {
    "ABIDJAN/ABOBO": ("District Autonome d'Abidjan", None),
    "ABOBO": ("District Autonome d'Abidjan", None),
    "ADJAME": ("District Autonome d'Abidjan", None),
    "ANYAMA": ("District Autonome d'Abidjan", None),
    "KOUMASSI": ("District Autonome d'Abidjan", None),
    "YOPOUGON": ("District Autonome d'Abidjan", None),
    "YAMOUSSOUKRO": ("District Autonome de Yamoussoukro", None),
    "ABENGOUROU": (REGION_TO_DISTRICT["Indénié-Djuablin"], "Indénié-Djuablin"),
    "ABOISSO": (REGION_TO_DISTRICT["Sud-Comoé"], "Sud-Comoé"),
    "ADZOPE": (REGION_TO_DISTRICT["La Mé"], "La Mé"),
    "BONDOUKOU": (REGION_TO_DISTRICT["Gontougo"], "Gontougo"),
    "BOUAKE": (REGION_TO_DISTRICT["Gbêkê"], "Gbêkê"),
    "BOUNA": (REGION_TO_DISTRICT["Bounkani"], "Bounkani"),
    "DABOU": (REGION_TO_DISTRICT["Grands-Ponts"], "Grands-Ponts"),
    "DIANRA": (REGION_TO_DISTRICT["Worodougou"], "Worodougou"),
    "DIVO": (REGION_TO_DISTRICT["Lôh-Djiboua"], "Lôh-Djiboua"),
    "FERKE": (REGION_TO_DISTRICT["Tchologo"], "Tchologo"),
    "GBELEBAN": (REGION_TO_DISTRICT["Folon"], "Folon"),
    "GRAND LAHOU": (REGION_TO_DISTRICT["Grands-Ponts"], "Grands-Ponts"),
    "ISSIA": (REGION_TO_DISTRICT["Haut-Sassandra"], "Haut-Sassandra"),
    "KORHOGO": (REGION_TO_DISTRICT["Poro"], "Poro"),
    "LAKOTA": (REGION_TO_DISTRICT["Lôh-Djiboua"], "Lôh-Djiboua"),
    "MAN": (REGION_TO_DISTRICT["Tonkpi"], "Tonkpi"),
    "MANKONO": (REGION_TO_DISTRICT["Béré"], "Béré"),
    "ODIENNE": (REGION_TO_DISTRICT["Kabadougou"], "Kabadougou"),
    "SAN PEDRO": (REGION_TO_DISTRICT["San-Pédro"], "San-Pédro"),
    "SEGUELA": (REGION_TO_DISTRICT["Worodougou"], "Worodougou"),
    "SINFRA": (REGION_TO_DISTRICT["Marahoué"], "Marahoué"),
    "SOUBRE": (REGION_TO_DISTRICT["Nawa"], "Nawa"),
    "VAVOUA": (REGION_TO_DISTRICT["Haut-Sassandra"], "Haut-Sassandra"),
    "ZOUKOUGBEU": (REGION_TO_DISTRICT["Haut-Sassandra"], "Haut-Sassandra"),
}


def _deduire_district_region_depuis_commune() -> None:
    """Pré-remplit district/région à partir de la commune (bureau_local) pour les
    établissements qui n'ont ni l'un ni l'autre — ne touche jamais un
    établissement où l'un des deux est déjà renseigné (saisie manuelle admin
    prioritaire), et laisse vide si la commune n'est pas dans la table de
    correspondance ci-dessus."""
    from . import models

    db = SessionLocal()
    try:
        etablissements = (
            db.query(models.Etablissement)
            .filter(models.Etablissement.district.is_(None), models.Etablissement.region.is_(None))
            .all()
        )
        changed = False
        for e in etablissements:
            match = COMMUNE_DISTRICT_REGION.get((e.bureau_local or "").strip().upper())
            if not match:
                continue
            e.district, e.region = match
            changed = True
        if changed:
            db.commit()
    finally:
        db.close()


def _deduire_district_depuis_region() -> None:
    """Complète le district (l'un des 12 districts ordinaires) pour les
    établissements qui ont déjà une région renseignée mais pas de district —
    nécessaire car le découpage comporte en réalité 12 districts ordinaires (en
    plus des 2 districts autonomes), chaque région dépendant de l'un d'eux. Ne
    touche jamais un district déjà renseigné (saisie manuelle admin prioritaire)."""
    from . import models

    db = SessionLocal()
    try:
        etablissements = (
            db.query(models.Etablissement)
            .filter(models.Etablissement.district.is_(None), models.Etablissement.region.isnot(None))
            .all()
        )
        changed = False
        for e in etablissements:
            district = REGION_TO_DISTRICT.get((e.region or "").strip())
            if not district:
                continue
            e.district = district
            changed = True
        if changed:
            db.commit()
    finally:
        db.close()


def _geocode_etablissements_sans_coordonnees() -> None:
    """Positionne sur la carte les établissements dont la localité est reconnue
    mais qui n'ont pas encore de coordonnées précises — ne touche jamais un
    établissement ayant déjà une latitude/longitude (renseignée manuellement ou
    plus précisément par la suite)."""
    from . import models

    db = SessionLocal()
    try:
        etablissements = (
            db.query(models.Etablissement)
            .filter(models.Etablissement.latitude.is_(None), models.Etablissement.bureau_local.isnot(None))
            .all()
        )
        changed = False
        for e in etablissements:
            coords = LOCALITE_COORDS.get((e.bureau_local or "").strip().upper())
            if not coords:
                continue
            # Dispersion legere et deterministe (memes ecarts a chaque execution)
            # pour eviter que toutes les ecoles d'une meme ville se superposent.
            rng = random.Random(e.id)
            jitter_lat = (rng.random() - 0.5) * 0.06
            jitter_lon = (rng.random() - 0.5) * 0.06
            e.latitude = coords[0] + jitter_lat
            e.longitude = coords[1] + jitter_lon
            changed = True
        if changed:
            db.commit()
    finally:
        db.close()


def run_startup_migrations() -> None:
    inspector = inspect(engine)

    if inspector.has_table("adhesion_requests"):
        columns = {c["name"] for c in inspector.get_columns("adhesion_requests")}
        if "code_demande" not in columns:
            # Ancien schéma (fonctionnalité introduite juste avant ce circuit complet,
            # sans donnée réelle en production) — recréée avec le nouveau schéma.
            with engine.begin() as conn:
                conn.execute(text("DROP TABLE adhesion_requests CASCADE"))

    if inspector.has_table("partenaires"):
        columns = {c["name"] for c in inspector.get_columns("partenaires")}
        if "logo_path" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE partenaires ADD COLUMN logo_path VARCHAR(500)"))
        if "projet_id" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE partenaires ADD COLUMN projet_id INTEGER"))

    if inspector.has_table("photos"):
        columns = {c["name"] for c in inspector.get_columns("photos")}
        if "is_public" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE photos ADD COLUMN is_public BOOLEAN DEFAULT FALSE"))

    if inspector.has_table("etablissements"):
        columns = {c["name"] for c in inspector.get_columns("etablissements")}
        if "statut_agrement" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN statut_agrement VARCHAR(20) DEFAULT 'en_cours'"))
        if "date_expiration_agrement" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN date_expiration_agrement DATE"))
        if "is_ecole_modele" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN is_ecole_modele BOOLEAN DEFAULT FALSE"))
        if "categorie" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN categorie VARCHAR(20) DEFAULT 'membre'"))
        if "district" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN district VARCHAR(255)"))
        if "region" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE etablissements ADD COLUMN region VARCHAR(255)"))

    if inspector.has_table("news_posts"):
        columns = {c["name"] for c in inspector.get_columns("news_posts")}
        if "is_urgent" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE news_posts ADD COLUMN is_urgent BOOLEAN DEFAULT FALSE"))
        if "push_sent_at" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE news_posts ADD COLUMN push_sent_at TIMESTAMP"))

    if inspector.has_table("resultats_examens"):
        columns = {c["name"] for c in inspector.get_columns("resultats_examens")}
        if "nombre_admis_garcons" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE resultats_examens ADD COLUMN nombre_admis_garcons INTEGER DEFAULT 0"))
        if "nombre_admis_filles" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE resultats_examens ADD COLUMN nombre_admis_filles INTEGER DEFAULT 0"))

    if inspector.has_table("gouvernance_membres"):
        columns = {c["name"] for c in inspector.get_columns("gouvernance_membres")}
        if "niveau" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE gouvernance_membres ADD COLUMN niveau VARCHAR(20) DEFAULT 'autre'"))
        if "parent_id" not in columns:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE gouvernance_membres ADD COLUMN parent_id INTEGER "
                    "REFERENCES gouvernance_membres(id) ON DELETE SET NULL"
                ))

    if inspector.has_table("membres"):
        columns = {c["name"] for c in inspector.get_columns("membres")}
        if "photo_path" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE membres ADD COLUMN photo_path VARCHAR(500)"))

    if inspector.has_table("reunions"):
        columns = {c["name"] for c in inspector.get_columns("reunions")}
        if "checkin_token" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE reunions ADD COLUMN checkin_token VARCHAR(64) UNIQUE"))

    if inspector.has_table("taches_personnelles"):
        columns = {c["name"] for c in inspector.get_columns("taches_personnelles")}
        if "retard_rappel_envoye" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE taches_personnelles ADD COLUMN retard_rappel_envoye BOOLEAN DEFAULT FALSE"))

    if inspector.has_table("depenses"):
        columns = {c["name"] for c in inspector.get_columns("depenses")}
        if "projet_id" not in columns:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE depenses ADD COLUMN projet_id INTEGER REFERENCES projets(id) ON DELETE SET NULL"
                ))

    if inspector.has_table("ressources_officielles"):
        columns = {c["name"] for c in inspector.get_columns("ressources_officielles")}
        if "niveau" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE ressources_officielles ADD COLUMN niveau VARCHAR(10)"))

    if inspector.has_table("courriers"):
        columns = {c["name"] for c in inspector.get_columns("courriers")}
        if "statut_reponse" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE courriers ADD COLUMN statut_reponse VARCHAR(20)"))
        if "delai_relance_jours" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE courriers ADD COLUMN delai_relance_jours INTEGER DEFAULT 7"))
        if "relance_envoyee" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE courriers ADD COLUMN relance_envoyee BOOLEAN DEFAULT FALSE"))

    if inspector.has_table("reunions"):
        reunions_columns = {c["name"] for c in inspector.get_columns("reunions")}
        if "heure" not in reunions_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE reunions ADD COLUMN heure TIME"))
        if "visio_reminder_sent" not in reunions_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE reunions ADD COLUMN visio_reminder_sent BOOLEAN DEFAULT FALSE"))

    if inspector.has_table("users"):
        users_columns = {c["name"] for c in inspector.get_columns("users")}
        if "two_factor_enabled" not in users_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN two_factor_enabled BOOLEAN DEFAULT FALSE"))
        if "is_delegation_titulaire" not in users_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE users ADD COLUMN is_delegation_titulaire BOOLEAN DEFAULT TRUE"))

    if inspector.has_table("diplomes"):
        diplomes_columns = {c["name"] for c in inspector.get_columns("diplomes")}
        if "date_naissance" not in diplomes_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE diplomes ADD COLUMN date_naissance DATE"))

    if inspector.has_table("cartes_membres"):
        cartes_membres_columns = {c["name"] for c in inspector.get_columns("cartes_membres")}
        if "lieu_naissance" not in cartes_membres_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE cartes_membres ADD COLUMN lieu_naissance VARCHAR(255)"))
        if "expiration_alert_envoyee" not in cartes_membres_columns:
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE cartes_membres ADD COLUMN expiration_alert_envoyee BOOLEAN DEFAULT FALSE")
                )

    if inspector.has_table("adhesion_requests"):
        adhesion_requests_columns = {c["name"] for c in inspector.get_columns("adhesion_requests")}
        if "delegation_id" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE adhesion_requests ADD COLUMN delegation_id INTEGER REFERENCES delegations(id)"))
        if "delegation_avis" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE adhesion_requests ADD COLUMN delegation_avis VARCHAR(20)"))
        if "delegation_notes" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE adhesion_requests ADD COLUMN delegation_notes TEXT"))
        if "delegation_avis_par_id" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE adhesion_requests ADD COLUMN delegation_avis_par_id INTEGER "
                    "REFERENCES users(id) ON DELETE SET NULL"
                ))
        if "delegation_avis_at" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE adhesion_requests ADD COLUMN delegation_avis_at TIMESTAMP"))
        if "etablissement_cree_id" not in adhesion_requests_columns:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE adhesion_requests ADD COLUMN etablissement_cree_id INTEGER "
                    "REFERENCES etablissements(id) ON DELETE SET NULL"
                ))

    if inspector.has_table("password_reset_requests"):
        temp_password_col = next(
            (c for c in inspector.get_columns("password_reset_requests") if c["name"] == "temp_password"),
            None,
        )
        # Autorise NULL pour pouvoir effacer le mot de passe temporaire une
        # fois utilise/communique, au lieu de le laisser en clair en base
        # indefiniment (durcissement de securite).
        if temp_password_col is not None and not temp_password_col["nullable"]:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE password_reset_requests ALTER COLUMN temp_password DROP NOT NULL"))

    Base.metadata.create_all(bind=engine)

    if inspector.has_table("etablissements"):
        _geocode_etablissements_sans_coordonnees()
        _deduire_district_region_depuis_commune()
        _deduire_district_depuis_region()

    # Contraintes d'unicité ajoutées après coup — protègent contre des doublons
    # silencieux (adhésion payée deux fois, résultat d'examen saisi deux fois,
    # deux cartes/matricules identiques) qu'une simple vérification applicative
    # ne suffit pas à empêcher sous concurrence.
    _add_unique_constraint_if_safe("adhesions", ["etablissement_id"], "uq_adhesion_etablissement")
    _add_unique_constraint_if_safe(
        "resultats_examens", ["etablissement_id", "annee_scolaire", "type_examen"], "uq_resultat_etab_annee_examen"
    )
    _add_unique_constraint_if_safe("cartes_membres", ["numero_carte"], "cartes_membres_numero_carte_key")
    _add_unique_constraint_if_safe("cartes_scolaires", ["matricule"], "cartes_scolaires_matricule_key")
    _fix_sondages_express_uniqueness()
    _fix_users_titulaire_uniqueness()
    _fix_users_delegation_titulaire_uniqueness()

    # Index sur les colonnes de clé étrangère les plus filtrées (rapports
    # pluriannuels, portail établissement) — absents par défaut sur une table déjà
    # créée sans eux, contrairement à ce qu'implique models.py pour une base neuve.
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_cotisations_etablissement_id ON cotisations (etablissement_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_effectifs_etablissement_id ON effectifs (etablissement_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_resultats_examens_etablissement_id ON resultats_examens (etablissement_id)"))
