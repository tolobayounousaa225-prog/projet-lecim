from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import models, scheduler
from .config import settings
from .migrations import run_startup_migrations
from .database import SessionLocal
from .security import decode_access_token
from .deps import (
    DelegationNotAuthenticatedException,
    EtablissementNotAuthenticatedException,
    NotAuthenticatedException,
    NotAuthorizedException,
    WrongPortalException,
)
from .routers import (
    activities,
    actualite_share,
    adhesion,
    admin,
    admin_audit,
    admin_backups,
    admin_calendar,
    admin_calendrier_scolaire,
    admin_cartes,
    admin_cartes_scolaires,
    admin_changelog,
    admin_connexions,
    admin_conseil_administration,
    admin_courrier,
    admin_delegations,
    admin_diplomes,
    admin_dons,
    admin_effectifs,
    admin_enseignants,
    admin_etablissement_portail,
    admin_executif,
    admin_faq,
    admin_files,
    admin_finances,
    admin_flash_info,
    admin_fondateurs,
    admin_gouvernance,
    admin_historique,
    admin_historique_postes,
    admin_matrices_action,
    admin_messagerie,
    admin_messagerie_delegations,
    admin_newsletter,
    admin_objectifs_principes_moyens,
    admin_partenaires,
    admin_password_resets,
    admin_projets,
    admin_publications,
    admin_ressources,
    admin_ressources_membres,
    admin_ressources_officielles,
    admin_resultats_examens,
    admin_reunions,
    admin_search,
    admin_site_content,
    admin_social,
    admin_sondages,
    admin_sondages_express,
    admin_statistiques,
    admin_systeme,
    admin_taches,
    admin_temoignages,
    admin_users,
    admin_videos,
    admin_visio,
    admin_visites,
    assistant_public,
    auth,
    calendrier_scolaire_public,
    carte,
    checkin_public,
    conseil_administration,
    contact,
    delegation_portal,
    delegations_public,
    dons_public,
    espace_membre,
    etablissement_portal,
    etablissement_ressources,
    etablissements_public,
    faq_public,
    flash_info_public,
    fondateurs,
    gouvernance,
    historique,
    idees,
    matrice_action,
    membres_bureau_public,
    news,
    newsletter_public,
    objectifs_principes_moyens,
    partenaires_public,
    partenariat_requests,
    password_reset,
    pdf_signing_public,
    photos_public,
    presence_public,
    projets_public,
    publications,
    push_public,
    ressources_officielles,
    resultats_examens,
    rss,
    satisfaction_public,
    search_public,
    site_content,
    sondages_express,
    stats,
    temoignages,
    two_factor,
    verify,
    verify_attestations,
    verify_eleve,
    videos_public,
)

