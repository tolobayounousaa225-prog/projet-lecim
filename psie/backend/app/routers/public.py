"""Vitrine publique : présentation, membres, actualités, demande d'adhésion, vérification."""


from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import adhesion, models, notifier, stats
from ..config import settings
from ..database import get_db
from ..deps import get_optional_user
from ..emailing import send_email
from ..rate_limit import rate_limiter
from ..web import clean, current_lang, parse_date, render

router = APIRouter()

submit_limit = rate_limiter("adhesion-submit", 5, 3600)
track_limit = rate_limiter("adhesion-track", 30, 600)


@router.get("/")
def home(request: Request, user: models.User | None = Depends(get_optional_user)):
    if settings.vitrine_url:  # la vitrine vit sur GitHub Pages : on y renvoie les visiteurs
        return RedirectResponse(settings.vitrine_url, status_code=302)
    return render(request, "home.html", user)


@router.get("/api/public/vitrine.json")
def vitrine_data(db: Session = Depends(get_db)):
    """Données publiques lues par le site vitrine : membres actifs et actualités publiées.
    Volontairement sobre : aucune coordonnée, aucun identifiant interne sensible."""
    members = [
        {"sigle": f.sigle, "nom": f.nom, "categorie": f.categorie}
        for f in db.query(models.Faitiere).order_by(models.Faitiere.categorie, models.Faitiere.sigle)
        if f.is_membre_actif or (f.categorie == "honneur" and f.statut == "actif")
    ]
    news = [
        {"id": n.id, "date": n.date_publication.isoformat(), "titre": {"fr": n.titre_fr, "ar": n.titre_ar},
         "contenu": {"fr": n.contenu_fr, "ar": n.contenu_ar}}
        for n in db.query(models.Actualite).filter_by(publie=True)
        .order_by(models.Actualite.date_publication.desc(), models.Actualite.id.desc()).limit(50)
    ]
    manuels = [
        {"titre": m.titre, "matiere": m.matiere, "niveau": m.niveau, "editeur": m.editeur,
         "date_homologation": m.date_homologation.isoformat() if m.date_homologation else None}
        for m in db.query(models.ManuelHomologue).filter_by(actif=True).order_by(models.ManuelHomologue.titre)
    ]
    return JSONResponse({"membres": members, "actualites": news, "manuels_homologues": manuels,
                         "statistiques": stats.public_summary(db)},
                        headers={"Cache-Control": "public, max-age=300"})


def _to_vitrine(page: str) -> RedirectResponse | None:
    """La vitrine est le seul site public : ses pages ne sont pas recopiées ici."""
    if settings.vitrine_url:
        return RedirectResponse(f"{settings.vitrine_url.rstrip('/')}/{page}", status_code=302)
    return None


@router.get("/apropos")
def about(request: Request, user: models.User | None = Depends(get_optional_user)):
    if (r := _to_vitrine("apropos.html")):
        return r
    return render(request, "apropos.html", user)


@router.get("/membres")
def public_members(request: Request, user: models.User | None = Depends(get_optional_user),
                   db: Session = Depends(get_db)):
    if (r := _to_vitrine("membres.html")):
        return r
    members = [f for f in db.query(models.Faitiere).order_by(models.Faitiere.categorie, models.Faitiere.sigle)
               if f.is_membre_actif or (f.categorie == "honneur" and f.statut == "actif")]
    return render(request, "membres_public.html", user, members=members)


@router.get("/statistiques-publiques")
def public_statistics(request: Request, user: models.User | None = Depends(get_optional_user),
                      db: Session = Depends(get_db)):
    if (r := _to_vitrine("statistiques.html")):
        return r
    return render(request, "statistiques_public.html", user, data=stats.public_summary(db), evolution=stats.evolution(db))


@router.get("/manuels-homologues")
def public_manuals(request: Request, user: models.User | None = Depends(get_optional_user),
                   db: Session = Depends(get_db)):
    if (r := _to_vitrine("manuels.html")):
        return r
    manuels = db.query(models.ManuelHomologue).filter_by(actif=True).order_by(models.ManuelHomologue.titre).all()
    return render(request, "manuels_public.html", user, manuels=manuels)


@router.get("/actualites")
def news_list(request: Request, user: models.User | None = Depends(get_optional_user),
              db: Session = Depends(get_db)):
    if (r := _to_vitrine("actualites.html")):
        return r
    items = (db.query(models.Actualite).filter_by(publie=True)
             .order_by(models.Actualite.date_publication.desc(), models.Actualite.id.desc()).all())
    return render(request, "actualites.html", user, items=items)


