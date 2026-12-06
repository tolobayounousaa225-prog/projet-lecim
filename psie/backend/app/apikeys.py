"""Clés d'accès à l'API partenaires (`/api/v1/...`) : un jeton aléatoire à haute entropie, jamais
stocké en clair — seule son empreinte SHA-256 l'est, comme un mot de passe à usage unique qu'on ne
cherche jamais à retrouver. Un hachage lent (bcrypt) ne sert à rien ici : le jeton n'est pas deviné,
il est recherché tel quel à chaque appel, et doit donc rester rapide à vérifier."""

import datetime
import hashlib
import secrets

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from . import models
from .database import get_db

PREFIX = "psie_"


def generate() -> tuple[str, str, str]:
    """Retourne (clé en clair — à afficher une seule fois, préfixe affichable, empreinte à stocker)."""
    token = PREFIX + secrets.token_urlsafe(32)
    return token, token[:12], _hash(token)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify(db: Session, token: str) -> models.ApiKey | None:
    key = db.query(models.ApiKey).filter_by(key_hash=_hash(token)).first()
    return key if key and key.is_active else None


def require_api_key(x_api_key: str | None = Header(default=None), db: Session = Depends(get_db)) -> models.ApiKey:
    """Dépendance FastAPI : en-tête `X-API-Key` obligatoire, clé active. Met à jour `last_used_at`
    (sans committer : au routeur de le faire, pour rester dans la même transaction que sa requête)."""
    if not x_api_key:
        raise HTTPException(status_code=401, detail="En-tête X-API-Key manquant")
    key = verify(db, x_api_key)
    if not key:
        raise HTTPException(status_code=401, detail="Clé API invalide ou révoquée")
    key.last_used_at = datetime.datetime.utcnow()
    return key
