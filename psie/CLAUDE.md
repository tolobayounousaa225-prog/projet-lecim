# PSIE — notes pour Claude Code

Ce fichier résume le projet PSIE pour reprendre le travail sans tout ré-explorer. Il est mis à jour
après chaque étape importante (nouvelle fonctionnalité livrée, décision d'architecture, correctif
notable). Pour le détail fonctionnel complet, voir [`../PSIE_CAHIER_DES_CHARGES.md`](../PSIE_CAHIER_DES_CHARGES.md)
et [`README.md`](README.md) ; pour l'architecture technique, [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Le projet

PSIE = Plateforme des Structures Islamiques d'Éducation, organisation faîtière au-dessus de 6
faîtières fondatrices (OEECI, LECIM, IQRA, CHERIFLA, AL HIKMA, HINNEH). Démarré en 2026-11 sur le
modèle du code de la LECIM (même dépôt GitHub `projet-lecim`, dossier `psie/`), mais c'est un
**projet autonome** : sa propre base de données, sa propre configuration, destiné à être déplacé
dans son propre dépôt/déploiement plus tard. **Ne jamais mélanger avec le code LECIM racine**
(`backend/` à la racine du dépôt).

## Architecture

- **Backend** : FastAPI + SQLAlchemy 2 + Alembic (migrations versionnées, une par évolution de
  schéma). Pages rendues côté serveur en Jinja2 (pas de SPA/JS lourd). PostgreSQL en production,
  SQLite pour les tests.
- **Fichiers** : stockés en base (donc sauvegardés avec le reste), pas sur disque — voir `media.py`.
- **PDF** : fpdf2 + QR codes (reçus, attestations, certificats), bilingue FR/AR.
- **Planification** : APScheduler (relances, génération des échéances, rapports).
- **Portails** : admin/Bureau PSIE (DEN, secrétariats, CA, commissaires aux comptes) et portail
  faîtière (chaque faîtière gère sa fiche, ses délégués régionaux, ses écoles — cloisonnement strict
  par `faitiere_id`, jamais de fuite entre faîtières).
- **CI** : GitHub Actions (`.github/workflows/psie-tests.yml`, `psie-e2e.yml`) — tests sur SQLite et
  PostgreSQL, vérification des migrations, smoke-test Docker complet (build, santé, sauvegarde/
  restauration réelle), tests e2e Playwright.