@router.get("/actualites/{item_id}")
def news_detail(item_id: int, request: Request, user: models.User | None = Depends(get_optional_user),
                db: Session = Depends(get_db)):
    if (r := _to_vitrine(f"actualite.html?id={int(item_id)}")):
        return r
    item = db.get(models.Actualite, item_id)
    if not item or not item.publie:
        raise HTTPException(status_code=404, detail="Actualité introuvable")
    return render(request, "actualite.html", user, item=item)


# ---------- Demande d'adhésion ----------

@router.get("/adhesion")
def join_form(request: Request, user: models.User | None = Depends(get_optional_user)):
    return render(request, "adhesion_form.html", user, values={})


@router.post("/adhesion", dependencies=[Depends(submit_limit)])
async def join_submit(
    request: Request,
    nom: str = Form(...), sigle: str = Form(...), representant_nom: str = Form(...),
    representant_fonction: str = Form(""), email: str = Form(...), telephone: str = Form(...),
    siege: str = Form(""), statut_juridique: str = Form(""), date_creation: str = Form(""),
    nb_structures: str = Form(""), message: str = Form(""),
    accepte_statuts: str = Form(""), accepte_cotisations: str = Form(""),
    website: str = Form(""),  # piège à robots : champ invisible que seuls les robots remplissent
    statuts_file: UploadFile | None = File(None), recepisse_file: UploadFile | None = File(None),
    user: models.User | None = Depends(get_optional_user), db: Session = Depends(get_db),
):
    if int(request.headers.get("content-length") or 0) > 35 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Envoi trop volumineux")
    if website.strip():
        # Robot : on répond comme si tout allait bien, sans rien enregistrer
        return render(request, "adhesion_confirm.html", user, code="ADH-XXXXXXXX")
    if nb_structures.strip() and not nb_structures.strip().isdigit():
        raise HTTPException(status_code=400, detail="Nombre de structures invalide")
    demande = adhesion.submit_demande(
        db, nom=nom, sigle=sigle, representant_nom=representant_nom, representant_fonction=representant_fonction,
        email=email, telephone=telephone, siege=siege, statut_juridique=statut_juridique,
        date_creation=parse_date(date_creation),
        nb_structures=int(nb_structures) if nb_structures.strip() else None, message=message,
        accepte_statuts=bool(accepte_statuts), accepte_cotisations=bool(accepte_cotisations),
    )
    uploads = {}
    for kind, up in (("statuts", statuts_file), ("recepisse", recepisse_file)):
        if up is not None and up.filename:
            uploads[kind] = (up.filename, await up.read())
    adhesion.attach_pieces(db, demande, uploads)
    notifier.notify_roles(db, {"den", "secretaire"}, f"Nouvelle demande d'adhésion : {demande.sigle}",
                          texte=f"{demande.nom} — code {demande.code}", lien=f"/adhesions/{demande.id}", kind="adhesion")
    db.commit()
    send_email(demande.email, f"PSIE — Demande d'adhésion {demande.code}",
               f"Votre demande d'adhésion a bien été reçue. Code de suivi : {demande.code}\n\n"
               f"تم استلام طلب انخراطكم. رمز المتابعة: {demande.code}\n")
    if settings.notify_email:
        send_email(settings.notify_email, f"PSIE — Nouvelle demande d'adhésion : {demande.sigle}",
                   f"{demande.nom} ({demande.sigle}) a déposé une demande ({demande.code}).")
    return render(request, "adhesion_confirm.html", user, code=demande.code)


@router.get("/adhesion/suivi")
def track_form(request: Request, user: models.User | None = Depends(get_optional_user)):
    return render(request, "adhesion_suivi.html", user, demande=None)


@router.post("/adhesion/suivi", dependencies=[Depends(track_limit)])
def track(request: Request, code: str = Form(...), user: models.User | None = Depends(get_optional_user),
          db: Session = Depends(get_db)):
    demande = db.query(models.DemandeAdhesion).filter_by(code=code.strip().upper()).first()
    # Réponse volontairement minimale : l'état seulement, jamais les données du dossier
    return render(request, "adhesion_suivi.html", user, demande=demande, searched=True,
                  status_code=200 if demande else 404)


@router.get("/verifier/adhesion/{token}")
def verify_certificate(token: str, request: Request, user: models.User | None = Depends(get_optional_user),
                       db: Session = Depends(get_db)):
    demande = db.query(models.DemandeAdhesion).filter_by(cert_token=token).first()
    if not demande or demande.etat != "acceptee" or not demande.faitiere:
        raise HTTPException(status_code=404, detail="Certificat non reconnu")
    return render(request, "verifier.html", user, kind="adhesion", faitiere=demande.faitiere, demande=demande)
