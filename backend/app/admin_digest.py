"""Digest matinal par e-mail : chaque compte du Bureau Exécutif National (pas
les portails établissement/délégation, qui ont leur propre badge de messages
non lus) reçoit un récapitulatif de ce qui lui revient de traiter ce jour.

Réutilise `User.pending_action_counts()` — le même compteur déjà affiché dans
la barre latérale admin (`admin/base.html`) — pour ne jamais désynchroniser
le contenu de l'e-mail de ce qui est réellement affiché à la connexion."""

from . import models
from .database import SessionLocal
from .email_utils import send_email

# Libellé et rubrique affichés dans l'e-mail pour chaque clé de
# pending_action_counts() — mêmes libellés que admin/base.html.
DIGEST_LABELS = {
    "ressources": "Bibliothèque pédagogique (ressources non publiées)",
    "dons": "Dons déclarés (non confirmés)",
    "demandes_etablissements": "Demandes des établissements",
    "adhesion_requests": "Demandes d'adhésion",
    "cartes_scolaires": "Cartes scolaires (à valider)",
    "cartes": "Cartes de membres (à valider)",
    "messagerie": "Messagerie établissements (non lus)",
    "messagerie_delegations": "Messagerie délégations (non lus)",
    "matrices_action": "Matrices d'action du BEN (actions en retard)",
}


def send_admin_digests() -> int:
    """Envoie un e-mail à chaque compte BEN ayant au moins un élément en
    attente qui le concerne. Retourne le nombre d'e-mails envoyés."""
    db = SessionLocal()
    sent = 0
    try:
        users = (
            db.query(models.User)
            .filter(models.User.delegation_id.is_(None), models.User.etablissement_id.is_(None))
            .all()
        )
        for user in users:
            if not user.email:
                continue
            counts = user.pending_action_counts()
            if not counts:
                continue
            lines = [f"- {DIGEST_LABELS.get(key, key)} : {count}" for key, count in counts.items()]
            body = (
                f"Bonjour {user.full_name},\n\n"
                "Voici ce qui vous attend ce matin sur l'espace LECIM :\n\n"
                + "\n".join(lines)
                + "\n\nConnectez-vous à votre espace LECIM pour traiter ces éléments.\n\n"
                "LECIM — Ligue des Établissements Confessionnels et Madrassas de Côte d'Ivoire"
            )
            if send_email(user.email, "[LECIM] Récapitulatif du jour", body):
                sent += 1
        return sent
    finally:
        db.close()