- **Déploiement : EN LIGNE depuis le 2026-11-27** (information corrigée le 2026-12-06 : ce fichier
  disait encore « pas encore en ligne »). PSIE tourne en production sur son **propre VPS Contabo
  dédié**, IP `185.215.166.186` (hostname `vmi3788704`, Ubuntu 24.04), **distinct de celui de la
  LECIM** (`213.199.37.74` — ce n'est pas un serveur partagé). Accès SSH root direct (clé
  `lecim_contabo_recovery`). Pile Docker (projet compose `psie`, dossier `/root/psie-app/psie/deploy/`
  sur le serveur) : `psie-api-1` / `psie-db-1` / `psie-caddy-1` (profil `caddy` actif, HTTPS
  automatique Let's Encrypt). Domaine : toujours une adresse provisoire `185-215-166-186.sslip.io`
  (aucun vrai nom de domaine acheté/configuré). Vitrine publique = dépôt GitHub séparé
  `tolobayounousaa225-prog/PSIE` → GitHub Pages (`VITRINE_URL`), qui consomme
  `/api/public/vitrine.json` et `/api/public/site.json` de l'application.

## État d'avancement (au 2026-12-06)

Phases 1 à 4 et 6 du cahier des charges construites : annuaire des 6 faîtières, mandats, cotisations
annuelles et exceptionnelles (paiements échelonnés, reçus PDF numérotés, attestations, relances
auto), adhésion en ligne avec certificat QR, vitrine bilingue, finances complètes (dépenses à double
signature, dons, budget, états financiers), contenu du site piloté depuis l'admin, catalogue de
formations, supervision des comptes.

**Phase 5 (gouvernance : AG, résolutions, votes, sanctions, déclarations d'intérêts) a été
construite puis retirée le 27/11/2026** (commit `f6491a9`). Les tables SQLAlchemy correspondantes
(`Assemblee`, `Resolution`, `Vote`, `Sanction`, `DeclarationInteret`, `AnnexeAssemblee`,
`PresenceAG`) restent dans `models.py`, orphelines (aucune route ne les utilise), au cas où ce module
serait repris. `psie/README.md` et `PSIE_CAHIER_DES_CHARGES.md` ont été corrigés le 2026-12-05 pour
refléter ce retrait (ils le décrivaient encore comme livré).

**Phase 7 (commissions CNECI/CNVSP, 41 délégations régionales)** : construite le 2026-12-05 (voir
tableau des nouveautés ci-dessous).

**Tests** : suite de ~415 tests, 378 passent en local (SQLite, sans PostgreSQL — voir contrainte
machine ci-dessous). Les ~35 échecs observés localement sont tous des artefacts Windows (scripts
bash de déploiement, encodage `pdftotext`), pas des bugs applicatifs ; la CI GitHub (Linux) les
exécute réellement.

### Nouveautés en cours (demandées le 2026-12-05, toutes validées par l'utilisateur)
À mesure qu'une nouveauté est livrée, déplacer sa ligne dans « Fait » avec la date.

| Nouveauté | Statut |
|---|---|
| Mot de passe oublié en self-service par e-mail | **déjà construit** (vérifié 2026-12-05 : `app/password_reset.py` + `routers/reinitialisation.py`, testé dans `test_connexion_espaces.py`) — `psie/README.md` disait le contraire, corrigé |
| Tableau comparatif inter-faîtières pour le CA | **fait** (2026-12-05) : `/cotisations/comparatif`, `finance.comparatif_faitieres()`, testé |
| 41 délégations régionales (DRENA) : couverture par faîtière | **fait** (2026-12-05) : `/delegations-regionales` (rubrique « membres »), `stats.couverture_regionale()` (regroupement par DRENA, saisie libre, signale les doublons entre faîtières), testé |
| CNECI/CNVSP : calendrier des examens, liste des manuels homologués | **fait** (2026-12-05) : nouvelle rubrique « commissions » dans `acces.py`, routeur `routers/commissions.py`, page `/commissions` (CA, secrétariat, secrétariat Examens, secrétariat Formation en écriture ; administrateur et administrateur CA en lecture), modèles `ExamenCNECI`/`ManuelHomologue` (migration `0016`). La liste des manuels **actifs** est publique : `/manuels-homologues` et clé `manuels_homologues` de `/api/public/vitrine.json`. Testé dans `test_commissions_module.py` |
| Flux public de statistiques agrégées (recouvrement, écoles couvertes) | **fait** (2026-12-05) : `stats.public_summary()` (totaux seulement, jamais de chiffre par faîtière), `/statistiques-publiques` et clé `statistiques` de `/api/public/vitrine.json`. Testé dans `test_public_statistics.py` |
| Carte nationale de couverture scolaire (agrégat des écoles par faîtière) | **fait** (2026-12-05) : `stats.couverture_scolaire()` (écoles regroupées par DRENA, saisie libre — pas de coordonnées géographiques dans le schéma, donc un aperçu par DRENA plutôt qu'une carte au sens cartographique), page `/statistiques/couverture` (rubrique « écoles »), testé dans `test_ecoles_stats.py` |
| Outil de consultation légère entre faîtières (sondage simple, hors AG) | **fait** (2026-12-05) : modèles `Consultation`/`ReponseConsultation` (migration `0017`), routes dans `routers/relation.py` (`/consultations`), rubrique « membres ». Une réponse par faîtière (remplaçable tant qu'ouverte), options facultatives (sinon réponse libre) ; pas de quorum, pas de procès-verbal — volontairement hors du cadre de l'AG retirée. Testé dans `test_consultations.py` |
| Rappels par SMS | **bloqué : fournisseur SMS et compte/clé API à préciser avec l'utilisateur** |
| Relecture des traductions arabes | à faire (revue par Claude, validation finale par un locuteur natif requise) |

### Deuxième vague de nouveautés (demandée le 2026-12-06, 5 validées sur 10 proposées : « je valide 2 3 4 8 10 »)

| Nouveauté | Statut |
|---|---|
| Export Excel (.xlsx) en plus du CSV existant | **fait** (2026-12-06) : `app/exports.py` (`to_xlsx()`, openpyxl), routes `.xlsx` ajoutées en miroir de chaque export CSV existant (statistiques, écoles par faîtière, cotisations, état financier, audit). Chaque export factorise désormais ses lignes dans une fonction `_rows()`/`to_rows()` partagée entre le CSV et le XLSX. Testé dans `test_exports_xlsx.py` |
| API publique documentée + clés API révocables | **fait** (2026-12-06) : `app/apikeys.py` (jeton `psie_…`, empreinte SHA-256, jamais stocké en clair, montré une seule fois à la création), routeur `routers/api_partenaires.py` (`GET /api/v1/statistiques`, `/manuels-homologues`, `/faitieres`, limités en débit, mêmes données agrégées que `/api/public/vitrine.json` mais traçables/révocables), page d'administration `/api-keys` (rubrique admin uniquement, modèle `ApiKey`, migration `0018`). Testé dans `test_api_partenaires.py` |
| Statistiques pluriannuelles (comparaison dans le temps) | **fait** (2026-12-06) : `stats.evolution()` existait déjà pour les vues interne/faîtière ; ajout du graphique multi-années manquant sur `/statistiques-publiques` (`charts.line_multi`/`line_multi_from`, nouveau) et comparaison « faîtière vs moyenne nationale » sur la fiche d'une faîtière (`_stats_blocks.html`) |
| Tableau de bord par faîtière avec alertes | **fait** (2026-12-06) : tuile « consultations ouvertes » sur `/admin`, carte « Alertes » (échéances en retard, étapes du dossier à compléter, consultations en attente) en tête de `/faitieres/{id}`, ancrée vers les sections concernées (`#dues`, `#dossier`, `/consultations`). Testé dans `test_alerts_dashboard.py` |
| Graphiques interactifs (survol, légende cliquable) | **fait** (2026-12-06) : `<title>` natifs sur chaque barre/segment (infobulle au survol, zéro JS), légendes cliquables (`data-series`, classe `chart-hidden`) pour isoler une série, petit ajout vanilla-JS dans `psie.js` suivant son motif IIFE existant — l'invariant « aucun `<script>` dans les pages, un seul site-wide » reste respecté. Testé dans l'extension de `test_charts.py` |

## Contraintes de la machine locale

- `psycopg2-binary` (dans `requirements.txt`) est bloqué par Smart App Control sur cette machine :
  impossible d'installer PostgreSQL localement. Les tests utilisent SQLite, donc installer
  `requirements-dev.txt` **sans** `psycopg2-binary` (venv + `py -3`, pas `python`) suffit pour les
  lancer.
- Ne pas re-diagnostiquer les ~35 échecs de tests liés à Windows à chaque session (voir ci-dessus).
- Le `python.exe` d'un venv créé dans `%TEMP%` peut disparaître en cours de session (probablement
  Smart App Control, comme pour `psycopg2-binary`) alors que le reste du venv (`Lib/site-packages`)
  reste intact. Si `python.exe` manque : relancer l'interpréteur de base avec
  `PYTHONPATH=<venv>/Lib/site-packages` plutôt que de recréer tout le venv.

## Historique des étapes importantes
- **2026-12-05** : correction de `psie/README.md` et `PSIE_CAHIER_DES_CHARGES.md` (retrait de la vie
  statutaire non documenté) — commit `272acb2`, poussé sur `origin/main`.
- **2026-12-05** : création de ce fichier `CLAUDE.md` et validation par l'utilisateur de 9 nouvelles
  fonctionnalités à construire (liste ci-dessus).
- **2026-12-05** : délégations régionales (DRENA), commissions CNECI/CNVSP, statistiques publiques
  agrégées, carte de couverture scolaire nationale et consultations légères entre faîtières livrées
  (voir tableau ci-dessus). 7 des 9 nouveautés validées sont faites ; restent bloquées/en attente :
  les rappels SMS (fournisseur à préciser) et la relecture finale des traductions arabes par un
  locuteur natif. Aucune de ces nouveautés n'est encore commitée/poussée — tout reste dans l'arbre
  de travail.
- **2026-12-05** : correction d'une régression introduite par l'ajout de la rubrique « commissions » :
  `routers/admin.py` indexait `URL_OF[key]` pour chaque rubrique visible par l'utilisateur sans entrée
  pour « commissions », ce qui faisait échouer `/admin` (KeyError) pour tout compte y ayant accès.
  Détecté par la suite de tests, corrigé.
- **2026-12-06** : deuxième vague de nouveautés — export Excel, API publique à clés révocables,
  statistiques pluriannuelles, tableau de bord par faîtière avec alertes, graphiques interactifs
  (voir tableau ci-dessus). 5 des 10 propositions validées par l'utilisateur (« je valide 2 3 4 8
  10 »), toutes livrées et testées. À cette occasion, correction d'une régression introduite dans
  la même session : la regex `_ECOLES_PATH` d'`acces.py` ne reconnaissait pas les nouvelles routes
  `export-ecoles.xlsx`, ce qui les aurait fait contrôler par la rubrique « membres » au lieu de
  « écoles » dans `visibility_guard`. Commité et poussé sur `origin/main` (`9edaeee`), suite de
  tests complète vérifiée sans régression.
- **2026-12-06** : découverte que PSIE est en fait **déjà en ligne** depuis le 2026-11-27, sur son
  propre VPS Contabo dédié (voir la correction dans la section Architecture ci-dessus — ce fichier
  disait le contraire). Avec l'accord explicite de l'utilisateur donné directement dans la session
  de déploiement : sauvegarde, `git pull` et reconstruction du serveur jusqu'au commit `0270c1b`
  (rattrapant 13 commits de retard, dont le correctif de sécurité `166e8d2`) — **mais pas encore
  jusqu'à `9edaeee`** : les 5 nouveautés ci-dessus ne sont donc pas encore en ligne. Mise à jour en
  attente de confirmation. Le site vitrine GitHub Pages séparé (`tolobayounousaa225-prog/PSIE`) a
  aussi été reconstruit (nouvelles pages publiques) à la demande explicite de l'utilisateur, poussé
  en commit `3a40a3e` — succès du déploiement GitHub Pages à reconfirmer.
