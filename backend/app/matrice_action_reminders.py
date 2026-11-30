"""Suivi des matrices d'action du BEN : notifie et e-maile une fois le
propriétaire d'une ligne dès que son échéance est dépassée sans être marquée
réalisée — même principe que taches_reminders.py."""

import datetime

from . import models
from .database import SessionLocal
from .email_utils import send_email
from .notifications import notify


def check_overdue_matrice_actions() -> int:
    """Notifie une fois chaque ligne de matrice d'action en retard qui n'a pas
    encore été signalée. Retourne le nombre de lignes notifiées."""
    db = SessionLocal()
    total = 0
    try:
        today = datetime.date.today()
        lignes = (
            db.query(models.MatriceActionLigne)
            .filter(
                models.MatriceActionLigne.echeance < today,
                models.MatriceActionLigne.statut != "realise",
                models.MatriceActionLigne.retard_rappel_envoye.is_(False),
            )
            .all()
        )
        for ligne in lignes:
            user = db.get(models.User, ligne.user_id)
            if not user:
                continue
            message = (
                f"Action en retard dans votre matrice : « {ligne.action} » "
                f"(échéance dépassée le {ligne.echeance.strftime('%d/%m/%Y')})."
            )
            notify(db, user.id, message, link="/admin/matrice-action")
            if user.email:
                send_email(
                    user.email,
                    "[LECIM] Action en retard dans votre matrice d'action",
                    f"Bonjour {user.full_name},\n\n{message}\n\n"
                    "Connectez-vous à votre espace LECIM (rubrique « Ma matrice d'action ») "
                    "pour la mettre à jour.\n\n"
                    "LECIM — Ligue des Établissements Confessionnels et Madrassas de Côte d'Ivoire",
                )
            ligne.retard_rappel_envoye = True
            total += 1
        db.commit()
    finally:
        db.close()
    return total