def _warn_if_weak_default_secrets() -> None:
    """Alerte bruyamment dans les logs si SECRET_KEY ou le mot de passe admin de
    bootstrap ont encore leur valeur par défaut (publiée en clair dans
    .env.example), sont vides, ou trop courts pour être une vraie clé —
    signe que les variables d'environnement n'ont pas été positionnées
    correctement sur ce déploiement, ce qui permettrait de forger un jeton
    d'authentification valide pour n'importe quel compte. Ne se limite pas
    à comparer à la seule valeur par défaut connue : une bibliothèque de
    signature JWT tierce (python-jose, CVE-2026-120459) accepte un secret
    HMAC vide sans le rejeter, donc une variable d'environnement positionnée
    par erreur à une chaîne vide doit être détectée ici, pas seulement
    l'oubli pur et simple de la définir."""
    import logging

    logger = logging.getLogger("lecim.security")
    weak = []
    if settings.secret_key == "changez-cette-cle-en-production" or len(settings.secret_key) < 32:
        weak.append("SECRET_KEY")
    if settings.admin_bootstrap_password == "change-moi-123" or not settings.admin_bootstrap_password:
        weak.append("ADMIN_BOOTSTRAP_PASSWORD")
    if not weak:
        return
    message = (
        "SECURITE : "
        + ", ".join(weak)
        + " a encore sa valeur par defaut. Definissez la/les variable(s) "
        "d'environnement correspondante(s) immediatement."
    )
    if settings.debug:
        logger.critical(message)
    else:
        # En production (settings.debug=False), une clé/mot de passe par défaut
        # permettrait de forger un jeton d'authentification valide pour
        # n'importe quel compte : on refuse de démarrer plutôt que de se
        # contenter d'un simple avertissement dans les logs.
        raise RuntimeError(message)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _warn_if_weak_default_secrets()
    run_startup_migrations()
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(
    title="LECIM API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PORTAL_PREFIXES = ("/admin", "/delegation", "/etablissement")
OBSERVER_EXEMPT_PATHS = {"/admin/login"}

# Routes sous /api protégées par cookie de session (via le repli de
# `get_current_user` sur le cookie en l'absence d'en-tête Authorization) —
# donc tout aussi exposées au CSRF que les portails /admin, /delegation et
# /etablissement, malgré leur préfixe /api.
CSRF_PROTECTED_API_PREFIXES = ("/api/news", "/api/activities")
CSRF_EXEMPT_PATHS = {"/admin/login"}


@app.middleware("http")
async def verify_origin_on_state_changing_requests(request: Request, call_next):
    """Défense CSRF : sur une requête qui modifie des données et authentifiée
    par cookie (SameSite=Lax protège déjà la plupart des cas, mais pas tous les
    navigateurs/configurations), vérifie que l'en-tête Origin — quand le
    navigateur en envoie un, ce qui est systématique pour un POST déclenché par
    un <form> — correspond bien à ce site. Un Origin absent n'est jamais bloqué
    ici : un vrai navigateur envoie toujours Origin sur un POST, donc son
    absence ne correspond pas au scénario d'attaque CSRF visé, et bloquer
    quand même casserait des clients non-navigateur légitimes (scripts d'admin)."""
    path = request.url.path
    is_protected_path = path.startswith(PORTAL_PREFIXES) or path.startswith(CSRF_PROTECTED_API_PREFIXES)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and is_protected_path and path not in CSRF_EXEMPT_PATHS:
        origin = request.headers.get("origin")
        if origin:
            allowed_host = urlsplit(settings.public_base_url).netloc
            if urlsplit(origin).netloc != allowed_host:
                return HTMLResponse(
                    "<h1>Requête refusée</h1><p>Origine de la requête non reconnue.</p>",
                    status_code=403,
                )
    return await call_next(request)


@app.middleware("http")
async def enforce_observer_read_only(request: Request, call_next):
    """Un compte "observateur" peut consulter les modules qui lui sont accordés
    mais ne peut déclencher aucune action qui modifie des données."""
    path = request.url.path
    if (
        request.method in ("POST", "PUT", "PATCH", "DELETE")
        and path.startswith(PORTAL_PREFIXES)
        and path not in OBSERVER_EXEMPT_PATHS
    ):
        token = request.cookies.get("access_token")
        if token:
            email = decode_access_token(token)
            if email:
                db = SessionLocal()
                try:
                    user = db.query(models.User).filter(models.User.email == email).first()
                finally:
                    db.close()
                if user and user.is_observer:
                    return HTMLResponse(
                        "<h1>Action non autorisée</h1>"
                        "<p>Votre compte est en mode observateur (lecture seule) — "
                        "aucune modification n'est autorisée.</p>"
                        "<p><a href=\"javascript:history.back()\">&larr; Retour</a></p>",
                        status_code=403,
                    )
    return await call_next(request)


ADMIN_SUCCESS_TOAST_EXCLUDED_PATHS = {"/admin/login", "/admin/logout"}


@app.middleware("http")
async def flag_admin_success_redirect(request: Request, call_next):
    """Ajoute un paramètre `_saved=1` à l'URL de redirection qui suit une action
    POST réussie dans l'espace admin, pour afficher une confirmation visuelle
    côté template (bandeau dans admin/base.html) sans devoir modifier chacune
    des ~50 routes de mutation une par une. Repose sur un pattern déjà constant
    dans tout ce routeur : une erreur de formulaire est toujours renvoyée en
    TemplateResponse (400), jamais via une redirection — donc toute
    redirection qui suit un POST sur /admin signale fiablement une réussite."""
    response = await call_next(request)
    path = request.url.path
    if (
        request.method == "POST"
        and path.startswith("/admin")
        and path not in ADMIN_SUCCESS_TOAST_EXCLUDED_PATHS
        and response.status_code in (301, 302, 303, 307, 308)
        and "location" in response.headers
    ):
        location = response.headers["location"]
        separator = "&" if "?" in location else "?"
        response.headers["location"] = f"{location}{separator}_saved=1"
    return response


@app.middleware("http")
async def revalidate_static_assets(request: Request, call_next):
    """Sans ceci, un navigateur garde en cache heuristique admin.css/script.js
    indéfiniment (StaticFiles ne pose pas de Cache-Control) — un déploiement
    qui modifie ces fichiers n'est alors visible qu'après un rechargement forcé
    (Ctrl+F5), ce qui a déjà produit des pages admin visuellement cassées
    (icônes énormes faute de règles CSS appliquées) pour des utilisateurs déjà
    connectés. `no-cache` force une revalidation (requête conditionnelle via
    ETag/Last-Modified, déjà fournis par StaticFiles) à chaque chargement,
    sans retélécharger le fichier s'il n'a pas changé."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

upload_dir = Path(__file__).resolve().parent.parent / settings.upload_dir
upload_dir.mkdir(parents=True, exist_ok=True)
(upload_dir / "documents").mkdir(exist_ok=True)
(upload_dir / "photos").mkdir(exist_ok=True)
(upload_dir / "justificatifs").mkdir(exist_ok=True)
(upload_dir / "cartes_photos").mkdir(exist_ok=True)
(upload_dir / "publications").mkdir(exist_ok=True)
(upload_dir / "historique").mkdir(exist_ok=True)
(upload_dir / "news").mkdir(exist_ok=True)
(upload_dir / "gouvernance").mkdir(exist_ok=True)
(upload_dir / "etablissements_logos").mkdir(exist_ok=True)
(upload_dir / "partenaires_logos").mkdir(exist_ok=True)
(upload_dir / "cartes_scolaires").mkdir(exist_ok=True)
(upload_dir / "ressources_pedagogiques").mkdir(exist_ok=True)
(upload_dir / "fondateurs").mkdir(exist_ok=True)
(upload_dir / "conseil_administration").mkdir(exist_ok=True)
(upload_dir / "ressources_officielles").mkdir(exist_ok=True)
(upload_dir / "site_content").mkdir(exist_ok=True)
(upload_dir / "temoignages").mkdir(exist_ok=True)


@app.exception_handler(NotAuthenticatedException)
def not_authenticated_handler(request: Request, exc: NotAuthenticatedException):
    return RedirectResponse(url="/admin/login")


@app.exception_handler(NotAuthorizedException)
def not_authorized_handler(request: Request, exc: NotAuthorizedException):
    return RedirectResponse(url="/admin")


@app.exception_handler(WrongPortalException)
def wrong_portal_handler(request: Request, exc: WrongPortalException):
    return RedirectResponse(url=exc.redirect_to)


@app.exception_handler(EtablissementNotAuthenticatedException)
def etablissement_not_authenticated_handler(request: Request, exc: EtablissementNotAuthenticatedException):
    return RedirectResponse(url="/etablissement/login")


@app.exception_handler(DelegationNotAuthenticatedException)
def delegation_not_authenticated_handler(request: Request, exc: DelegationNotAuthenticatedException):
    return RedirectResponse(url="/delegation/login")


app.include_router(auth.router)
app.include_router(assistant_public.router)
app.include_router(actualite_share.router)
app.include_router(password_reset.router)
app.include_router(carte.router)
app.include_router(checkin_public.router)
app.include_router(etablissements_public.router)
app.include_router(news.router)
app.include_router(activities.router)
app.include_router(contact.router)
app.include_router(adhesion.router)
app.include_router(partenaires_public.router)
app.include_router(partenariat_requests.router)
app.include_router(dons_public.router)
app.include_router(projets_public.router)
app.include_router(photos_public.router)
app.include_router(videos_public.router)
app.include_router(presence_public.router)
app.include_router(faq_public.router)
app.include_router(objectifs_principes_moyens.router)
app.include_router(rss.router)
app.include_router(satisfaction_public.router)
app.include_router(sondages_express.router)
app.include_router(temoignages.router)
app.include_router(stats.router)
app.include_router(newsletter_public.router)
app.include_router(search_public.router)
app.include_router(admin_search.router)
app.include_router(push_public.router)
app.include_router(publications.router)
app.include_router(ressources_officielles.router)
app.include_router(admin.router)
app.include_router(two_factor.router)
app.include_router(admin_audit.router)
app.include_router(admin_backups.router)
app.include_router(admin_users.router)
app.include_router(admin_reunions.router)
app.include_router(admin_files.router)
app.include_router(admin_finances.router)
app.include_router(admin_cartes.router)
app.include_router(admin_cartes_scolaires.router)
app.include_router(admin_partenaires.router)
app.include_router(admin_projets.router)
app.include_router(admin_faq.router)
app.include_router(admin_objectifs_principes_moyens.router)
app.include_router(admin_social.router)
app.include_router(admin_publications.router)
app.include_router(admin_ressources.router)
app.include_router(admin_ressources_officielles.router)
app.include_router(verify.router)
app.include_router(verify_eleve.router)
app.include_router(verify_attestations.router)
app.include_router(pdf_signing_public.router)
app.include_router(admin_calendar.router)
app.include_router(admin_delegations.router)
app.include_router(admin_diplomes.router)
app.include_router(admin_dons.router)
app.include_router(admin_executif.router)
app.include_router(admin_enseignants.router)
app.include_router(admin_effectifs.router)
app.include_router(admin_resultats_examens.router)
app.include_router(resultats_examens.router)
app.include_router(admin_historique.router)
app.include_router(historique.router)
app.include_router(admin_fondateurs.router)
app.include_router(fondateurs.router)
app.include_router(admin_conseil_administration.router)
app.include_router(conseil_administration.router)
app.include_router(admin_courrier.router)
app.include_router(admin_historique_postes.router)
app.include_router(admin_gouvernance.router)
app.include_router(gouvernance.router)
app.include_router(membres_bureau_public.router)
app.include_router(admin_site_content.router)
app.include_router(site_content.router)
app.include_router(admin_sondages.router)
app.include_router(admin_sondages_express.router)
app.include_router(admin_temoignages.router)
app.include_router(admin_ressources_membres.router)
app.include_router(espace_membre.router)
app.include_router(admin_taches.router)
app.include_router(matrice_action.router)
app.include_router(admin_matrices_action.router)
app.include_router(admin_videos.router)
app.include_router(admin_visio.router)
app.include_router(admin_visites.router)
app.include_router(admin_statistiques.router)
app.include_router(admin_systeme.router)
app.include_router(admin_newsletter.router)
app.include_router(delegation_portal.router)
app.include_router(delegations_public.router)
app.include_router(admin_etablissement_portail.router)
app.include_router(admin_messagerie.router)
app.include_router(admin_messagerie_delegations.router)
app.include_router(admin_connexions.router)
app.include_router(admin_password_resets.router)
app.include_router(etablissement_portal.router)
app.include_router(etablissement_ressources.router)
app.include_router(admin_calendrier_scolaire.router)
app.include_router(calendrier_scolaire_public.router)
app.include_router(idees.router)
app.include_router(admin_changelog.router)
app.include_router(admin_flash_info.router)
app.include_router(flash_info_public.router)


@app.get("/")
def root():
    payload = {"name": "LECIM API", "admin": "/admin"}
    if settings.debug:
        payload["docs"] = "/docs"
    return payload


@app.get("/api/health")
def health():
    return {"status": "ok"}
