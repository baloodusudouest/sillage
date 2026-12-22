"""Sillage : le chemin de vie d'une personne, lu dans Immich. Lecture seule.

0.31 : charte commune 0.17.0 (socle 0.17.2) : Journal commun (/api/journal…), /api/etat (dossier de données, lecture
seule), /api/changelog, À traiter lu par l'Anneau (/api/maison/a-traiter), contrôle de même origine sur toute écriture
sous /api/, aucun secret renvoyé. Une seule fiche « Chambre noire » dans Connexion (« Scans de Millésime » retirée).

Routes : /health (publique), /api/session, /api/connexion, /api/deconnexion, /api/personnes,
/api/chemin/{personne} (et /marque), /api/portrait/{personne},
/api/vignette/{photo}, /api/maison/services (contrat 3),
/api/reglages, /api/restaurer, /externe/sauvegarde (jeton commun), puis l'interface.
Invités : /api/invite/{jeton} (et /album/{photo}, /vignette/{photo}, /signalement/{photo}).
Millésime : /externe/signalements et /externe/signalements/traite (jeton commun).
Gazette : /externe/personnes/{immich_id}/etapes (jeton commun, 0.20).

0.17 : les invités signalent une date fausse (« Pas la bonne année ? ») ou datent une photo de « Aidez-moi à dater ».
Côté invité, une photo n'est jamais nommée par son identifiant Immich : identifiant opaque propre à Sillage
(HMAC court par invitation et photo). Millésime lit les avis en attente et les ferme ; Sillage n'écrit rien dans Immich.

0.16 : les réglages d'usage (mots des temps forts, dossiers muets, place des vignettes, tags de Millésime) se changent
dans l'écran Réglages, sans redémarrer ; leur ancienne variable n'est lue qu'au premier démarrage. L'Anneau collecte
les réglages chaque nuit (/externe/sauvegarde) ; « Restaurer les réglages » en relit une sauvegarde. Anciens noms
retirés : MAISON_PASSWORD seul, MAISON_JETON seul vers carnet, adresse d'Immich par l'annuaire seul (puis même hôte, port 2283).

0.14 : les scans datés par Millésime (tag « Date estimée/AAAA ±N ») entrent dans le chemin, dits « vers 1975 » ;
ceux qui attendent une date (tag des non datées) restent à part, comptés. La date de décès d'une personne
vient de carnet seulement (qui la tient de Treemich, d'iCloud ou de sa fiche) : Sillage ne la saisit pas (0.14.1).

0.15 : variables communes de la maison (app/maison.py, copie du socle) : MAISON_PASSWORD, jeton commun envoyé à carnet,
adresse d'Immich pour le navigateur lue dans l'annuaire de l'Anneau (tuile « Immich »).

0.13 : la frise d'une invitation est préparée dès que Home Assistant la pose, gardée dans la base, et refaite
chaque nuit (SILLAGE_HEURE_FRISES, 2 h par défaut) avec les photos ajoutées : l'invité ne fait jamais attendre Immich.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import hashlib
import hmac
import secrets
import unicodedata
import logging
import re
import sqlite3
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from . import __version__, arbre as A, chemin as calcul, journal as historique, maison
from .base import ISSUES, SORTES, Base, quand_tz
from .cache import Cache
from .auth import COMMUN, DUREE, Sessions, en_https
from .config import APPLI, IMMICH_PORT, REGLAGES, REGLAGES_SECRETS, VARIABLES, Config, charger
from .immich import ErreurImmich, Immich

ETAT: dict = {}
PUBLIQUES = ("/api/connexion", "/api/session")
IMAGES = ("/api/portrait/", "/api/vignette/")
MEMOIRE = 600            # secondes pendant lesquelles un chemin ou la liste des personnes est gardé
LUES_MAX = 50            # M26 : personnes dont les photos restent en mémoire (les plus anciennes partent)
UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
VERROU = threading.Lock()
log = logging.getLogger("sillage")
ANNUAIRE = maison.Annuaire()      # 0.15 : adresses des services lues dans l'Anneau (jeton commun), gardées dix minutes
# 0.16 : réglages qui ne sortent jamais par /externe/sauvegarde (aucun aujourd'hui : rien de secret dans ceux de Sillage ;
# maison.est_secret écarte de toute façon un nom qui ressemble à un secret)
EXCLUS: tuple[str, ...] = ()
JOUR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 0.17 : dates signalées par les invités
OPAQUE = re.compile(r"^[0-9a-f]{24}$")    # identifiant d'une photo côté invité (jamais l'identifiant Immich)
LIMITE_AVIS = 100                         # avis en attente par invitation au-delà desquels Sillage refuse (429)
AIDEZ_MAX = 12                            # photos de « Aidez-moi à dater »
MOT_MAX = 120                             # longueur du mot libre d'un avis
GARDE_TRAITES = 90                        # jours pendant lesquels un avis traité reste avant d'être effacé
REGARDEE_JOURS = 30                       # jours pendant lesquels l'invité lit « Votre hôte a regardé, la date reste. »
ETAPES_MAX = 60                           # 0.20 : étapes rendues à la Gazette par /externe/personnes/…/etapes
MERCI = "Merci, c'est transmis."
PROPOSITIONS_MAX = 20                     # 0.22 : propositions sur l'arbre par invitation (au-delà : 429)
ARBRE_MOT_MAX = 300                       # 0.22 : longueur du mot d'une proposition sur l'arbre
TROP = "Il y a déjà beaucoup de photos à regarder : revenez un peu plus tard."


def adresse_immich(hote: str = "") -> str:
    """Adresse d'Immich pour le navigateur (lien « Ouvrir dans Immich ») : l'annuaire de l'Anneau (tuile « Immich »,
    adresse privée si la page vient de Tailscale). 0.16 : plus de variable de repli ; vide, l'interface vise le même
    hôte que Sillage sur le port d'Immich (`immich_port`, 2283)."""
    return ANNUAIRE.adresse("Immich", prive=maison.est_prive(hote))


def _reglage(cle: str):
    """0.16 : la valeur actuelle d'un réglage d'usage (écran Réglages)."""
    return ETAT["reglages"].get(cle)


def _fichier_generation(cfg: Config) -> Path:
    return cfg.data / "session_generation"


def _lire_generation(cfg: Config) -> int:
    try:
        return int(_fichier_generation(cfg).read_text().strip())
    except (OSError, ValueError):
        return 0


@asynccontextmanager
async def cycle(app: FastAPI):
    cfg = ETAT.get("cfg") or charger()
    cfg.data.mkdir(parents=True, exist_ok=True)
    ETAT.setdefault("immich", Immich(cfg.immich_url, cfg.immich_cle))
    # 0.16 : réglages d'usage ; au premier démarrage, chaque ancienne variable posée est reprise une fois
    reglages_ = maison.Reglages(cfg.data / "reglages.json", REGLAGES, VARIABLES, secrets=REGLAGES_SECRETS)
    for k in reglages_.repris:
        log.warning("Réglage « %s » repris de %s (première fois) ; il se change désormais dans Réglages.", k, VARIABLES[k])
    ETAT.update(cfg=cfg, sessions=Sessions(APPLI, cfg.password, _lire_generation(cfg)),
                personnes=None, lues={}, albums={}, connues={}, derniere_lecture=None, toutes=None, invites={}, reperes=None,
                reglages=reglages_, base=Base(cfg.data / "sillage.db"), a_traiter=A_TRAITER,
                cache=Cache(cfg.data / "vignettes", reglages_.get("cache_mo")),
                fond=[], verrous={}, nuit=None, arbre=None, visages_arbre=set(), arbres_invites={},
                verrous_sillages={}, file_sillages=deque(), prep=_prep_vide())
    # 0.17 : clé des identifiants de photos montrés aux invités, tirée une fois et gardée dans la base
    if not ETAT["base"].reglage("cle_photos"):
        ETAT["base"].poser_reglage("cle_photos", secrets.token_hex(32))
    ETAT["cle_photos"] = bytes.fromhex(ETAT["base"].reglage("cle_photos"))
    # 0.31 : le Journal commun (journal.db) s'ouvre AVANT tout ce qui y écrit. Base illisible : l'appli démarre quand même
    # (journal absent, routes en 503, aucun geste refusé).
    ETAT["journal"] = app.state.journal = None
    try:
        j = historique.Journal(cfg.data / "journal.db")
        j.annuleur("reglage", _defaire_reglage)
        j.annuleur("restauration", _defaire_reglage)
        j.annuleur("correction", _defaire_correction)
        j.annuleur("vu", _defaire_vu)
        ETAT["journal"] = app.state.journal = j
    except (OSError, sqlite3.Error) as exc:
        log.warning("journal indisponible (%s)", maison.message_erreur(exc))
    # Limite de la reprise, posée une seule fois au premier démarrage 0.31 : seules les marques d'AVANT sont reprises ; ce qui est
    # corrigé ensuite est déjà écrit au Journal par le geste lui-même (sans cela, retirer puis annuler le doublerait).
    if ETAT["base"].reglage("journal_reprise_avant") is None:
        ETAT["base"].poser_reglage("journal_reprise_avant", datetime.now().isoformat(timespec="seconds"))
    reprise = None
    if ETAT["journal"] is not None:
        if cfg.synchrone:
            _reprendre_ancien_historique(ETAT["base"], ETAT["journal"])      # tests : tout est repris avant la première requête
        else:
            reprise = asyncio.create_task(_reprendre_en_fond(ETAT["base"], ETAT["journal"]))     # le démarrage n'attend pas
    for k in reglages_.repris:
        _noter("reglage-repris", f"Réglage « {REGLAGES_LIBELLES.get(k, 'Un réglage')} » repris de l'ancienne variable de la stack (premier démarrage).",
               "automatique")
    _effacer_avis_traites()
    # Les invitations posées sans frise (base d'avant la 0.13, arrêt pendant une préparation) sont préparées au démarrage ;
    # 0.17 : celles d'avant la 0.17 aussi (sans dates des photos ni « Aidez-moi à dater »)
    manquantes = [i["jeton"] for i in ETAT["base"].invitations()
                  if i["jeton"] not in ETAT["base"].preparees() or "_dates" not in (ETAT["base"].frise(i["jeton"]) or ({},))[0]]
    if manquantes:
        _en_fond(_preparer, manquantes)
    # 0.18 : santé des tâches de fond (socle 0.9.0) — chaque boucle se déclare, chaque tour est suivi dans /health
    maison.TACHES.declarer(TACHE_NUIT, periode_s=86400, type="reguliere")
    maison.TACHES.declarer(TACHE_PREPARATION, type="demande")
    maison.TACHES.declarer(TACHE_SILLAGES, type="demande")
    if cfg.preparer_au_demarrage:                 # 0.25 : les sillages pas encore préparés, tout de suite, en fond
        _en_fond(_tout_preparer, False, True, "demarrage")
    nuit = asyncio.create_task(_chaque_nuit())
    # 0.18 : copie cohérente de la base chaque nuit (heure de Paris), dans <données>/copies
    copie = asyncio.create_task(maison.planifier_copie(APPLI, [cfg.data / "sillage.db"], cfg.data / "copies",
                                                       maison.HEURES_COPIE[APPLI]))
    # 0.31 : le dossier de données s'essaie d'abord (au démarrage puis toutes les heures) ; un refus fait échouer le tour
    # de la tâche, jamais le démarrage
    maison.TACHES.declarer(TACHE_DONNEES, PERIODE_DONNEES_S)
    try:
        with maison.TACHES.tour(TACHE_DONNEES):
            verifier_donnees()
    except OSError:
        pass                              # déjà dit : ETAT["donnees_ecriture"] vaut False, la tâche est en erreur
    fonds = [asyncio.create_task(surveiller_donnees())]
    if reprise:
        fonds.append(reprise)
    if ETAT["journal"] is not None:
        fonds.append(asyncio.create_task(ETAT["journal"].planifier_purge()))
    yield
    nuit.cancel()
    copie.cancel()
    for f in fonds:
        f.cancel()
    await asyncio.gather(*fonds, return_exceptions=True)
    for fil in ETAT["fond"]:
        fil.join(timeout=10)
    ETAT["base"].fermer()


app = FastAPI(title=APPLI, version=__version__, lifespan=cycle, docs_url=None, redoc_url=None)


@app.middleware("http")
async def garde(request: Request, appel):
    chemin = request.url.path
    if chemin.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS") and chemin != "/api/connexion":
        # 0.31 : toute écriture venue d'un autre site est refusée, quelle que soit la route (session par cookie ; les
        # gestes des invités sur leur page à jeton sont de même origine eux aussi)
        try:
            _origine_permise(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    if chemin.startswith("/ha/"):
        # 0.5 : Home Assistant prépare les invitations des chambres, avec son propre jeton
        jeton = ETAT["cfg"].jeton_ha
        if not jeton or not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {jeton}".encode()):
            return JSONResponse({"detail": "Jeton manquant ou invalide."}, status_code=401)
    elif chemin.startswith("/api/") and chemin not in PUBLIQUES and not chemin.startswith("/api/invite/") \
            and not ETAT["sessions"].connecte(request.cookies):
        return JSONResponse({"detail": "Connexion nécessaire."}, status_code=401)
    # 0.31 : d'où vient le geste, pour le Journal : l'écran (/api/…), ou quelqu'un d'autre (un invité sur sa page, Registre,
    # Home Assistant, l'Anneau, Chambre noire : /api/invite, /ha, /registre, /externe)
    externe = chemin.startswith(("/ha/", "/registre/", "/externe/", "/api/invite/"))
    jeton_origine = _ORIGINE.set("externe" if externe else "ecran")
    try:
        reponse = await appel(request)
    finally:
        _ORIGINE.reset(jeton_origine)
    if chemin.startswith(("/api/", "/ha/")) and not chemin.startswith(IMAGES) and "/vignette/" not in chemin:
        reponse.headers["Cache-Control"] = "no-store"
    return reponse


def _origine_permise(request: Request) -> None:
    """Origin / Sec-Fetch-Site ne doivent pas montrer un autre site (appliqué par la garde à toute écriture sous /api/,
    sauf /api/connexion). Sec-Fetch-Site est posé par le navigateur lui-même : fiable même derrière Tailscale Serve ou un
    relais qui réécrit Host. Sans lui (vieux navigateur, programme), on compare Origin et Host."""
    site = request.headers.get("sec-fetch-site")
    if site:
        if site not in ("same-origin", "none"):
            raise HTTPException(403, "Demande venue d'un autre site : refusée.")
        return
    origine = request.headers.get("origin")
    if origine:
        hote = origine.split("://", 1)[-1].split("/", 1)[0]
        if hote != request.headers.get("host"):
            raise HTTPException(403, "Demande venue d'un autre site : refusée.")


class LectureSeule(Exception):
    """Écriture refusée : l'appli tourne en lecture seule (MAISON_LECTURE_SEULE)."""


def exiger_ecriture(quoi: str = "") -> None:
    """À appeler en tête de toute route, et de toute fonction, qui écrit chez un service extérieur (ici : carnet, pour les
    propositions des invités). Le refus arrive avant toute trace dans le Journal."""
    if ETAT["cfg"].lecture_seule:
        raise LectureSeule(f"Mode lecture seule : rien n'est envoyé{' à ' + quoi if quoi else ''}.")


@app.exception_handler(LectureSeule)
async def _lecture_seule(_: Request, exc: LectureSeule):
    return JSONResponse({"detail": str(exc)}, status_code=409)


# ================================================================ dossier de données, état, changelog (0.31)

TACHE_DONNEES = "ecriture-du-dossier"
PERIODE_DONNEES_S = 3600
ID_TUILE_DONNEES = "donnees"


def _essai_ecriture(dossier: Path) -> str:
    """Écrit un fichier d'essai puis l'efface. « ok » ; « ecriture » : l'écriture est refusée (volume plein, en lecture
    seule, parti) ; « effacement » : l'écriture passe mais le fichier d'essai ne s'efface pas (le dossier reste utilisable)."""
    essai = dossier / ".essai-ecriture"
    try:
        essai.write_text("ok")
    except OSError:
        return "ecriture"
    try:
        essai.unlink()
    except OSError:
        return "effacement"
    return "ok"


def _inscriptible(dossier: Path) -> bool:
    resultat = _essai_ecriture(dossier)
    if resultat == "effacement":
        log.warning("le dossier de données accepte l'écriture mais pas l'effacement du fichier d'essai")
    return resultat != "ecriture"


def verifier_donnees() -> bool:
    """Essaie d'écrire dans le dossier de données et garde le résultat dans ETAT. Au démarrage, puis toutes les heures
    (tâche « ecriture-du-dossier »). Un refus devient une tuile « À traiter » (jamais acceptable), ET le tour échoue
    (OSError) : la tâche passe en erreur dans /health."""
    cfg = ETAT.get("cfg")
    if cfg is None:
        return False
    avant = ETAT.get("donnees_ecriture")
    ok = _inscriptible(cfg.data)
    ETAT["donnees_ecriture"] = ok
    if avant is not ok and "a_traiter" in ETAT:
        ETAT["a_traiter"].oublier()          # l'« À traiter » se recalcule à la prochaine lecture
    if not ok:
        log.warning("le dossier de données refuse l'écriture")
        raise OSError("le dossier de données refuse l'écriture")
    return ok


async def surveiller_donnees(dormir=asyncio.sleep, tours: int | None = None) -> None:
    """Boucle d'une heure (tâche régulière du registre TACHES) ; `dormir` et `tours` servent aux tests."""
    fait = 0
    while tours is None or fait < tours:
        await dormir(PERIODE_DONNEES_S)
        try:
            async with maison.TACHES.tour_async(TACHE_DONNEES):
                await asyncio.to_thread(verifier_donnees)
        except Exception as exc:                                  # noqa: BLE001 — la boucle ne meurt pas
            log.warning("essai d'écriture du dossier de données raté (%s)", maison.message_erreur(exc))
        fait += 1


@app.get("/api/etat")
def etat_donnees():
    """0.31 : {donnees_ecriture, lecture_seule, origine_lecture_seule}. `donnees_ecriture` faux : le dossier de données
    refuse l'écriture (tuile « À traiter » `donnees`)."""
    cfg: Config = ETAT["cfg"]
    return {"donnees_ecriture": bool(ETAT.get("donnees_ecriture")), "lecture_seule": cfg.lecture_seule,
            "origine_lecture_seule": cfg.origine_lecture_seule}


CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"    # dans l'image : /app/CHANGELOG.md (Dockerfile)


@app.get("/api/changelog")
def changelog():
    """Les 10 dernières versions (Markdown brut, jamais d'HTML) : {"version", "versions": [{version, date, titre, texte}]}."""
    cfg: Config = ETAT["cfg"]
    return {"version": __version__, "versions": maison.lire_changelog(cfg.changelog or CHANGELOG, 10)}


# ================================================================ Journal commun (0.31, charte § 11)
# Un seul historique, `journal.db`, routes du socle (GET /api/journal, POST /api/journal/{id}/annuler…). Une ligne par chose
# faite, en phrase française complète, jamais un nom technique ni un secret. Origine : « ecran » (un geste du propriétaire),
# « automatique » (la nuit, la préparation des sillages, les essais horaires), « externe » (un invité sur sa page, Registre,
# Home Assistant, Chambre noire : /api/invite, /registre, /ha, /externe). Annulables, « seulement si inchangé » : les
# réglages (hôtes compris), leur restauration, les corrections d'un chemin et « J'ai vu ». L'ancien registre des corrections
# (table `marques`) est repris sans perte, ligne par ligne.

_ORIGINE: contextvars.ContextVar[str] = contextvars.ContextVar("sillage_origine", default="automatique")
_VERROU_REGLAGES = threading.RLock()
REGLAGES_LIBELLES = {"mots": "Mots des temps forts", "dossiers_muets": "Dossiers muets", "cache_mo": "Place des vignettes",
                     "tag_estimee": "Début des tags de dates estimées", "tag_non_datee": "Tag des scans non datés",
                     "hotes": "Hôtes de la maison"}
# Réglages qui concernent le lien avec un autre service : ils s'affichent sur sa fiche de Connexion (charte § 9), jamais
# dans Réglages. Les clés ne changent pas (format.md § 8) : seul l'endroit où on les saisit.
REGLAGES_LIEN = {"chambre-noire": [("tag_estimee", REGLAGES_LIBELLES["tag_estimee"]), ("tag_non_datee", REGLAGES_LIBELLES["tag_non_datee"])]}
# Aides affichées sous un champ (les phrases d'ici sont les seules : l'écran ne les redit pas)
REGLAGES_CHAMPS = {
    "tag_estimee": {"aide": "Début des tags que Chambre noire pose sur un scan daté par estimation (« Date estimée/1975 ±3 »). Vide : ils ne sont pas lus.", "maxi": 200},
    "tag_non_datee": {"aide": "Tag complet des scans qui attendent une date. Vide : celui que règle Chambre noire, sinon il n'est pas lu.", "maxi": 200},
}


def _noter(quoi: str, phrase: str, origine: str | None = None, service: str | None = None, avant: dict | None = None,
           apres: dict | None = None, annulable: bool = False, detail: str | None = None):
    """Écrit au Journal commun ; rend le numéro de la ligne (None si le journal est absent ou en panne : une panne du
    journal n'empêche jamais le geste, il est déjà fait)."""
    j = ETAT.get("journal")
    if j is None:
        return None
    try:
        return j.ecrire(quoi, phrase, origine or _ORIGINE.get(), service, avant=avant, apres=apres, annulable=annulable,
                        detail=detail)
    except Exception as exc:                                       # noqa: BLE001
        log.warning("geste fait, mais non noté au journal (%s)", maison.message_erreur(exc))
        return None


def _nom_chambre(chambre: str) -> str:
    """La chambre telle que Registre et Home Assistant la nomment : « chambre « ami » » (le vrai identifiant, entre guillemets
    français : jamais un nom de variable ou d'entité reformulé, jamais deviné)."""
    return f"chambre « {' '.join(str(chambre).split()) or '?'} »"


def _libelle_reglage(cle: str) -> str:
    return REGLAGES_LIBELLES.get(cle, "Un réglage")


def _pour_journal(reglages: dict) -> dict:
    """Les réglages tels qu'ils entrent dans une ligne annulable : les hôtes par leurs identifiants seulement (jamais un
    nom de personne dans `avant`/`apres`) ; le reste tel quel (aucun réglage de Sillage n'est secret)."""
    sortie = dict(reglages)
    if "hotes" in sortie:
        sortie["hotes"] = [h["id"] for h in sortie["hotes"] or []]
    return sortie


def _noter_reglages(avant: dict, apres: dict, debut: str = "Réglage modifié", quoi: str = "reglage") -> None:
    """Écrit au Journal ce qui a changé, en une ligne annulable. Une panne du journal n'empêche jamais le réglage."""
    a, b = _pour_journal(avant), _pour_journal(apres)
    changes = [k for k in b if b[k] != a.get(k)]
    if not changes:
        return
    noms = ", ".join(_libelle_reglage(k) for k in changes)
    _noter(quoi, f"{debut} : {noms}", "ecran" if _ORIGINE.get() == "ecran" else None, None,
           avant={k: a.get(k) for k in changes}, apres={k: b[k] for k in changes}, annulable=True)


def _defaire_reglage(avant, apres) -> None:
    """Annuleur du Journal : remet l'ancienne valeur seulement si la valeur actuelle est encore celle d'après (la
    vérification et l'écriture sous le même verrou). Permis en lecture seule : les réglages sont à l'appli (charte § 8)."""
    with _VERROU_REGLAGES:
        actuel = _pour_journal(_tous_reglages())
        if not apres or any(actuel.get(k) != v for k, v in apres.items()):
            raise historique.PlusAnnulable("Ce réglage a changé depuis : rien n'a été remis.")
        try:
            _changer(dict(avant or {}))
        except HTTPException as exc:
            raise historique.PlusAnnulable("Une personne de ces hôtes n'est plus dans Immich : rien n'a été remis.") from exc
        except maison.ValeurRefusee as exc:
            raise historique.PlusAnnulable("L'ancienne valeur n'est plus acceptée : rien n'a été remis.") from exc


def _marques_de(personne: str, sorte: str, empreintes) -> dict:
    """{empreinte: valeur ou None} : l'état actuel de ces marques d'une sorte, pour une ligne annulable."""
    voulues = set(empreintes)
    actuelles = ETAT["base"].marques(personne)
    return {e: (actuelles.get(e) or {}).get(sorte) for e in sorted(voulues)}


def _phrase_correction(sorte: str, avant: dict, apres: dict, valeur: str, nom: str) -> str:
    pour = f" dans le sillage de {nom}" if nom else ""
    pose = any(v is not None for v in apres.values())
    if sorte == "titre":
        return f"Étape nommée « {valeur} »{pour}." if pose else f"Nom d'étape rendu à l'origine{pour}."
    textes = {"pas_elle": ("Photo écartée : ce n'est pas la bonne personne", "Photo remise dans le sillage"),
              "retiree": ("Photo retirée du chemin", "Photo remise dans le chemin"),
              "phare": ("Photo phare choisie pour une étape", "Photo phare d'une étape rendue à l'origine"),
              "masquee": ("Étape masquée", "Étape remise dans le chemin"),
              "hors_temps_forts": ("Séjour retiré des temps forts", "Séjour remis dans les temps forts")}
    fait, defait = textes[sorte]
    return (fait if pose else defait) + pour + "."


def _noter_correction(personne: str, sorte: str, avant: dict, apres: dict, valeur: str) -> None:
    try:
        nom = (_personnes().get(personne) or {}).get("name", "").strip()
    except Exception:                                              # noqa: BLE001 — Immich muet : le nom manque, rien d'autre
        nom = ""
    _noter("correction", _phrase_correction(sorte, avant, apres, valeur, nom), None, None,
           avant={"personne": personne, "sorte": sorte, "marques": avant},
           apres={"personne": personne, "sorte": sorte, "marques": apres}, annulable=True)


def _defaire_correction(avant, apres) -> None:
    """Annuleur d'une correction : remet les marques d'avant seulement si elles sont encore celles d'après (sous le verrou
    de la base). Rien n'est écrit dans Immich : une correction n'est qu'une marque de Sillage."""
    try:
        personne, sorte = apres["personne"], apres["sorte"]
        attendu, nouveau = apres["marques"], avant["marques"]
    except (KeyError, TypeError) as exc:
        raise historique.PlusAnnulable("Cette ligne ne dit pas ce qu'il faudrait remettre.") from exc
    if not ETAT["base"].changer_marques_si(personne, sorte, attendu, nouveau):
        raise historique.PlusAnnulable("Cette correction a changé depuis : rien n'a été remis.")
    try:
        _apres_correction(personne)
    except Exception as exc:                                       # noqa: BLE001 — la marque est remise : un Immich muet n'y change rien
        log.warning("après l'annulation d'une correction, le chemin n'a pas été relu (%s)", maison.message_erreur(exc))


def _defaire_vu(avant, apres) -> None:
    """Annuleur de « J'ai vu » : remet l'ancienne date seulement si la date actuelle est encore celle d'après."""
    base = ETAT["base"]
    if (base.reglage("nouveautes_vues_le", "") or "") != ((apres or {}).get("vu_le") or ""):
        raise historique.PlusAnnulable("« Quoi de neuf » a été relu depuis : rien n'a été remis.")
    base.poser_reglage("nouveautes_vues_le", (avant or {}).get("vu_le") or "")


# --- reprise de l'ancien registre des corrections (table `marques`) dans le Journal, sans perte -------------------------
TAILLE_LOT_REPRISE = 200
_PHRASES_ANCIENNES = {"pas_elle": "Photo écartée d'un sillage : ce n'était pas la bonne personne",
                      "retiree": "Photo retirée d'un chemin", "phare": "Photo phare choisie pour une étape",
                      "titre": "Étape nommée", "masquee": "Étape masquée"}


def _ligne_ancienne(r: dict) -> dict:
    """Une ancienne correction {personne, empreinte, sorte, valeur, le} → une ligne du Journal commun. Jamais la valeur
    d'un secret (il n'y en a pas ici) ; le détail technique (numéro de la personne, empreinte) reste dans le « Détail »."""
    phrase = _PHRASES_ANCIENNES.get(r["sorte"], "Correction d'un sillage")
    if r["sorte"] == "titre" and r.get("valeur"):
        phrase += f" « {str(r['valeur'])[:80]} »"
    return {"phrase": phrase + " (reprise de l'ancien registre des corrections).", "le": r["le"] or None, "origine": "ecran",
            "service": None, "detail": f"Ancienne correction « {r['sorte']} » ; personne {r['personne']} ; photo {r['empreinte']}"}


def _cle_reprise(r: dict) -> str:
    """Clé stable d'une ancienne correction : la correction elle-même (personne, photo, sorte), sa date et son texte
    (empreinte). Une base restaurée en arrière ou une correction refaite plus tard ne prend pas une ligne pour une autre."""
    graine = "\x1f".join(str(r.get(k) or "") for k in ("personne", "empreinte", "sorte", "valeur", "le"))
    return f"sillage-marque-{hashlib.sha1(graine.encode()).hexdigest()[:24]}"


def _cles_migrees(j) -> set[str]:
    """Les clés de reprise déjà posées dans journal.db (table `migrations` du module commun)."""
    try:
        c = sqlite3.connect(f"file:{j.chemin}?mode=ro", uri=True, timeout=5)
        try:
            return {r[0] for r in c.execute("SELECT cle FROM migrations")}
        finally:
            c.close()
    except sqlite3.Error:
        return set()


def _lignes_a_reprendre(base: Base, j) -> list[dict]:
    deja = _cles_migrees(j)
    limite = base.reglage("journal_reprise_avant") or ""
    return [r for r in base.anciennes_corrections() if (r.get("le") or "") < limite and _cle_reprise(r) not in deja]


def _reprendre_lot(j, lot: list[dict]) -> int:
    return sum(j.migrer([_ligne_ancienne(r)], _cle_reprise(r)) for r in lot)


def _reprendre_ancien_historique(base: Base, j) -> int:
    """Reprise sans perte de l'ancien registre des corrections, d'un seul tenant (tests, petites bases) : chaque ligne entre
    au Journal commun, NON annulable (la correction vit encore dans le chemin : « Remettre » s'y fait) et jamais purgée. Une
    clé PAR LIGNE (`_cle_reprise`, table `migrations`), pas de marque globale : un journal refait se rattrape au démarrage
    suivant, sans doublon. Toute erreur est notée, jamais bloquante. Rend le nombre de lignes reprises."""
    try:
        return _reprendre_lot(j, _lignes_a_reprendre(base, j))
    except Exception as exc:                                       # noqa: BLE001
        log.warning("reprise de l'ancien historique ratée (%s)", maison.message_erreur(exc))
        return 0


async def _reprendre_en_fond(base: Base, j, lot: int = TAILLE_LOT_REPRISE) -> int:
    """La même reprise, hors du démarrage : par lots, dans un fil ; l'appli répond (/health) pendant ce temps."""
    repris = 0
    try:
        restantes = await asyncio.to_thread(_lignes_a_reprendre, base, j)
        for i in range(0, len(restantes), lot):
            repris += await asyncio.to_thread(_reprendre_lot, j, restantes[i:i + lot])
            await asyncio.sleep(0)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                                       # noqa: BLE001
        log.warning("reprise de l'ancien historique ratée (%s)", maison.message_erreur(exc))
    return repris


@app.exception_handler(ErreurImmich)
async def _immich(_: Request, exc: ErreurImmich):
    return JSONResponse({"detail": str(exc)}, status_code=502)


@app.get("/health")
def sante(request: Request):
    # 0.18 : + version_socle, taches, copie_base (socle 0.9.0) ; messages d'erreur seulement avec le jeton commun
    # ou une session valide
    # 0.29 : `capacites` (contrat Registre 0.7.0) : Sillage comprend les séjours « repris » et « test »
    return {"ok": True, "version": __version__, "capacites": list(CAPACITES), "frises_pretes": len(ETAT["base"].preparees()),
            "sillages_prets": len(ETAT["base"].sillages_prets()),                    # 0.25
            **maison.sante(request, jeton_commun=maison.jetons(), session_ok=ETAT["sessions"].connecte(request.cookies))}


# ================================================================ connexion

@app.get("/api/session")
def session(request: Request):
    s = ETAT["sessions"]
    cfg: Config = ETAT["cfg"]
    return {"connecte": s.connecte(request.cookies), "version": __version__, "lecture_seule": cfg.lecture_seule,
            "origine_lecture_seule": cfg.origine_lecture_seule}


@app.post("/api/connexion")
async def connexion(request: Request, corps: dict = Body(...)):
    s = ETAT["sessions"]
    if ETAT["cfg"].attente_connexion:
        await asyncio.sleep(s.attente())
    if not s.verifier_mot_de_passe(str(corps.get("mot_de_passe", ""))):
        raise HTTPException(401, "Mot de passe incorrect.")
    r = JSONResponse({"ok": True})
    r.set_cookie(s.cookie, s.creer(), max_age=DUREE, httponly=True, samesite="strict", secure=en_https(request))
    return r


@app.post("/api/deconnexion")
def deconnexion():
    s = ETAT["sessions"]
    s.generation += 1
    try:
        _fichier_generation(ETAT["cfg"]).write_text(str(s.generation))
    except OSError:
        pass
    r = JSONResponse({"ok": True})
    r.delete_cookie(s.cookie)
    r.delete_cookie(COMMUN)      # « Se déconnecter » ferme aussi la connexion commune
    return r


# ================================================================ personnes

def _de_carnet() -> tuple[dict[str, dict], str]:
    """Les fiches de carnet liées à une personne d'Immich : identifiant Immich → fiche. Une lecture seule,
    avec le jeton de Sillage. Rend aussi la raison quand carnet ne répond pas (alors : Immich seul)."""
    cfg = ETAT["cfg"]
    if not cfg.jeton:
        return {}, ""
    try:
        with httpx.Client(timeout=10, transport=ETAT.get("carnet_transport")) as client:
            r = client.get(cfg.carnet_url + "/sillage/personnes", headers={"Authorization": f"Bearer {cfg.jeton}"})
        if r.status_code == 401:
            return {}, "carnet refuse le jeton de Sillage."
        r.raise_for_status()
        return {p["immich_id"]: p for p in r.json()["personnes"] if p.get("immich_id")}, ""
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        log.warning("carnet ne répond pas : %s", exc.__class__.__name__)
        return {}, "carnet ne répond pas."


def _personnes(frais: bool = False) -> dict[str, dict]:
    """Les personnes que Sillage connaît, gardées dix minutes : celles des fiches de carnet liées à Immich,
    et les personnes nommées et non masquées d'Immich. Le nom de la fiche passe devant celui d'Immich ;
    la date de naissance est toujours celle d'Immich."""
    garde_ = ETAT["personnes"]
    if garde_ and not frais and time.monotonic() - garde_[0] < MEMOIRE:
        return garde_[1]
    fiches, erreur = _de_carnet()
    liste = {}
    for p in ETAT["immich"].personnes():
        fiche = fiches.get(p["id"])
        if fiche:
            liste[p["id"]] = {**p, "name": fiche.get("nom") or p.get("name") or "", "carnet": True,
                              "proche": bool(fiche.get("proche")), "decede": bool(fiche.get("decede")),
                              **_fin(fiche)}
        elif (p.get("name") or "").strip() and not p.get("isHidden"):
            liste[p["id"]] = {**p, "carnet": False}
    ETAT["personnes"] = (time.monotonic(), liste)
    ETAT["carnet"] = {"regle": bool(ETAT["cfg"].jeton), "erreur": erreur, "fiches": len(fiches)}
    ETAT["derniere_lecture"] = time.time()
    return liste


def _fin(fiche: dict) -> dict:
    """0.14 : la date de décès d'une personne, celle de carnet quand la fiche en a une complète.
    0.14.1 : plus de saisie dans Sillage ; la date se met dans carnet ou dans Treemich."""
    de_carnet = calcul.jour(fiche.get("deces"))
    return {"fin": de_carnet.isoformat(), "fin_source": "carnet"} if de_carnet else {}


def _tag_de_chambre_noire() -> tuple[str, str]:
    """0.16 : le tag des scans non datés que pose Chambre noire (GET /externe/noms, jeton commun), quand Réglages le
    laisse vide. Rend (tag, raison si Chambre noire ne le donne pas) ; sans jeton commun, rien n'est demandé."""
    cfg = ETAT["cfg"]
    if not cfg.jeton:
        return "", ""
    try:
        with httpx.Client(timeout=5, transport=ETAT.get("chambre_noire_transport")) as client:
            r = client.get(cfg.chambre_noire_url + "/externe/noms", headers={"Authorization": f"Bearer {cfg.jeton}"})
        if r.status_code in (401, 404):
            return "", "Chambre noire refuse le jeton commun."
        r.raise_for_status()
        j = r.json()
        return (str(j.get("tag_non_datee") or "").strip() if j.get("regle") else ""), ""
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        log.warning("Chambre noire ne répond pas : %s", exc.__class__.__name__)
        return "", "Chambre noire ne répond pas."


def _reperes(frais: bool = False) -> tuple[dict[str, tuple[int, int]], set[str]]:
    """0.14 : les scans datés par Millésime (photo → (année, marge)) et ceux qui attendent une date, lus par leurs
    tags et gardés dix minutes. Sans droit de lire les tags, le chemin se fait sans eux (Connexion le dit).
    0.16 : les deux tags viennent de Réglages ; celui des non datées vide, il est demandé à Chambre noire."""
    garde_ = ETAT.get("reperes")
    if garde_ and not frais and time.monotonic() - garde_[0] < MEMOIRE:
        return garde_[1], garde_[2]
    tag_estimee = str(_reglage("tag_estimee") or "").strip().rstrip("/")
    tag_non_datee, source, raison = str(_reglage("tag_non_datee") or "").strip(), "reglages", ""
    if not tag_non_datee:
        tag_non_datee, raison = _tag_de_chambre_noire()
        source = "chambre-noire" if tag_non_datee else ""
    estimees: dict[str, tuple[int, int]] = {}
    non_datees: set[str] = set()
    etat = {"lu": False, "erreur": "", "estimees": 0, "non_datees": 0,
            "regle": bool(tag_estimee or tag_non_datee), "tag_non_datee": tag_non_datee, "source": source,
            "chambre_noire": raison}
    if etat["regle"]:
        try:
            tags = ETAT["immich"].etiquettes()
            for t in tags:
                valeur = t.get("value") or ""
                trouve = calcul.estimation(valeur, tag_estimee)
                if trouve:
                    for i in ETAT["immich"].ids_du_tag(t["id"]):
                        estimees[i] = trouve
                elif tag_non_datee and valeur == tag_non_datee:
                    non_datees.update(ETAT["immich"].ids_du_tag(t["id"]))
            etat.update(lu=True, estimees=len(estimees), non_datees=len(non_datees - set(estimees)))
            if tag_non_datee and not any((t.get("value") or "") == tag_non_datee for t in tags):
                d_ou = "réglé dans Réglages" if source == "reglages" else "donné par Chambre noire"
                etat["erreur"] = f"Le tag des scans non datés {d_ou} est introuvable dans Immich."
        except ErreurImmich as exc:
            log.warning("Tags illisibles : %s", exc)
            etat["erreur"] = str(exc)
    ETAT["reperes"] = (time.monotonic(), estimees, non_datees)
    ETAT["reperes_etat"] = etat
    return estimees, non_datees


@app.get("/api/personnes")
def personnes(frais: bool = False):
    """La liste d'ouverture. Avec carnet : ses fiches d'abord, les autres personnes d'Immich se trouvent par la recherche."""
    aujourd_hui = date.today()
    sortie = []
    for p in _personnes(frais).values():
        naissance = calcul.jour(p.get("birthDate"))
        sortie.append({"id": p["id"], "nom": p["name"].strip(), "naissance": naissance.isoformat() if naissance else None,
                       "age": calcul.age(naissance, aujourd_hui) if naissance and not p.get("decede") and not p.get("fin") else None,
                       "fin": p.get("fin"), "carnet": bool(p.get("carnet")), "proche": bool(p.get("proche")),
                       "decede": bool(p.get("decede") or p.get("fin"))})
    par_carnet = any(p["carnet"] for p in sortie)
    return {"personnes": sorted(sortie, key=lambda p: calcul._plat(p["nom"])), "par_carnet": par_carnet,
            "carnet": ETAT.get("carnet", {})}


def _mots() -> tuple[str, ...]:
    return tuple(m.strip().lower() for m in _reglage("mots") if m.strip())


def _muets() -> tuple[str, ...]:
    return tuple(m.strip() for m in _reglage("dossiers_muets") if m.strip())


def _noms_d_albums(photos: list[str]) -> dict[str, str]:
    """Le nom d'album de chaque photo phare, lu une fois puis gardé (huit lectures de front)."""
    connus: dict[str, str] = ETAT["albums"]
    a_lire = [p for p in photos if p not in connus]
    if a_lire:
        with ThreadPoolExecutor(max_workers=8) as file_:
            for photo, nom in zip(a_lire, file_.map(ETAT["immich"].album_de, a_lire)):
                connus[photo] = nom
    return {p: connus[p] for p in photos if connus.get(p)}


def _chemin(personne: str, frais: bool = False, hote: str = "") -> dict:
    """Le chemin d'une personne. Les photos lues dans Immich sont gardées dix minutes : une correction
    recalcule le chemin sans rien relire."""
    fiche = _personnes().get(personne)
    if not fiche:
        raise HTTPException(404, "Personne inconnue de Sillage.")
    resultat = _calcul_du_chemin(personne, fiche, frais)
    resultat["immich"] = adresse_immich(hote)                    # annuaire de l'Anneau
    resultat["immich_port"] = IMMICH_PORT                          # 0.16 : repli sans variable, calculé par l'interface
    return resultat


def _lire_photos(personne: str, recentes: bool = False) -> list[dict]:
    """Les photos de la personne dans Immich (gardées dix minutes en mémoire, 50 personnes au plus). `recentes` : une
    lecture de moins de dix minutes suffit (après une correction) ; sinon Immich est relu."""
    garde_ = ETAT["lues"].get(personne)
    if recentes and garde_ and time.monotonic() - garde_[0] < MEMOIRE:
        return garde_[1]
    garde_ = (time.monotonic(), list(ETAT["immich"].photos_de(personne)))
    with VERROU:
        lues = ETAT["lues"]
        lues.pop(personne, None)
        lues[personne] = garde_                    # M26 : la dernière lue passe en fin de table
        while len(lues) > LUES_MAX:
            del lues[next(iter(lues))]             # la plus anciennement lue part
        ETAT["connues"].update({p["id"]: p.get("checksum") or "" for p in garde_[1] if calcul.visible(p)})
    return garde_[1]


def _empreinte(photos: list[dict]) -> str:
    """0.25 : ce qui, dans les photos lues, change le sillage : la photo, son fichier, ses dates, son dossier et les
    personnes reconnues dessus. `updatedAt` n'y est pas : Immich le change pour des vignettes ou des visages recalculés."""
    lignes = sorted("|".join([str(p.get("id")), str(p.get("checksum") or ""), str(p.get("localDateTime") or ""),
                              str(p.get("fileCreatedAt") or ""), str(p.get("originalPath") or ""),
                              str(p.get("isArchived") or ""), str(p.get("visibility") or ""),
                              ",".join(sorted(str(q.get("id")) for q in p.get("people") or []))]) for p in photos)
    return hashlib.sha256("\n".join(lignes).encode()).hexdigest()


def _contexte(personne: str, photos: list[dict], sejours: list[dict]) -> str:
    """0.25 : le reste de ce qui change le sillage : réglages du calcul, repères de Millésime et de Chambre noire pour
    ses photos, corrections faites dans Sillage, version de Sillage."""
    estimees, non_datees = _reperes()
    ids = {p["id"] for p in photos}
    corps = {"v": __version__, "mots": list(_mots()), "muets": list(_muets()),
             "estimees": sorted([i, *estimees[i]] for i in ids & set(estimees)), "non_datees": sorted(ids & non_datees),
             "marques": ETAT["base"].marques(personne), "sejours": sejours}
    return hashlib.sha256(json.dumps(corps, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _calcul_sur(personne: str, fiche: dict, photos: list[dict], sejours: list[dict]) -> dict:
    estimees, non_datees = _reperes()
    return calcul.calculer(fiche, photos, _noms_d_albums, _mots(), ETAT["base"].marques(personne), _muets(),
                           estimees=estimees, non_datees=non_datees, sejours=sejours)


# ---------------------------------------------------------------- « Quoi de neuf » (0.26)
NOUVEAUTES_JOURS = 30        # fenêtre du propriétaire
NOUVEAUTES_MAX = 6           # étapes nommées une à une ; au-delà : « et n photos dans m autres étapes »


def _jour_local(texte: str) -> str:
    """Le moment (heure du conteneur, à la seconde) d'une date d'Immich en UTC (« 2026-11-27T23:30:00.000Z » →
    « 2026-11-28T00:30:00 » à Paris). 0.26.4 : à la seconde (avant : le jour), pour « J'ai vu »."""
    if not texte:
        return ""
    try:
        return datetime.fromisoformat(texte.replace("Z", "+00:00")).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    except ValueError:
        return texte[:19]


def _seuil(depuis: str) -> str:
    """Un jour veut dire « après ce jour » (fin de journée) ; un moment se compare tel quel."""
    return depuis if "T" in depuis else depuis + "T23:59:59"


def _ajouts(photos: list[dict]) -> dict[str, str]:
    """0.26 : photo → jour de son ajout à Immich (`createdAt`), photos visibles seulement."""
    return {p["id"]: _jour_local(p.get("createdAt") or "") for p in photos if calcul.visible(p)}


def _nouveautes(etapes: list[dict], ajouts: dict[str, str], depuis: str, photos_de=None) -> dict:
    """0.26 : ce qui est arrivé depuis `depuis` dans ces étapes : une étape dont toutes les photos sont nouvelles est une
    nouvelle étape, sinon « +n photos ». Une nouvelle photo prise avant `depuis` est « retrouvée » (archives, scans),
    sinon « récente ». Les plus fournies d'abord, `NOUVEAUTES_MAX` nommées, le reste résumé. `photos_de(e)` : les
    photos d'une étape (par défaut `e["photos"]`)."""
    liste = []
    for e in etapes:
        if e.get("masquee"):
            continue
        ids = [p["id"] if isinstance(p, dict) else p for p in (photos_de(e) if photos_de else e.get("photos") or [])]
        seuil = _seuil(depuis)
        neuves = [i for i in ids if (ajouts.get(i) or "") > seuil]
        if not neuves:
            continue
        liste.append({"cle": e["cle"], "nom": e.get("nom") or "", "debut": e["debut"], "fin": e.get("fin") or e["debut"],
                      "photos": len(neuves), "nombre": len(ids), "nouvelle": len(neuves) == len(ids),
                      "retrouvee": (e.get("fin") or e["debut"]) < depuis[:10], "phare": e.get("phare"),
                      "nouvelles": neuves, "ajoutee_le": max(ajouts[i] for i in neuves)[:10]})
    liste.sort(key=lambda n: (-n["photos"], n["debut"]))
    reste = liste[NOUVEAUTES_MAX:]
    return {"etapes": liste[:NOUVEAUTES_MAX], "autres_photos": sum(n["photos"] for n in reste), "autres_etapes": len(reste)}


def _depuis_jours(jours: int) -> str:
    return (date.today() - timedelta(days=jours)).isoformat()


def _depuis_le_vu() -> str:
    """0.26.4 : 30 jours, ou depuis le dernier « J'ai vu » du propriétaire s'il est plus récent."""
    return max(_depuis_jours(NOUVEAUTES_JOURS), ETAT["base"].reglage("nouveautes_vues_le", "") or "")


def _recentes(ajouts: dict[str, str]) -> list[str]:
    """Les photos ajoutées à Immich depuis 30 jours (ou le dernier « J'ai vu ») : marquées « nouvelle » dans le chemin."""
    d = _seuil(_depuis_le_vu())
    return sorted(i for i, j in ajouts.items() if j and j > d)


def _etapes_de(contenu: dict) -> list[dict]:
    return [e for ch in contenu.get("chapitres", []) for e in ch["etapes"]]


def _verrou_sillage(personne: str) -> threading.Lock:
    with VERROU:
        return ETAT["verrous_sillages"].setdefault(personne, threading.Lock())


def _preparer_sillage(personne: str, fiche: dict, forcer: bool = False, recentes: bool = False) -> tuple[dict, bool]:
    """0.25 : relit les photos, compare l'empreinte et le contexte au sillage gardé, recalcule et garde s'ils diffèrent
    (toujours avec `forcer`). Rend (sillage, refait). L'ancien sillage n'est remplacé qu'une fois le nouveau calculé."""
    with _verrou_sillage(personne):
        photos = _lire_photos(personne, recentes=recentes)
        sejours = ETAT["base"].sejours_de(personne)     # lus une fois : le contexte et le calcul voient les mêmes
        empreinte, contexte = _empreinte(photos), _contexte(personne, photos, sejours)
        deja = ETAT["base"].sillage_pret(personne)
        # 0.26.5 : « nouveau » = entré dans le sillage. Première préparation : la date d'ajout à Immich ; ensuite, une
        # photo qui apparaît (envoyée, ou visage reconnu ou nommé plus tard dans Immich) prend l'heure où Sillage la voit
        cree, avant = _ajouts(photos), (deja or {}).get("ajouts") or {}
        if avant:
            vu = datetime.now().isoformat(timespec="seconds")
            ajouts = {i: avant.get(i) or vu for i in cree}
        else:
            ajouts = cree
        if deja and not forcer and deja["empreinte"] == empreinte and deja["contexte"] == contexte and not deja["erreur"] \
                and (deja["ajouts"] or not ajouts):
            return {**deja["contenu"], "nouvelles": _recentes(deja["ajouts"])}, False
        contenu = _calcul_sur(personne, fiche, photos, sejours)
        connues = {p["id"]: p.get("checksum") or "" for p in photos if calcul.visible(p)}
        if fiche.get("carnet"):                    # seules les personnes de carnet sont gardées (choix du propriétaire)
            ETAT["base"].garder_sillage(personne, empreinte, contexte, contenu, connues, ajouts)
        return {**contenu, "nouvelles": _recentes(ajouts)}, True


def _calcul_du_chemin(personne: str, fiche: dict, frais: bool = False) -> dict:
    """0.20 : le calcul du chemin seul (sans l'adresse d'Immich), pour l'écran et pour /externe/personnes/…/etapes.
    0.25 : le sillage préparé d'avance est rendu tel quel (l'écran demande ensuite /verifier) ; `frais` relit tout."""
    if frais:
        ETAT["albums"].clear()
        _reperes(frais=True)
        return _preparer_sillage(personne, fiche, forcer=True)[0]
    pret = ETAT["base"].sillage_pret(personne) if fiche.get("carnet") else None
    if pret:
        ETAT["connues"].update(pret["connues"])            # les corrections marchent sans relire Immich
        return {**pret["contenu"], "pret": pret["le"], "nouvelles": _recentes(pret["ajouts"])}
    return _preparer_sillage(personne, fiche, recentes=True)[0]


@app.get("/api/chemin/{personne}")
def chemin(personne: str, request: Request, frais: bool = False):
    return _chemin(personne, frais, request.headers.get("host", ""))


@app.get("/api/nouveautes")
def nouveautes():
    """0.26 : « Quoi de neuf » du propriétaire : les sillages préparés (personnes de carnet) qui ont des photos ajoutées à
    Immich depuis 30 jours, les plus récents d'abord."""
    depuis = _depuis_le_vu()
    try:
        gens = _personnes()
    except Exception:
        gens = {}
    sortie = []
    for personne, contenu, ajouts in ETAT["base"].sillages_et_ajouts():
        f = gens.get(personne)
        if not f or not f.get("carnet"):
            continue
        n = _nouveautes(_etapes_de(contenu), ajouts, depuis)
        if n["etapes"]:
            sortie.append({"personne": personne, "nom": contenu["personne"]["nom"], **n,
                           "ajoutee_le": max(e["ajoutee_le"] for e in n["etapes"]),
                           "etapes": [{k: v for k, v in e.items() if k != "nouvelles"} for e in n["etapes"]]})
    sortie.sort(key=lambda x: x["ajoutee_le"], reverse=True)
    return {"depuis": depuis, "jours": NOUVEAUTES_JOURS, "vu_le": ETAT["base"].reglage("nouveautes_vues_le", "") or None,
            "personnes": sortie}


@app.post("/api/nouveautes/vu")
def nouveautes_vues():
    """0.26.4 : « J'ai vu » : ce qui est arrivé jusqu'ici n'est plus montré (sur tous les appareils) ; les prochaines
    arrivées reviendront dans « Quoi de neuf »."""
    le = datetime.now().isoformat(timespec="seconds")
    ancien = ETAT["base"].reglage("nouveautes_vues_le", "") or ""
    ETAT["base"].poser_reglage("nouveautes_vues_le", le)
    _noter("vu", "« Quoi de neuf » : tout est marqué comme vu.", None, None, avant={"vu_le": ancien}, apres={"vu_le": le},
           annulable=True)
    return {"ok": True, "vu_le": le}


@app.get("/externe/nouveautes")
def nouveautes_externes(request: Request, personne: str = "", depuis: str = ""):
    """0.26, contrat 1 avec la Gazette (La Récidive) : les nouveautés du sillage d'une personne depuis un jour (la fin de
    son séjour précédent) : étapes {nom, annee, photos (nouvelles), nombre, nouvelle, retrouvee}, 6 au plus, puis le
    reste résumé. Mêmes photos que la frise d'un invité seul (photos visibles, corrections du propriétaire comprises).
    Personne inconnue : liste vide."""
    _porte_commune(request)
    if not JOUR.match(depuis):
        raise HTTPException(422, "depuis : un jour AAAA-MM-JJ est attendu.")
    fiche = _personnes().get(personne) if UUID.match(personne) else None
    if not fiche:
        return {"contrat": 1, "etapes": [], "autres_photos": 0, "autres_etapes": 0}
    contenu = _calcul_du_chemin(personne, fiche)
    pret = ETAT["base"].sillage_pret(personne) if fiche.get("carnet") else None
    ajouts = pret["ajouts"] if pret and pret["ajouts"] else _ajouts(_lire_photos(personne, recentes=True))
    n = _nouveautes(_etapes_de(contenu), ajouts, depuis)
    return {"contrat": 1, "autres_photos": n["autres_photos"], "autres_etapes": n["autres_etapes"],
            "etapes": [{"nom": e["nom"], "annee": int(e["debut"][:4]), "debut": e["debut"], "photos": e["photos"],
                        "nombre": e["nombre"], "nouvelle": e["nouvelle"], "retrouvee": e["retrouvee"]} for e in n["etapes"]]}


@app.get("/api/chemin/{personne}/verifier")
def verifier(personne: str, request: Request):
    """0.25 : appelé par l'écran juste après un sillage préparé : relit les photos dans Immich et rend {pareil: true},
    ou le sillage refait (et gardé) quand les photos ou les réglages ont changé."""
    fiche = _personnes().get(personne)
    if not fiche:
        raise HTTPException(404, "Personne inconnue de Sillage.")
    contenu, refait = _preparer_sillage(personne, fiche)
    if not refait:
        return {"pareil": True}
    return {**contenu, "immich": adresse_immich(request.headers.get("host", "")), "immich_port": IMMICH_PORT,
            "mis_a_jour": True}


def _apres_correction(personne: str) -> None:
    """Ce qui suit une correction (ou son annulation) : les frises d'invités où paraît la personne sont refaites, et son
    sillage préparé est refait tout de suite (le contexte a changé) avec les photos déjà lues."""
    _oublier([i["jeton"] for i in ETAT["base"].invitations() if any(p["id"] == personne for p in i["personnes"])])
    fiche = _personnes().get(personne)
    if fiche:
        _preparer_sillage(personne, fiche, recentes=True)


@app.post("/api/chemin/{personne}/marque")
def marquer(personne: str, request: Request, corps: dict = Body(...)):
    """Une correction : « ce n'est pas elle », retirer une photo, choisir la photo phare, nommer ou masquer une étape.
    `effacer` : les photos dont on retire la marque ; `poser` : la photo qui la reçoit (aucune : on ne fait que retirer).
    0.32 : « hors_temps_forts » ne vise pas une photo mais un séjour de la personne : `{sorte, sejour, retirer}`.
    Rien n'est écrit dans Immich."""
    if personne not in _personnes():
        raise HTTPException(404, "Personne inconnue de Sillage.")
    sorte, valeur = str(corps.get("sorte", "")), str(corps.get("valeur") or "").strip()[:200]
    if sorte not in SORTES:
        raise HTTPException(422, "Correction inconnue.")
    if sorte == "hors_temps_forts":
        rid, retirer = str(corps.get("sejour") or ""), corps.get("retirer")
        if not isinstance(retirer, bool):
            raise HTTPException(422, "« retirer » doit être vrai ou faux.")
        if all(s["id"] != rid for s in ETAT["base"].sejours_de(personne)):
            raise HTTPException(404, "Séjour inconnu de Sillage : relis le chemin.")
        cle = f"sejour:{rid}"
        _poser_correction(personne, sorte, [cle], cle if retirer else None, "")
        return _chemin(personne, hote=request.headers.get("host", ""))
    connues = ETAT["connues"]
    demandees = [str(i) for i in (corps.get("effacer") or [])] + ([str(corps["poser"])] if corps.get("poser") else [])
    if not demandees or any(not connues.get(i) for i in demandees):
        raise HTTPException(404, "Photo inconnue de Sillage : relis le chemin.")
    if sorte == "titre" and corps.get("poser") and not valeur:
        raise HTTPException(422, "Le nom est vide.")
    effacer = [connues[str(i)] for i in (corps.get("effacer") or [])]
    poser = connues[str(corps["poser"])] if corps.get("poser") else None
    _poser_correction(personne, sorte, effacer, poser, valeur)
    return _chemin(personne, hote=request.headers.get("host", ""))


def _poser_correction(personne: str, sorte: str, effacer: list[str], poser: str | None, valeur: str) -> None:
    """Pose la marque, la note au Journal (annulable), puis refait ce qui en dépend."""
    touchees = list(dict.fromkeys(effacer + ([poser] if poser else [])))
    avant = _marques_de(personne, sorte, touchees)
    ETAT["base"].marquer(personne, sorte, effacer, poser, valeur)
    apres = _marques_de(personne, sorte, touchees)
    if sorte == "hors_temps_forts" and apres == avant:      # 0.32 : déjà retiré (ou déjà remis) : rien à noter ni à refaire
        return
    _noter_correction(personne, sorte, avant, apres, valeur)
    _apres_correction(personne)


# ================================================================ invités des chambres (0.5)

def _toutes() -> list[dict]:
    """Toutes les personnes nommées d'Immich (masquées comprises), gardées dix minutes : pour retrouver un invité."""
    garde_ = ETAT["toutes"]
    if not garde_ or time.monotonic() - garde_[0] > MEMOIRE:
        garde_ = (time.monotonic(), [p for p in ETAT["immich"].personnes() if (p.get("name") or "").strip()])
        ETAT["toutes"] = garde_
    return garde_[1]


def _trouver(nom: str) -> dict | None:
    """La personne d'Immich qui porte exactement ce nom (comme l'intégration des chambres : à l'identique,
    puis sans accents ni majuscules). Deux personnes du même nom : aucune, on ne devine pas."""
    import unicodedata
    voulu = unicodedata.normalize("NFC", nom.strip())
    for egal in (lambda p: unicodedata.normalize("NFC", p["name"].strip()) == voulu,
                 lambda p: calcul._plat(p["name"].strip()) == calcul._plat(voulu)):
        trouves = [p for p in _toutes() if egal(p)]
        if len(trouves) == 1:
            return trouves[0]
        if len(trouves) > 1:
            return None
    return None


@app.post("/ha/sejour")
def sejour(corps: dict = Body(...)):
    """Home Assistant prépare l'invitation d'une chambre pour son séjour : les noms des invités, le dernier jour.
    Rend le chemin de la page à afficher (/invite/<jeton>), valable jusqu'au lendemain midi. Sans nom : l'invitation
    de la chambre est retirée. Rien n'est écrit dans Immich.
    0.28 : ancienne voie, fermée en service (410) — les séjours viennent de Registre (PUT /registre/sejours/{id}) ;
    SILLAGE_PORTE_HA_SEJOURS=oui la rouvre pour revenir en arrière."""
    if not ETAT["cfg"].porte_ha_sejours:
        raise HTTPException(410, "Sillage reçoit les séjours de Registre (0.28) : /ha/sejour est fermée "
                                 "(SILLAGE_PORTE_HA_SEJOURS=oui pour la rouvrir).")
    chambre = str(corps.get("chambre", "")).strip()[:40]
    if not chambre:
        raise HTTPException(422, "Chambre manquante.")
    noms = [str(n).strip() for n in (corps.get("noms") or []) if str(n).strip()][:4]
    if not noms:
        ETAT["base"].retirer_invites(chambre)
        _noter("sejour", f"Page d'invités de la {_nom_chambre(chambre)} retirée (Home Assistant).", "externe", None)
        return {"chemin": "", "trouves": [], "manquants": [], "expire": None}
    try:
        dernier = date.fromisoformat(str(corps.get("jusqu_au", ""))[:10])
    except ValueError:
        raise HTTPException(422, "Date de fin illisible (AAAA-MM-JJ).")
    if not date.today() <= dernier <= date.today() + timedelta(days=400):
        raise HTTPException(422, "Date de fin hors du séjour possible.")
    expire = datetime.combine(dernier + timedelta(days=1), datetime.min.time()).replace(hour=12).isoformat(timespec="seconds")
    try:
        du = date.fromisoformat(str(corps.get("du") or "")[:10]).isoformat() if corps.get("du") else ""
    except ValueError:
        du = ""                                          # 0.6 : facultative, ne bloque rien
    trouves, manquants = [], []
    for n in noms:
        p = _trouver(n)
        (trouves.append({"id": p["id"], "nom": n}) if p else manquants.append(n))
    jeton = ETAT["base"].poser_invite(chambre, trouves or [{"id": "", "nom": n} for n in noms], expire, du, dernier.isoformat())
    if not ETAT["base"].frise(jeton):                # nouvelle invitation : sa frise se prépare tout de suite, en fond
        _en_fond(_preparer, [jeton])
    _noter("sejour", f"Page d'invités de la {_nom_chambre(chambre)} préparée jusqu'au {historique.date_courte(dernier.isoformat())} "
                     "(Home Assistant).", "externe", None)
    return {"chemin": f"/invite/{jeton}", "trouves": [t["nom"] for t in trouves], "manquants": manquants, "expire": expire}


# ================================================================ Registre (0.28, jeton commun)

ETATS_REGISTRE = ("reserve", "en_cours", "termine", "annule")
_ETAT_SEJOUR = {"reserve": "réservé", "en_cours": "en cours", "termine": "terminé", "annule": "annulé"}
CAPACITES = ("repris", "test")          # 0.29 : annoncées dans /health ; Registre n'envoie « repris » ou « test » qu'à qui les a
REFUS_MINIATURES: dict[str, float] = {}  # 0.29 : photo refusée → quand ; un refus est gardé 10 min (Immich n'est pas relu)
REFUS_DUREE_S = 600


def _jeton_commun(request: Request) -> None:
    acceptes = maison.jetons()
    if not acceptes:
        raise HTTPException(404, "Not Found")
    if not maison.jeton_valide(maison.jeton_propose(request.headers), acceptes):
        raise HTTPException(401, "Jeton manquant ou invalide.")


def _sejours_affiches(vivants: list[dict]) -> list[dict]:
    """Même règle que Registre : le séjour affiché d'une chambre est celui en cours, sinon le prochain ; la page montre
    tous les lits qui le chevauchent (un couple aux mêmes dates : une page, leur chemin ensemble)."""
    auj = date.today().isoformat()
    en_cours = [s for s in vivants if s["arrivee"] <= auj <= s["depart"]]
    futurs = sorted((s for s in vivants if s["arrivee"] > auj), key=lambda s: s["arrivee"])
    affiche = en_cours[0] if en_cours else (futurs[0] if futurs else None)
    if affiche is None:
        return []
    return [s for s in vivants if s["arrivee"] <= affiche["depart"] and affiche["arrivee"] <= s["depart"]]


def _personne_d_invite(inv: dict) -> dict | None:
    """La personne d'Immich d'un invité de Registre : par son identifiant Immich, sinon par son nom exact."""
    if inv.get("immich_id"):
        p = next((x for x in _toutes() if x.get("id") == inv["immich_id"]), None)
        if p:
            return p
    return _trouver(inv["nom"])


def _refaire_chambre(chambre: str) -> str:
    """La page d'invitation de la chambre d'après les séjours de Registre ; rend son chemin (vide : pas d'invités)."""
    groupe = _sejours_affiches(ETAT["base"].registre_vivants(chambre))
    if not groupe:
        ETAT["base"].retirer_invites(chambre)
        return ""
    noms, trouves, vus = [], [], set()
    for s in groupe:
        for inv in s["invites"]:
            if inv["nom"] in vus:
                continue
            vus.add(inv["nom"])
            noms.append(inv["nom"])
            p = _personne_d_invite(inv)
            if p:
                trouves.append({"id": p["id"], "nom": inv["nom"]})
    if not noms:
        ETAT["base"].retirer_invites(chambre)
        return ""
    dernier = date.fromisoformat(max(s["depart"] for s in groupe))
    du = min(s["arrivee"] for s in groupe)
    expire = datetime.combine(dernier + timedelta(days=1), datetime.min.time()).replace(hour=12).isoformat(timespec="seconds")
    jeton = ETAT["base"].poser_invite(chambre, trouves or [{"id": "", "nom": n} for n in noms], expire, du,
                                      dernier.isoformat())
    if not ETAT["base"].frise(jeton):
        _en_fond(_preparer, [jeton])
    return f"/invite/{jeton}"


@app.put("/registre/sejours/{rid}")
def registre_sejour(rid: str, request: Request, corps: dict = Body(...)):
    """Registre annonce un séjour (un lit) : {id, version, chambre, arrivee, depart, etat, invites:[{nom, personne_id,
    immich_id}]}. Sillage refait la page d'invitation de la chambre (séjour en cours, sinon le prochain, avec tous les
    lits qui le chevauchent). Version déjà reçue : rien ; annulé ou terminé : jamais rouvert. Réponse : la version
    reçue et le chemin de la page de la chambre (vide : pas d'invités), que Registre donne à Home Assistant."""
    _jeton_commun(request)
    base = ETAT["base"]
    rid = str(rid)[:40]
    try:
        version = int(corps.get("version"))
    except (TypeError, ValueError):
        raise HTTPException(422, "Version manquante.")
    etat = str(corps.get("etat") or "")
    chambre = str(corps.get("chambre") or "").strip()[:40]
    if etat not in ETATS_REGISTRE or not chambre:
        raise HTTPException(422, "État ou chambre manquant.")
    try:
        arrivee = date.fromisoformat(str(corps.get("arrivee") or "")[:10]).isoformat()
        depart = date.fromisoformat(str(corps.get("depart") or "")[:10]).isoformat()
    except ValueError:
        raise HTTPException(422, "Dates illisibles (AAAA-MM-JJ).")
    if depart < arrivee:
        raise HTTPException(422, "Dates de séjour impossibles.")
    drapeaux = {}
    for cle in ("repris", "test"):                         # 0.29 : absent = faux ; autre chose qu'un booléen = refusé
        v = corps.get(cle, False)
        if not isinstance(v, bool):
            raise HTTPException(422, f"« {cle} » doit être vrai ou faux.")
        drapeaux[cle] = v
    invites = []
    for x in (corps.get("invites") or [])[:4]:
        nom = " ".join(str((x or {}).get("nom") or "").split())[:80]
        if nom:
            invites.append({"nom": nom, "personne_id": str((x or {}).get("personne_id") or "")[:20],
                            "immich_id": str((x or {}).get("immich_id") or "")[:80]})
    ancien = base.registre_sejour(rid)
    if ancien and version <= ancien["version"]:           # rejouée : acceptée, sans effet
        accuse = {"version_recue": ancien["version"]}
        if not ancien["repris"] and not ancien["test"]:
            accuse["chemin"] = _chemin_chambre(ancien["chambre"])
        return accuse
    if ancien and ancien["etat"] in ("annule", "termine") and etat != ancien["etat"] \
            and not (ancien["etat"] == "termine" and etat == "annule"):
        etat = ancien["etat"]                              # jamais rouvert (0.32 : un séjour terminé peut être annulé)
    base.poser_registre(rid, version, chambre, arrivee, depart, etat, invites, **drapeaux)
    REFUS_MINIATURES.clear()                               # 0.29 : un séjour change, les refus gardés ne valent plus
    base.poser_reglage("registre_dernier_appel", datetime.now().isoformat(timespec="seconds"))
    _noter("sejour", f"Séjour annoncé par Registre : {_nom_chambre(chambre)}, du {historique.date_courte(arrivee)} au "
                     f"{historique.date_courte(depart)} ({_ETAT_SEJOUR.get(etat, etat)}"
                     + (", repris" if drapeaux["repris"] else ", essai" if drapeaux["test"] else "") + ").", "externe", "registre")
    # 0.32 : une étape de séjour naît, change ou part : les sillages déjà préparés de ses invités sont refaits en fond
    touches = {i["immich_id"] for i in invites + (ancien["invites"] if ancien else []) if i["immich_id"]}
    if not drapeaux["test"] or (ancien and not ancien["test"]):
        prets = sorted(touches & set(base.sillages_prets()))
        if prets:
            _demander(prets, par="registre")
    if drapeaux["repris"] or drapeaux["test"]:
        # 0.29 : « repris » (séjour d'avant Registre) ou « test » : rangé, rien d'autre. Ni page d'invité, ni jeton,
        # ni frise, ni oubli d'un séjour noté ; la page de la chambre en cours n'est pas touchée. L'accusé d'un séjour
        # repris ne porte pas de chemin ; celui d'un séjour « test » non plus (aucune page pour lui).
        # Seule exception : « test » qui change sur un séjour déjà connu : la page de sa chambre est refaite (il en
        # sort ou y revient), comme pour une annonce normale.
        if not drapeaux["repris"] and ancien and ancien["test"] != drapeaux["test"]:
            if ancien["chambre"] != chambre:
                _refaire_chambre(ancien["chambre"])
            _refaire_chambre(chambre)
        return {"version_recue": version} if drapeaux["repris"] else {"version_recue": version, "chemin": ""}
    if ancien and ancien["chambre"] != chambre:
        _refaire_chambre(ancien["chambre"])
    return {"version_recue": version, "chemin": _refaire_chambre(chambre)}


def _chemin_chambre(chambre: str) -> str:
    inv = next((i for i in ETAT["base"].invitations() if i["chambre"] == chambre), None)
    return f"/invite/{inv['jeton']}" if inv else ""


# ---------------------------------------------------------------- souvenirs d'un séjour (0.29)

def _invites_immich(sejour: dict) -> list[dict]:
    """Les invités d'un séjour qui ont un `immich_id` : eux seuls obtiennent des photos (jamais par le nom : un
    homonyme en nom libre n'a rien)."""
    return [i for i in sejour["invites"] if UUID.match(i.get("immich_id") or "")]


def _dans_le_sejour(sejour: dict, quand: datetime | None) -> bool:
    return quand is not None and sejour["arrivee"] <= quand.date().isoformat() <= sejour["depart"]


@app.get("/registre/sejours/{rid}/photos")
def registre_photos(rid: str, request: Request, limite: int = Query(24, ge=1, le=200)):
    """0.29 (contrat Registre, § 5) : les photos prises de l'arrivée au départ inclus (heure de Paris) où au moins un
    invité du séjour qui a un `immich_id` est reconnu, de la plus ancienne à la plus récente, `limite` au plus.
    Aucun invité avec `immich_id` : liste vide, Immich n'est pas interrogé. Séjour inconnu : 404."""
    _jeton_commun(request)
    sejour = ETAT["base"].registre_sejour(str(rid)[:40])
    if not sejour:
        raise HTTPException(404, "Séjour inconnu de Sillage.")
    # La page n'est donnée que si elle est celle de ce séjour (un séjour repris n'a pas la sienne, et la page d'une
    # chambre en cours ne doit pas mener à d'autres invités).
    affiches = _sejours_affiches(ETAT["base"].registre_vivants(sejour["chambre"]))
    page = _chemin_chambre(sejour["chambre"]) if any(s["id"] == sejour["id"] for s in affiches) else ""
    trouvees: dict[str, dict] = {}
    invites = _invites_immich(sejour) if sejour["etat"] != "annule" else []      # annulé : rien ne s'est passé
    if invites:
        debut = datetime.fromisoformat(sejour["arrivee"]).replace(tzinfo=calcul.PARIS) - timedelta(days=1)
        fin = datetime.fromisoformat(sejour["depart"]).replace(tzinfo=calcul.PARIS) + timedelta(days=2)
        apres = debut.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")     # marge d'un jour : le tri exact est ici
        avant = fin.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for inv in invites:
            for p in ETAT["immich"].photos_entre(inv["immich_id"], apres, avant):
                quand = calcul.quand_paris(p)
                if p.get("type") != "IMAGE" or not calcul.visible(p) or not _dans_le_sejour(sejour, quand):
                    continue
                fiche = trouvees.setdefault(p["id"], {"quand": quand, "sur": set()})
                fiche["sur"] |= _personnes_sur(p) | {inv["immich_id"]}
    photos = [{"id": i, "date": f["quand"].isoformat(timespec="seconds"),
               "personnes": [x["nom"] for x in invites if x["immich_id"] in f["sur"]],
               "miniature": f"/registre/photos/{i}/miniature"}
              for i, f in sorted(trouvees.items(), key=lambda x: (x[1]["quand"], x[0]))[:limite]]
    return {"page": page, "photos": photos}


@app.get("/registre/photos/{asset_id}/miniature")
def registre_miniature(asset_id: str, request: Request):
    """0.29 : la miniature d'une photo, lue dans Immich par Sillage (gardée sur disque comme les autres vignettes).
    Refusée (404) si la photo n'apparaît dans aucun séjour connu : prise pendant ses dates, avec un de ses invités
    qui a un `immich_id`."""
    _jeton_commun(request)
    if not UUID.match(asset_id):
        raise HTTPException(404, "Photo inconnue de Sillage.")
    refuse = REFUS_MINIATURES.get(asset_id)
    if refuse is not None and time.monotonic() - refuse < REFUS_DUREE_S:
        raise HTTPException(404, "Photo inconnue de Sillage.")           # refus déjà vu : Immich n'est pas relu
    # Les séjours annulés ne comptent pas : aucun invité n'est venu.
    candidats = [s for s in ETAT["base"].registre_tous() if s["etat"] != "annule" and _invites_immich(s)]
    photo = ETAT["immich"].photo(asset_id) if candidats else None        # aucun séjour possible : Immich n'est pas appelé
    sur, quand = (_personnes_sur(photo), calcul.quand_paris(photo)) if photo else (set(), None)
    if not (photo and photo.get("type") == "IMAGE" and calcul.visible(photo)
            and any(_dans_le_sejour(s, quand) and sur & {i["immich_id"] for i in _invites_immich(s)} for s in candidats)):
        if len(REFUS_MINIATURES) > 5000:
            REFUS_MINIATURES.clear()
        REFUS_MINIATURES[asset_id] = time.monotonic()
        raise HTTPException(404, "Photo inconnue de Sillage.")
    return _vignette(asset_id, "thumbnail")


def _pour_invite(c: dict, photos_etapes: dict | None = None) -> dict:
    """Ce qu'un invité voit d'un chemin : les étapes visibles, la photo phare de chacune. Ni corrections,
    ni photos mises de côté, ni lien vers Immich. 0.12.1 : `photos_etapes` (phare → photos de l'étape, images seules)
    est rempli à part, pour « Voir l'album » ; il ne part jamais tel quel vers l'invité."""
    chapitres = []
    for ch in c["chapitres"]:
        if photos_etapes is not None:
            for e in ch["etapes"]:
                if not e["masquee"]:
                    photos_etapes.setdefault(e["phare"], []).extend(p["id"] for p in e.get("photos", []) if not p["video"])
        etapes = [{**{k: e.get(k) for k in ("cle", "nom", "debut", "fin", "quand", "fois", "age", "vers", "nombre", "phare", "temps_fort")},
                   **({"sejour": True} if e.get("sejour") else {})}
                  for e in ch["etapes"] if not e["masquee"]]
        if etapes:
            chapitres.append({"cle": ch["cle"], "titre": ch["titre"], "etapes": etapes})
    return {"nom": c["personne"]["nom"], "chapitres": chapitres, "etapes": sum(len(ch["etapes"]) for ch in chapitres)}


def _personnes_sur(photo: dict) -> set[str]:
    return {x["id"] for x in photo.get("people") or [] if x.get("id")}


def _ensemble(gens: list[dict], fiches: dict, lire_marques, photos_etapes: dict | None = None) -> dict | None:
    """0.7 : la frise de plusieurs invités. Les moments communs (photos où ils sont tous), et pour chacun ses photos
    seul ou avec les hôtes de la maison (réglage « hôtes ») : une photo où il y a quelqu'un d'autre n'est pas prise.
    Chaque étape dit à qui elle est (`qui` : « ensemble » ou le rang de l'invité), par décennie du calendrier."""
    hotes = {h["id"] for h in ETAT["base"].reglage("hotes", [])}
    ids = [g["id"] for g in gens]
    noms = [g["nom"] for g in gens]
    marques_communes: dict = {}
    for g in gens:
        for empreinte, m in lire_marques(g["id"]).items():
            marques_communes.setdefault(empreinte, {}).update(m)
    groupes = [("ensemble", {"id": ids[0], "name": ", ".join(noms[:-1]) + " et " + noms[-1]},
                list(ETAT["immich"].photos_ensemble(ids)), marques_communes)]
    for rang, g in enumerate(gens):
        permis = {g["id"]} | hotes
        a_lui = [p for p in ETAT["immich"].photos_de(g["id"]) if _personnes_sur(p) <= permis]
        groupes.append((rang, {**fiches.get(g["id"], {"id": g["id"]}), "name": g["nom"]}, a_lui, lire_marques(g["id"])))
    chapitres: dict[str, dict] = {}
    for qui, fiche, photos, marques in groupes:
        if not photos:
            continue
        estimees, non_datees = _reperes()
        for ch in _pour_invite(calcul.calculer(fiche, photos, _noms_d_albums, _mots(), marques, _muets(),
                                               decennies=True, estimees=estimees, non_datees=non_datees), photos_etapes)["chapitres"]:
            dest = chapitres.setdefault(ch["cle"], {"cle": ch["cle"], "titre": ch["titre"], "etapes": []})
            dest["etapes"] += [{**e, "cle": f"{qui}-{e['cle']}", "qui": qui} for e in ch["etapes"]]
    if not any(ch["etapes"] for ch in chapitres.values()):
        return None
    ordre = sorted(chapitres.values(), key=lambda ch: min(e["debut"] for e in ch["etapes"]))
    for ch in ordre:
        ch["etapes"].sort(key=lambda e: (e["debut"], str(e["qui"])))
    return {"nom": groupes[0][1]["name"], "ensemble": True, "invites": noms, "chapitres": ordre,
            "etapes": sum(len(ch["etapes"]) for ch in ordre)}


def _calculer(inv: dict) -> dict:
    """La frise d'une invitation, lue dans Immich (le travail lent). Rend un dictionnaire gardable en JSON :
    ce que voit l'invité, plus les clés « _ » qui ne partent jamais vers lui."""
    gens = [p for p in inv["personnes"] if p["id"]]
    fiches = {p["id"]: p for p in _toutes()}
    lire_marques = ETAT["base"].marques
    commun, chacun, photos_etapes = None, [], {}
    if len(gens) > 1:
        commun = _ensemble(gens, fiches, lire_marques, photos_etapes)
    # 0.28 (choix du propriétaire du 11/12/2026) : à plusieurs, le chemin de chacun aussi, en onglets après « Ensemble »
    # À plusieurs, chaque chemin ne prend que les photos permises dans la page commune (M25 : jamais une photo où il y a
    # quelqu'un d'autre que les invités et les hôtes).
    estimees, non_datees = _reperes() if gens else (None, None)
    hotes_ = {h["id"] for h in ETAT["base"].reglage("hotes", [])} if len(gens) > 1 else set()
    tous_ = {g["id"] for g in gens}
    registre = ETAT["base"].registre_tous() if gens else []      # 0.32 : la table des séjours lue une fois par calcul
    for g in gens:
        fiche = {**fiches.get(g["id"], {"id": g["id"]}), "name": g["nom"]}
        siennes = [p for p in ETAT["immich"].photos_de(g["id"])
                   if len(gens) == 1 or tous_ <= _personnes_sur(p) or _personnes_sur(p) <= {g["id"]} | hotes_]
        c = _pour_invite(calcul.calculer(fiche, siennes, _noms_d_albums, _mots(),
                                         lire_marques(g["id"]), _muets(), estimees=estimees, non_datees=non_datees,
                                         sejours=ETAT["base"].sejours_de(g["id"], registre)), photos_etapes)
        if c["etapes"]:
            chacun.append(c)
    resultat = {"invites": [p["nom"] for p in inv["personnes"]], "commun": commun, "chacun": chacun,
                "accueil": commun is None and not chacun}
    phares = sorted({e["phare"] for c in ([commun] if commun else []) + chacun for ch in c["chapitres"] for e in ch["etapes"]})
    # Les photos où un invité est reconnu servent à « Voir l'album » (0.12.1) : lues ici, pas au clic de l'invité.
    # M25 (audit du 17/11/2026) : même filtre que le chemin (rien d'archivé, de masqué ni de verrouillé ; à plusieurs,
    # photo de tous les invités ou d'un seul avec les hôtes, jamais avec quelqu'un d'autre).
    hotes = {h["id"] for h in ETAT["base"].reglage("hotes", [])} if len(gens) > 1 else set()
    tous = {g["id"] for g in gens}
    # 0.17 : la date que l'invité voit de chaque photo (None : pas encore datée) et « Aidez-moi à dater » : les photos
    # d'un invité hors du chemin faute de date (tag des non datées, sans estimation), sauf celles que le propriétaire a écartées.
    estimees, non_datees = _reperes()
    photos_gens: set[str] = set()
    ajouts: dict[str, str] = {}                  # 0.26 : jour d'ajout à Immich de chaque photo de la frise
    dates: dict[str, str | None] = {}
    aidez: dict[str, str] = {}
    for g in gens:
        marques = lire_marques(g["id"])
        for p in ETAT["immich"].photos_de(g["id"]):
            if not calcul.visible(p) or not (len(gens) == 1 or tous <= _personnes_sur(p) or _personnes_sur(p) <= {g["id"]} | hotes):
                continue
            photos_gens.add(p["id"])
            ajouts[p["id"]] = _jour_local(p.get("createdAt") or "")
            sans_date = p["id"] in non_datees and p["id"] not in estimees
            quand = calcul.date_de(p)
            dates[p["id"]] = None if sans_date or quand is None else quand.date().isoformat()
            ecartee = {"pas_elle", "retiree"} & set(marques.get(p.get("checksum") or "", {}))
            if sans_date and not ecartee:
                aidez.setdefault(p["id"], p.get("localDateTime") or p.get("fileCreatedAt") or "")
    return {**resultat, "_phares": phares, "_gens": [g["id"] for g in gens], "_photos_etapes": photos_etapes,
            "_photos_gens": sorted(photos_gens), "_dates": dates, "_ajouts": ajouts,
            "_aidez": [i for i, _ in sorted(aidez.items(), key=lambda x: (x[1], x[0]))][:AIDEZ_MAX]}


def _en_memoire(jeton: str, contenu: dict) -> dict:
    """La frise gardée telle qu'elle sert : ensembles pour les contrôles ; les photos d'album déjà ouvertes restent permises."""
    avant = ETAT["invites"].get(jeton)
    vue = {**contenu, "_phares": set(contenu["_phares"]), "_photos_gens": set(contenu["_photos_gens"]),
           "_album": avant["_album"] if avant else set(), "_aidez_vus": set(contenu.get("_aidez", []))}
    # 0.17 : identifiant opaque → identifiant Immich, pour toutes les photos que la vue de l'invitation peut montrer
    # (phares, photos des étapes et de « Voir l'album », « Aidez-moi à dater »)
    permises = vue["_phares"] | vue["_photos_gens"] | vue["_aidez_vus"] \
        | {i for liste in contenu.get("_photos_etapes", {}).values() for i in liste}
    vue["_ids"] = {_opaque(jeton, a): a for a in permises}
    ETAT["invites"][jeton] = vue
    return vue


def _opaque(jeton: str, asset: str) -> str:
    """0.17 : l'identifiant d'une photo pour une invitation : stable, propre à Sillage, sans rien de l'identifiant Immich
    (HMAC de la clé gardée dans la base). Une autre invitation voit un autre identifiant pour la même photo."""
    return hmac.new(ETAT["cle_photos"], f"{jeton}|{asset}".encode(), hashlib.sha256).hexdigest()[:24]


def _asset(inv: dict, photo: str) -> str | None:
    """L'identifiant Immich derrière un identifiant opaque de cette invitation ; None s'il n'est pas de sa vue."""
    return inv["_ids"].get(photo) if OPAQUE.match(photo or "") else None


def _verrou(jeton: str) -> threading.Lock:
    with VERROU:
        return ETAT["verrous"].setdefault(jeton, threading.Lock())


def _preparer_un(jeton: str, refaire: bool = True) -> dict | None:
    """Calcule et garde la frise d'une invitation. Sans `refaire`, une frise déjà gardée (par un autre fil) suffit."""
    with _verrou(jeton):
        inv = ETAT["base"].invite(jeton)
        if not inv:
            ETAT["invites"].pop(jeton, None)
            return None
        if not refaire and (deja := ETAT["base"].frise(jeton)):
            return _en_memoire(jeton, deja[0])
        contenu = _calculer(inv)
        ETAT["base"].garder_frise(jeton, contenu)
        return _en_memoire(jeton, contenu)


def _chauffer(vue: dict) -> None:
    """Les photos phares d'une frise, lues d'avance dans Immich et gardées sur disque : l'invité les voit sans attendre."""
    for photo in sorted(vue["_phares"]):
        if not ETAT["cache"].lire(f"{photo}-preview"):
            try:
                _vignette(photo, "preview")
            except Exception as exc:                 # une image illisible n'arrête pas la préparation
                log.warning("Vignette %s non préparée : %s", photo, exc)


def _preparer(jetons: list[str]) -> None:
    for jeton in jetons:
        try:
            with maison.TACHES.tour(TACHE_PREPARATION):      # 0.18 : une frise = un tour suivi dans /health
                vue = _preparer_un(jeton)
                if vue:
                    _chauffer(vue)
        except Exception as exc:                     # Immich muet : la frise d'avant reste, la nuit suivante réessaie
            log.warning("Frise de l'invitation non préparée : %s", exc)


def _en_fond(travail, *args) -> None:
    fil = threading.Thread(target=travail, args=args, daemon=True)
    ETAT["fond"] = [f for f in ETAT["fond"] if f.is_alive()] + [fil]
    fil.start()


# ================================================================ sillages préparés d'avance (0.25)
def _prep_vide() -> dict:
    return {"en_cours": False, "faits": 0, "total": 0, "refaits": 0, "erreurs": 0, "derniere_erreur": "",
            "debut": None, "fin": None, "par": ""}


def _tout_preparer(forcer: bool = False, manquants: bool = False, par: str = "bouton") -> int:
    """Met toutes les personnes de carnet dans la file (seulement celles sans sillage avec `manquants`) ; les sillages
    des personnes sorties de carnet sont retirés (seulement si carnet a répondu). Rend le nombre mis en file."""
    try:
        gens = {i for i, f in _personnes(frais=True).items() if f.get("carnet")}
    except Exception as exc:                       # Immich muet : on réessaiera
        log.warning("Préparation des sillages impossible : %s", exc)
        ETAT["prep"].update(derniere_erreur=str(exc)[:200])
        return 0
    if not (ETAT.get("carnet") or {}).get("erreur") and ETAT["cfg"].jeton:
        ETAT["base"].oublier_sillages(gens)
    if manquants:
        gens -= set(ETAT["base"].sillages_prets())
    return _demander(sorted(gens), forcer, par)


def _demander(personnes: list[str], forcer: bool = False, par: str = "") -> int:
    """Une seule file de préparation : pas de doublon, un seul fil qui la vide, une personne à la fois."""
    with VERROU:
        file_ = ETAT["file_sillages"]
        dans = {p for p, _ in file_}
        nouveaux = [p for p in personnes if p not in dans]
        file_.extend((p, forcer) for p in nouveaux)
        prep = ETAT["prep"]
        if not prep["en_cours"]:
            ETAT["prep"] = prep = {**_prep_vide(), "en_cours": True, "debut": base_maintenant(), "par": par}
            lancer = True
        else:
            lancer = False
        prep["total"] += len(nouveaux)
    if lancer:
        _en_fond(_vider_la_file)
    return len(nouveaux)


def base_maintenant() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _vider_la_file() -> None:
    while True:
        with VERROU:
            if not ETAT["file_sillages"]:
                ETAT["prep"].update(en_cours=False, fin=base_maintenant())
                return
            personne, forcer = ETAT["file_sillages"].popleft()
        prep = ETAT["prep"]
        try:
            with maison.TACHES.tour(TACHE_SILLAGES):
                fiche = _personnes().get(personne)
                if fiche and fiche.get("carnet"):
                    _, refait = _preparer_sillage(personne, fiche, forcer=forcer)
                    prep["refaits"] += int(refait)
        except Exception as exc:                   # l'ancien sillage reste ; la nuit suivante réessaie
            log.warning("Sillage non préparé : %s", exc)
            prep["erreurs"] += 1
            prep["derniere_erreur"] = str(exc)[:200]
            ETAT["base"].erreur_sillage(personne, str(exc))
        prep["faits"] += 1
        time.sleep(PAUSE_SILLAGES)


def _etat_sillages() -> dict:
    """Pour Réglages : combien de personnes de carnet ont leur sillage prêt, et la préparation en cours ou dernière."""
    prets = ETAT["base"].sillages_prets()
    try:
        carnet = {i for i, f in _personnes().items() if f.get("carnet")}
    except Exception:
        carnet = set(prets)
    dates = sorted(v["le"] for k, v in prets.items() if k in carnet)
    return {"prets": len(set(prets) & carnet), "carnet": len(carnet),
            "en_erreur": sum(1 for k, v in prets.items() if k in carnet and v["erreur"]),
            "plus_recent": dates[-1] if dates else None, "preparation": dict(ETAT["prep"])}


@app.get("/api/sillages")
def sillages():
    return _etat_sillages()


@app.post("/api/sillages/preparer")
def sillages_preparer():
    """Bouton de Réglages : tous les sillages de carnet refaits, en fond (refusé si une préparation tourne déjà)."""
    if ETAT["prep"]["en_cours"]:
        raise HTTPException(409, "Une préparation est déjà en cours.")
    if not _tout_preparer(True, False, "bouton") and ETAT["prep"]["derniere_erreur"]:
        raise HTTPException(503, ETAT["prep"]["derniere_erreur"])
    _noter("preparation", "Préparation de tous les sillages lancée.", None, None)
    return {"ok": True}


def _rafraichir_tout() -> None:
    """La mise à jour de la nuit : les noms d'albums et les personnes sont relus, chaque frise refaite."""
    ETAT["albums"].clear()
    ETAT["toutes"] = None
    _effacer_avis_traites()
    _envoyer_propositions()                      # 0.22 : propositions restées en attente (carnet muet)
    ETAT["base"].effacer_propositions(GARDE_TRAITES)
    ETAT["arbre"] = None
    _preparer([i["jeton"] for i in ETAT["base"].invitations()])
    ETAT["nuit"] = datetime.now().isoformat(timespec="seconds")
    # 0.25 : chaque sillage vérifié ; 0.25.1 : le mardi (choix du propriétaire), tous refaits (un album renommé ne change
    # pas l'empreinte)
    tout_refait = datetime.now().weekday() == JOUR_REFECTION
    _tout_preparer(tout_refait, False, "nuit")
    _noter("nuit", "Mise à jour de la nuit : les frises des chambres sont refaites et les sillages vérifiés"
                   + (" (tous refaits, c'est mardi)." if tout_refait else "."), "automatique")


TACHE_NUIT = "frises-de-nuit"              # 0.18 : nom de la boucle de nuit dans /health (taches)
TACHE_SILLAGES = "preparation-sillages"    # 0.25 : préparation d'un sillage d'une personne de carnet
PAUSE_SILLAGES = 0.3                       # 0.25 : secondes entre deux personnes (Immich respire)
JOUR_REFECTION = 1                         # 0.25.1 : la nuit du mardi (lundi 0), tous les sillages sont refaits
TACHE_PREPARATION = "preparation-frises"   # 0.18 : préparation d'une frise d'invitation (à la demande)


def _prochaine(heure: int, maintenant: datetime) -> datetime:
    cible = maintenant.replace(hour=heure, minute=0, second=0, microsecond=0)
    return cible if cible > maintenant else cible + timedelta(days=1)


async def _chaque_nuit() -> None:
    while True:
        maintenant = datetime.now()
        await asyncio.sleep((_prochaine(ETAT["cfg"].heure_frises, maintenant) - maintenant).total_seconds())
        try:
            async with maison.TACHES.tour_async(TACHE_NUIT):   # 0.18 : un tour de la boucle de nuit
                await asyncio.to_thread(_rafraichir_tout)
        except Exception as exc:
            log.warning("Mise à jour de nuit des frises : %s", exc)


def _oublier(jetons: list[str]) -> None:
    """Une correction ou un changement d'hôtes : ces frises sont refaites tout de suite (en fond)."""
    if not jetons:
        return
    ETAT["base"].oublier_frises(jetons)
    for j in jetons:
        ETAT["invites"].pop(j, None)
    _en_fond(_preparer, jetons)


def _invitation(jeton: str) -> dict:
    """La frise de l'invitation : en mémoire, sinon dans la base ; calculée sur place seulement si elle n'est pas encore prête."""
    if not ETAT["base"].invite(jeton):
        ETAT["invites"].pop(jeton, None)
        raise HTTPException(404, "Cette invitation n'existe pas ou a expiré.")
    if jeton in ETAT["invites"]:
        return ETAT["invites"][jeton]
    garde_ = ETAT["base"].frise(jeton)
    if garde_:
        return _en_memoire(jeton, garde_[0])
    vue = _preparer_un(jeton, refaire=False)
    if not vue:
        raise HTTPException(404, "Cette invitation n'existe pas ou a expiré.")
    return vue


# ================================================================ réglages, sauvegarde et restauration (0.16)

def _tous_reglages() -> dict:
    """Les réglages d'usage : ceux du fichier reglages.json, et les hôtes de la maison (0.7, gardés dans la base)."""
    return {**ETAT["reglages"].tout(), "hotes": ETAT["base"].reglage("hotes", [])}


def _hotes_valides(valeur) -> list[dict]:
    """Les hôtes demandés (identifiants de personnes d'Immich), avec leur nom ; refuse un mauvais type ou un inconnu."""
    if not isinstance(valeur, list):
        raise HTTPException(400, "Hôtes : une liste d'identifiants de personnes est attendue.")
    voulus = [str(i.get("id") if isinstance(i, dict) else i) for i in valeur][:6]
    connues = _personnes()
    if any(i not in connues for i in voulus):
        raise HTTPException(422, "Personne inconnue d'Immich.")
    return [{"id": i, "nom": connues[i]["name"].strip()} for i in dict.fromkeys(voulus)]


def _changer(valeurs: dict) -> tuple[dict, dict]:
    """Change des réglages (écran, restauration ou annulation) et en tire les effets sans redémarrer. Rend (réglages d'avant,
    réglages d'après), lus sous le même verrou : le Journal n'écrit jamais un « avant » que quelqu'un d'autre a changé.
    Tout est vérifié AVANT d'écrire : une valeur refusée (maison.ValeurRefusee, avec son champ) ou un hôte inconnu
    (HTTPException) ne laisse rien de changé."""
    with _VERROU_REGLAGES:
        avant = _tous_reglages()
        hotes = _hotes_valides(valeurs["hotes"]) if "hotes" in valeurs else None
        autres = {k: v for k, v in valeurs.items() if k in REGLAGES}
        if "cache_mo" in autres and (isinstance(autres["cache_mo"], bool) or not isinstance(autres["cache_mo"], (int, str))
                                     or not str(autres["cache_mo"]).strip().isdigit()):
            raise maison.ValeurRefusee("cache_mo", "un nombre entier de Mo, 0 ou plus, est attendu")
        for k in ("tag_estimee", "tag_non_datee"):
            if k in autres and not isinstance(autres[k], str):
                raise maison.ValeurRefusee(k, "un texte est attendu")
        try:
            ETAT["reglages"].changer(autres)
        except maison.ValeurRefusee:
            raise
        except (TypeError, ValueError) as exc:
            raise maison.ValeurRefusee(next(iter(autres), "reglage"), str(exc)) from exc
        if hotes is not None:
            ETAT["base"].poser_reglage("hotes", hotes)
        apres = _tous_reglages()
    changes = [k for k in apres if apres[k] != avant.get(k)]
    if "cache_mo" in changes:
        ETAT["cache"].regler(apres["cache_mo"])
    if {"tag_estimee", "tag_non_datee"} & set(changes):
        ETAT["reperes"] = None                       # les tags sont relus au prochain chemin
    if set(changes) - {"cache_mo"}:
        _oublier([i["jeton"] for i in ETAT["base"].invitations()])   # les frises des chambres sont refaites
    if {"mots", "dossiers_muets", "tag_estimee", "tag_non_datee"} & set(changes):
        _en_fond(_tout_preparer, False, False, "reglages")          # 0.25 : les sillages préparés suivent, en fond
    return avant, apres


def _vue_reglages() -> dict:
    """Ce que l'API rend (aucun secret : Sillage n'en a pas dans ses réglages) : les valeurs, leurs libellés, les aides."""
    return {"reglages": {**ETAT["reglages"].vue(), "hotes": ETAT["base"].reglage("hotes", [])},
            "noms": REGLAGES_LIBELLES, "champs": REGLAGES_CHAMPS}


def _refus(exc: "maison.ValeurRefusee") -> JSONResponse:
    return JSONResponse({"detail": f"Valeur refusée : {exc}.", "champ": exc.champ}, status_code=400)


@app.get("/api/reglages")
def reglages():
    """Les réglages d'usage de Sillage (0.7 : les hôtes ; 0.16 : mots, dossiers muets, vignettes, tags de Chambre noire).
    0.31 : forme commune {reglages, noms, champs}. Permis en lecture seule : ce sont les réglages de l'appli (charte § 8)."""
    return _vue_reglages()


@app.put("/api/reglages")
def regler(corps=Body(...)):
    if not isinstance(corps, dict):
        raise HTTPException(400, "Réglages attendus sous la forme {clé: valeur}.")
    try:
        avant, apres = _changer(corps)
    except maison.ValeurRefusee as exc:
        return _refus(exc)
    _noter_reglages(avant, apres)
    for k in [k for k in apres if apres[k] != avant.get(k)]:
        log.info("Réglage « %s » changé dans Réglages.", k)
    return _vue_reglages()


@app.get("/externe/sauvegarde")
def sauvegarde(request: Request):
    """0.16 : les réglages d'usage, collectés chaque nuit par l'Anneau. Jeton commun seulement ; aucun : porte fermée.
    Jamais de variable, de chemin ni de secret : rien que les réglages et la version."""
    _porte_commune(request)
    return maison.sauvegarde(APPLI, __version__, _tous_reglages(), exclus=EXCLUS)


def _porte_commune(request: Request) -> None:
    """Les adresses /externe/ : jeton commun seulement ; aucun jeton posé : porte fermée (404)."""
    acceptes = maison.jetons()
    if not acceptes:
        raise HTTPException(404, "Adresse fermée : MAISON_JETON n'est pas posé.")
    if not maison.jeton_valide(maison.jeton_propose(request.headers), acceptes):
        raise HTTPException(401, "Jeton refusé.")


def _chez_l_anneau(le: str = "") -> dict:
    """Une demande de sauvegarde à l'Anneau ; une panne devient un message clair (503), un manque un 404."""
    try:
        r = maison.lire_sauvegarde(APPLI, le, lire=ETAT.get("lire_sauvegarde"))
    except Exception as exc:                         # noqa: BLE001 — l'Anneau ne doit rien casser ici
        if getattr(exc, "code", None) == 404:
            raise HTTPException(404, "L'Anneau n'a pas de sauvegarde de Sillage" + (f" du {le}." if le else "."))
        raise HTTPException(503, f"L'Anneau ne répond pas ({exc.__class__.__name__}) : réessaie plus tard.")
    if not isinstance(r, dict):
        raise HTTPException(503, "L'Anneau a répondu quelque chose d'illisible.")
    return r


@app.get("/api/restaurer")
def restaurer_voir(le: str = ""):
    """Sans « le » : les dates des sauvegardes gardées par l'Anneau. Avec : ce qui changerait (actuel → sauvegardé)."""
    if not le:
        dates = [d for d in (_chez_l_anneau().get("dates") or []) if isinstance(d, str)]
        if not dates:
            raise HTTPException(404, "L'Anneau n'a encore aucune sauvegarde de Sillage.")
        return {"dates": dates}
    if not JOUR.match(le):
        raise HTTPException(400, "Date attendue sous la forme AAAA-MM-JJ.")
    s = _chez_l_anneau(le)
    return {"le": s.get("le", le), "version": s.get("version", ""),
            "differences": maison.differences(_tous_reglages(), s.get("reglages") or {}, EXCLUS)}


@app.post("/api/restaurer")
def restaurer(corps: dict = Body(...)):
    """Applique les réglages d'une sauvegarde qui diffèrent de l'actuel (réglages seulement : rien n'est écrit ailleurs).
    Chaque réglage est appliqué seul : un qui n'a plus le bon type (ancienne version) est ignoré, les autres passent."""
    le = str((corps or {}).get("le", "")).strip()
    if not JOUR.match(le):
        raise HTTPException(400, "Date attendue sous la forme AAAA-MM-JJ.")
    s = _chez_l_anneau(le)
    avant: dict = {}
    apres: dict = {}
    appliques, ignores = [], []
    for d in maison.differences(_tous_reglages(), s.get("reglages") or {}, EXCLUS):
        try:
            d_avant, d_apres = _changer({d["cle"]: d["sauve"]})
        except (maison.ValeurRefusee, HTTPException):
            ignores.append(d["cle"])
            continue
        avant.setdefault(d["cle"], d_avant.get(d["cle"]))
        apres[d["cle"]] = d_apres.get(d["cle"])
        appliques.append(d["cle"])
    log.warning("Réglages restaurés depuis la sauvegarde du %s : %s.", le, ", ".join(appliques) or "rien à changer")
    if appliques:
        _noter_reglages(avant, apres, f"Réglages restaurés depuis la sauvegarde du {historique.date_courte(le)}", "restauration")
    return {"le": le, "appliques": appliques, "ignores": ignores, **_vue_reglages()}


@app.get("/api/chambres")
def chambres():
    """0.6 : les pages préparées par Home Assistant, pour l'onglet « Chambres » du propriétaire (lecture seule)."""
    sortie, pretes = [], ETAT["base"].preparees()
    for i in ETAT["base"].invitations():
        fin = (datetime.fromisoformat(i["expire"]).date() - timedelta(days=1)).isoformat()
        sortie.append({"chambre": i["chambre"], "jeton": i["jeton"], "du": i["du"], "au": fin,
                       "noms": [p["nom"] for p in i["personnes"]],
                       "introuvables": [p["nom"] for p in i["personnes"] if not p.get("id")],
                       "prete_le": pretes.get(i["jeton"], "")})
    return {"chambres": sortie, "heure_nuit": ETAT["cfg"].heure_frises}


def _annee(inv: dict, asset: str) -> int | None:
    """0.17 : l'année que l'invité voit pour cette photo ; None : pas encore datée."""
    d = inv.get("_dates", {}).get(asset)
    return int(d[:4]) if d else None


def _vue_invite(jeton: str, inv: dict) -> dict:
    """Ce qui part vers l'invité : la frise sans les clés « _ », chaque photo nommée par son identifiant opaque."""
    def chemin_(c: dict) -> dict:
        return {**c, "chapitres": [{**ch, "etapes": [{**e, "phare": _opaque(jeton, e["phare"]), "annee": _annee(inv, e["phare"])}
                                                      for e in ch["etapes"]]} for ch in c["chapitres"]]}
    vue = {k: v for k, v in inv.items() if not k.startswith("_")}
    vue["commun"] = chemin_(vue["commun"]) if vue.get("commun") else vue.get("commun")
    vue["chacun"] = [chemin_(c) for c in vue.get("chacun") or []]
    vue["aidez"] = [{"id": _opaque(jeton, a)} for a in inv.get("_aidez", [])]
    # 0.26 : « Du nouveau depuis votre dernier séjour » : étapes de sa frise, photos ajoutées depuis la fin du séjour
    # précédent (rien sans séjour précédent) ; photos et étapes de sa vue seulement
    depuis = (ETAT["base"].invite(jeton) or {}).get("depuis") or ""
    vue["nouveautes"] = None
    if depuis and inv.get("_ajouts"):
        etapes = [e for c in ([inv["commun"]] if inv.get("commun") else []) + list(inv.get("chacun") or [])
                  for ch in c["chapitres"] for e in ch["etapes"]]
        album = inv.get("_photos_etapes", {})
        n = _nouveautes(etapes, inv["_ajouts"], depuis, photos_de=lambda e: album.get(e["phare"]) or [e["phare"]])
        vue["nouveautes"] = {"depuis": depuis, "autres_photos": n["autres_photos"], "autres_etapes": n["autres_etapes"],
                             "etapes": [{"cle": e["cle"], "nom": e["nom"], "debut": e["debut"], "photos": e["photos"],
                                         "nouvelle": e["nouvelle"], "retrouvee": e["retrouvee"],
                                         "phare": _opaque(jeton, e["phare"])} for e in n["etapes"]]}
    return vue


def _etat_avis(jeton: str) -> dict:
    """0.17 : ce que l'invité voit de ses avis : « signalé » (en attente), « regardée » (écarté par le propriétaire depuis moins
    de 30 jours : la date reste), rien sinon ; et le nombre de ses avis acceptés ou corrigés (le merci)."""
    limite = datetime.now().astimezone() - timedelta(days=REGARDEE_JOURS)
    etats: dict[str, dict] = {}
    redatees = 0
    for a in ETAT["base"].signalements_de(jeton):            # du plus ancien au plus récent : le dernier décide
        cle = _opaque(jeton, a["asset"])
        if a["traite_le"] is None:
            etats[cle] = {"etat": "signale", "annee": a["annee"], "environ": a["environ"], "mot": a["mot"]}
            continue
        redatees += a["issue"] in ("acceptee", "corrigee")
        if etats.get(cle, {}).get("etat") == "signale":
            continue
        if a["issue"] == "ecartee" and quand_tz(a["traite_le"]) > limite:
            etats[cle] = {"etat": "regardee"}
        else:
            etats.pop(cle, None)
    return {"signalements": etats, "photos_redatees": redatees}


@app.get("/api/invite/{jeton}")
def invitation(jeton: str):
    return {**_vue_invite(jeton, _invitation(jeton)), **_etat_avis(jeton)}


def _mot(brut) -> str:
    """Le mot libre d'un avis, en texte brut : une ligne, sans caractère de commande ; 120 caractères au plus."""
    if brut is None:
        return ""
    if not isinstance(brut, str):
        raise HTTPException(422, "Le souvenir doit être un texte.")
    texte = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in brut)
    texte = " ".join(texte.split())
    if len(texte) > MOT_MAX:
        raise HTTPException(422, f"Le souvenir est trop long ({MOT_MAX} caractères au plus).")
    return texte


@app.post("/api/invite/{jeton}/signalement/{photo}")
def signaler(jeton: str, photo: str, corps: dict = Body(...)):
    """0.17 : l'invité propose une année pour une photo de sa vue (ou de « Aidez-moi à dater »). Renvoyer remplace son
    avis ; 100 avis en attente par invitation au plus. Rien n'est écrit dans Immich : Millésime lit l'avis."""
    inv = _invitation(jeton)                                  # expirée : 404
    asset = _asset(inv, photo)
    if not asset:
        raise HTTPException(404, "Photo inconnue de cette invitation.")
    annee = corps.get("annee") if isinstance(corps, dict) else None
    if isinstance(annee, str) and annee.strip().isdigit():
        annee = int(annee.strip())
    if isinstance(annee, bool) or not isinstance(annee, int) or not 1900 <= annee <= date.today().year:
        raise HTTPException(422, f"Une année entre 1900 et {date.today().year} est attendue.")
    personnes = (ETAT["base"].invite(jeton) or {}).get("personnes", [])
    ligne = ETAT["base"].signaler(jeton, asset, annee, bool(corps.get("environ")), _mot(corps.get("mot")),
                                  inv.get("_dates", {}).get(asset), [p["nom"].split()[0] for p in personnes if p["nom"].split()],
                                  [p["id"] for p in personnes if p.get("id")], LIMITE_AVIS)
    if ligne is None:
        raise HTTPException(429, TROP)
    _noter("avis", f"Un invité propose {'vers ' if corps.get('environ') else ''}{annee} pour une photo.", "externe", None)
    return {"message": MERCI, "photo": photo, **_etat_avis(jeton)}


@app.delete("/api/invite/{jeton}/signalement/{photo}")
def changer_d_avis(jeton: str, photo: str):
    """0.17 : l'invité retire son avis tant qu'il n'est pas traité."""
    inv = _invitation(jeton)
    asset = _asset(inv, photo)
    if not asset:
        raise HTTPException(404, "Photo inconnue de cette invitation.")
    retires = ETAT["base"].retirer_signalement(jeton, asset)
    if retires:
        _noter("avis", "Un invité a retiré son avis sur la date d'une photo.", "externe", None)
    return {"retires": retires, "photo": photo, **_etat_avis(jeton)}


@app.get("/api/invite/{jeton}/album/{photo}")
def album_invite(jeton: str, photo: str):
    """0.12 : l'album d'une photo phare, pour l'invité — seulement les photos de l'album où l'un des invités est
    reconnu (l'album peut contenir d'autres gens, d'autres moments). 0.17 : photos nommées par leur identifiant opaque."""
    inv = _invitation(jeton)
    asset = _asset(inv, photo)
    if not asset or asset not in inv["_phares"]:
        raise HTTPException(404, "Photo inconnue de cette invitation.")
    photo = asset
    # 0.12.1 : Immich ne dit pas qui est sur les photos d'un album : on croise avec les photos où un invité est reconnu.
    # Pas d'album, ou rien de commun : les photos de l'étape elle-même (celles que le compteur « 2 photos » annonce).
    a = ETAT["immich"].album_complet(photo)
    etape = list(dict.fromkeys(inv["_photos_etapes"].get(photo, []))) or [photo]
    dans_album = [p["id"] for p in (a or {}).get("photos", []) if not p["video"] and p["id"] in inv["_photos_gens"]]
    ids = list(dict.fromkeys(dans_album + [i for i in etape if i not in dans_album])) if dans_album else etape
    inv["_album"].update(ids)
    return {"nom": a["nom"] if a and dans_album else "", "total": len(ids),
            "photos": [{"id": _opaque(jeton, i), "video": False, "annee": _annee(inv, i)} for i in ids]}


@app.get("/api/invite/{jeton}/vignette/{photo}")
def vignette_invite(jeton: str, photo: str, petite: bool = False):
    """Seules les photos phares du chemin de l'invitation sont servies (0.12 : et celles de leurs albums déjà ouverts ;
    0.17 : et celles de « Aidez-moi à dater »). 0.17 : adresse par identifiant opaque, plus par identifiant Immich."""
    inv = _invitation(jeton)
    asset = _asset(inv, photo)
    if not asset or (asset not in inv["_phares"] and asset not in inv["_album"] and asset not in inv["_aidez_vus"]):
        raise HTTPException(404, "Photo inconnue de cette invitation.")
    return _vignette(asset, "thumbnail" if petite else "preview")


# ================================================================ avis des invités, pour Millésime (0.17)

def _effacer_avis_traites() -> None:
    """Les avis traités depuis plus de 90 jours sont effacés (au démarrage et chaque nuit)."""
    n = ETAT["base"].effacer_traites(GARDE_TRAITES)
    if n:
        log.info("%s avis d'invités traités depuis plus de %s jours effacés.", n, GARDE_TRAITES)


@app.get("/externe/signalements")
def signalements(request: Request):
    """Contrat 1 avec Millésime : les avis des invités pas encore traités, avec l'identifiant Immich de la photo
    (il ne sort que par ici, derrière le jeton commun) et les prénoms de l'invitation."""
    _porte_commune(request)
    return {"contrat": 1, "signalements": [
        {"id": a["id"], "asset": a["asset"], "annee": a["annee"], "environ": a["environ"], "mot": a["mot"],
         "date_affichee": a["date_affichee"], "invites": a["invites"], "le": a["le"]}
        for a in ETAT["base"].signalements_en_attente()]}


@app.post("/externe/signalements/traite")
def signalement_traite(request: Request, corps: dict = Body(...)):
    """Contrat 1 : Millésime a traité une photo. Ferme tous ses avis en attente (toutes invitations) ; rejouable
    (la deuxième fois : 0 fermé). 0.19 : plus de récit à marquer « à revoir » (« Raconter » retiré)."""
    _porte_commune(request)
    asset = str((corps or {}).get("asset") or "") if isinstance(corps, dict) else ""
    issue = (corps or {}).get("issue") if isinstance(corps, dict) else None
    if not UUID.match(asset):
        raise HTTPException(422, "« asset » : un identifiant de photo d'Immich est attendu.")
    if issue not in ISSUES:
        raise HTTPException(422, "« issue » : acceptee, corrigee ou ecartee.")
    fermes, _personnes = ETAT["base"].traiter(asset, issue)
    if fermes:
        quoi = {"acceptee": "retenu", "corrigee": "corrigé", "ecartee": "écarté"}.get(issue, issue)
        nombre = "un avis d'invité" if fermes == 1 else f"{fermes} avis d'invités"
        _noter("avis", f"Chambre noire a traité {nombre} sur une photo ({quoi}).", "externe", "chambre-noire")
    return {"fermes": fermes}


# ================================================================ étapes d'une personne, pour la Gazette (0.20)

@app.get("/externe/personnes/{immich_id}/etapes")
def etapes_de(immich_id: str, request: Request):
    """Contrat 1 avec la Gazette (fiche complète d'une personne) : les étapes nommées du chemin de cette personne,
    mêmes règles que le chemin (photos visibles seulement, corrections du propriétaire comprises, étapes masquées et sans nom
    écartées), les plus fournies d'abord, 60 au plus. Personne inconnue de Sillage : liste vide (pas d'erreur)."""
    _porte_commune(request)
    fiche = _personnes().get(immich_id) if UUID.match(immich_id) else None
    if not fiche:
        return {"contrat": 1, "etapes": []}
    toutes = [e for ch in _calcul_du_chemin(immich_id, fiche)["chapitres"] for e in ch["etapes"]
              if e["nom"].strip() and not e["masquee"] and (not e.get("sejour") or e["nom_choisi"])]
    toutes.sort(key=lambda e: (-e["nombre"], e["debut"]))
    return {"contrat": 1, "etapes": [{"nom": e["nom"], "annee": int(e["debut"][:4]), "photos": e["nombre"]}
                                     for e in toutes[:ETAPES_MAX]]}


# ================================================================ arbre de famille (0.22)

def _carnet_appel(methode: str, chemin: str, **kw) -> httpx.Response:
    cfg = ETAT["cfg"]
    with httpx.Client(timeout=15, transport=ETAT.get("carnet_transport")) as client:
        return client.request(methode, cfg.carnet_url + chemin, headers={"Authorization": f"Bearer {cfg.jeton}"}, **kw)


def _arbre_carnet() -> dict:
    """L'arbre complet tenu par carnet (contrat 1), gardé dix minutes. carnet absent ou muet : 503 (l'écran le dit)."""
    garde_ = ETAT.get("arbre")
    if garde_ and time.monotonic() - garde_[0] < MEMOIRE:
        return garde_[1]
    if not ETAT["cfg"].jeton:
        raise HTTPException(503, "Sillage n'a pas le jeton commun : l'arbre vient de carnet.")
    try:
        r = _carnet_appel("GET", "/sillage/arbre")
        if r.status_code in (401, 404):
            raise HTTPException(503, "carnet refuse le jeton commun, ou n'a pas encore l'arbre (carnet 3.6).")
        r.raise_for_status()
        g = r.json()
        if g.get("contrat") != 1 or not isinstance(g.get("personnes"), list) or not isinstance(g.get("liens"), list):
            raise ValueError("forme inattendue")
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Arbre de carnet illisible : %s", exc.__class__.__name__)
        raise HTTPException(503, "carnet ne répond pas : l'arbre n'est pas disponible pour l'instant.")
    ETAT["arbre"] = (time.monotonic(), g)
    return g


def _vignette_personne(immich: str) -> Response:
    """Le visage d'une personne d'Immich (portrait), gardé sur disque comme les vignettes."""
    cle = f"personne-{immich}"
    garde_ = ETAT["cache"].lire(cle)
    if garde_:
        return _image(*garde_)
    contenu, sorte = ETAT["immich"].image(f"/people/{immich}/thumbnail", "la lecture d'un portrait")
    ETAT["cache"].garder(cle, contenu, sorte)
    return _image(contenu, sorte)


@app.get("/api/arbre/{personne}")
def arbre_de(personne: str, request: Request):
    """L'arbre relié à cette personne (identifiant Immich), pour le propriétaire. Sans lien dans Treemich : pas d'arbre."""
    g = _arbre_carnet()
    depart = next((p["id"] for p in g["personnes"] if p.get("immich") == personne), None)
    if not depart or not A.a_des_liens(g, depart):
        return {"arbre": None}
    ids = A.relies(g, [depart])
    rangs = A.generations(ids, g["liens"], depart)
    try:
        connues = _personnes()
    except ErreurImmich:
        connues = {}
    gens = []
    for p in g["personnes"]:
        if p["id"] not in ids:
            continue
        immich = p.get("immich") if p.get("immich") and UUID.match(p["immich"]) else None
        if immich:
            ETAT["visages_arbre"].add(immich)
        gens.append({"id": p["id"], "nom": p.get("nom") or "", "genre": p.get("genre") or "",
                     "naissance": p.get("naissance") or "", "deces": p.get("deces") or "", "decede": bool(p.get("decede")),
                     "generation": rangs.get(p["id"], 0), "visage": immich, "sillage": immich if immich in connues else None,
                     "carnet_uid": p.get("carnet_uid"), "masque_invites": bool(p.get("masque_invites"))})
    hote = request.headers.get("host", "")
    return {"arbre": {"depart": depart, "personnes": gens,
                      "liens": [l for l in g["liens"] if l["de"] in ids and l["vers"] in ids],
                      "carnet": ANNUAIRE.adresse("Carnet", prive=maison.est_prive(hote)),
                      "treemich": ANNUAIRE.adresse("Treemich", prive=maison.est_prive(hote))}}


@app.get("/api/arbre/vignette/{immich}")
def arbre_vignette(immich: str):
    """Le visage d'une personne d'un arbre déjà ouvert (Sillage n'ouvre pas tous les portraits d'Immich)."""
    if not UUID.match(immich) or immich not in ETAT["visages_arbre"]:
        raise HTTPException(404, "Personne inconnue de cet arbre.")
    return _vignette_personne(immich)


def _arbre_op(jeton: str, tid: str) -> str:
    return _opaque(jeton, "arbre|" + tid)


def _arbre_invitation(jeton: str) -> tuple[dict, dict, list[str]]:
    """L'invitation, l'arbre de carnet et les personnes de l'arbre qui sont les invités (dans l'ordre de l'invitation)."""
    inv = ETAT["base"].invite(jeton)
    if not inv:
        raise HTTPException(404, "Cette invitation n'existe pas ou a expiré.")
    g = _arbre_carnet()
    par_immich = {p["immich"]: p["id"] for p in g["personnes"] if p.get("immich")}
    departs = [par_immich[x["id"]] for x in inv["personnes"] if x.get("id") in par_immich]
    return inv, g, [d for d in departs if A.a_des_liens(g, d)]


@app.get("/api/invite/{jeton}/arbre")
def arbre_invite(jeton: str):
    """L'arbre des invités d'une chambre : un seul arbre, les invités mis en avant. Masquage décidé ici (voir app/arbre.py) ;
    ni identifiant de Treemich, ni de carnet, ni d'Immich."""
    inv, g, departs = _arbre_invitation(jeton)
    if not departs:
        return {"arbre": None}
    ids = A.relies(g, departs)
    rangs = A.generations(ids, g["liens"], departs[0])
    aujourd_hui = date.today()
    ops, visages, gens = {}, {}, []
    for p in g["personnes"]:
        if p["id"] not in ids:
            continue
        op = _arbre_op(jeton, p["id"])
        ops[op] = p["id"]
        st = "masque" if p.get("masque_invites") else A.statut(p, aujourd_hui)
        immich = p.get("immich") if p.get("immich") and UUID.match(p["immich"]) else None
        sortie = {"id": op, "generation": rangs.get(p["id"], 0), "statut": st, "nom": "", "genre": "",
                  "naissance": "", "deces": "", "decede": False, "visage": False,
                  "invite": p["id"] in departs}
        if st != "masque":
            sortie["genre"] = p.get("genre") or ""
        if st == "decede":
            sortie.update(nom=p.get("nom") or "", naissance=p.get("naissance") or "", deces=p.get("deces") or "",
                          decede=True, visage=bool(immich))
        elif st == "vivant":
            a = A.annee(p.get("naissance"))
            sortie.update(nom=p.get("nom") or "", naissance=str(a) if a else "", visage=bool(immich))
        elif st in ("mineur", "inconnu"):
            sortie["nom"] = p.get("nom") or ""         # 0.26.6 (le propriétaire) : nom de famille aussi ; ni visage ni date
        if sortie["visage"]:
            visages[op] = immich
        gens.append(sortie)
    liens = [{**{k: v for k, v in l.items() if k not in ("de", "vers")},
              "de": _arbre_op(jeton, l["de"]), "vers": _arbre_op(jeton, l["vers"])}
             for l in g["liens"] if l["de"] in ids and l["vers"] in ids]
    ETAT["arbres_invites"][jeton] = {"ops": ops, "visages": visages}
    noms = {x["id"]: x["nom"] for x in inv["personnes"] if x.get("id")}
    par_tid = {p["id"]: p.get("immich") for p in g["personnes"]}
    invites = [{"id": _arbre_op(jeton, d), "prenom": A.prenom(noms.get(par_tid.get(d), ""))} for d in departs]
    return {"arbre": {"depart": _arbre_op(jeton, departs[0]), "invites": invites, "personnes": gens, "liens": liens},
            "propositions_restantes": max(0, PROPOSITIONS_MAX - ETAT["base"].propositions_de(jeton))}


@app.get("/api/invite/{jeton}/arbre/vignette/{op}")
def arbre_invite_vignette(jeton: str, op: str):
    if not ETAT["base"].invite(jeton):
        raise HTTPException(404, "Cette invitation n'existe pas ou a expiré.")
    immich = ETAT["arbres_invites"].get(jeton, {}).get("visages", {}).get(op) if OPAQUE.match(op or "") else None
    if not immich:
        raise HTTPException(404, "Personne inconnue de cet arbre.")
    return _vignette_personne(immich)


TYPES_PROPOSITION = {"date": ("naissance", "deces", "mariage"), "nom": ("prenom", "nom"), "lien": (), "personne": ()}
LIENS_PROPOSITION = ("parent", "enfant", "conjoint", "frere_soeur", "autre")
DATE_PROPOSEE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


def _texte_libre(brut, longueur: int, quoi: str) -> str:
    if brut is None:
        return ""
    if not isinstance(brut, str):
        raise HTTPException(422, f"{quoi} : un texte est attendu.")
    texte = " ".join("".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in brut).split())
    if len(texte) > longueur:
        raise HTTPException(422, f"{quoi} : trop long ({longueur} caractères au plus).")
    return texte


@app.post("/api/invite/{jeton}/arbre/proposition")
def arbre_proposition(jeton: str, corps: dict = Body(...)):
    """Un invité propose une correction sur l'arbre (date, nom, lien ou personne manquante). Gardée ici, envoyée à carnet
    (« À traiter ») ; rien n'est écrit ailleurs. 20 propositions par invitation au plus."""
    inv, g, departs = _arbre_invitation(jeton)
    carte = ETAT["arbres_invites"].get(jeton, {}).get("ops", {})
    if not isinstance(corps, dict):
        raise HTTPException(422, "Proposition illisible.")
    tid = carte.get(str(corps.get("personne") or ""))
    if not tid:
        raise HTTPException(404, "Personne inconnue de cet arbre : rouvrez l'arbre.")
    type_ = corps.get("type")
    if type_ not in TYPES_PROPOSITION:
        raise HTTPException(422, "Type de proposition inconnu.")
    champ = str(corps.get("champ") or "")
    valeur = _texte_libre(corps.get("valeur"), 80, "La valeur")
    mot = _texte_libre(corps.get("mot"), ARBRE_MOT_MAX, "Le mot")
    lien = str(corps.get("lien") or "")
    if TYPES_PROPOSITION[type_] and champ not in TYPES_PROPOSITION[type_]:
        raise HTTPException(422, "Champ inconnu.")
    if type_ == "date" and valeur and not DATE_PROPOSEE.match(valeur):
        raise HTTPException(422, "Une date AAAA, AAAA-MM ou AAAA-MM-JJ est attendue.")
    if type_ == "nom" and not valeur:
        raise HTTPException(422, "Écrivez le nom tel qu'il devrait être.")
    if type_ == "lien" and lien not in LIENS_PROPOSITION:
        raise HTTPException(422, "Lien inconnu.")
    if type_ in ("lien", "personne") and not (mot or valeur):
        raise HTTPException(422, "Dites en quelques mots ce qui manque.")
    autre = carte.get(str(corps.get("autre") or "")) if corps.get("autre") else None
    noms = {p["id"]: p.get("nom") or "" for p in g["personnes"]}
    fin = (datetime.fromisoformat(inv["expire"]).date() - timedelta(days=1)).isoformat()
    envoi = {"id": secrets.token_urlsafe(12), "personne": tid, "nom": noms.get(tid, ""), "type": type_,
             "champ": champ if TYPES_PROPOSITION[type_] else "", "valeur": valeur, "autre": autre,
             "autre_nom": noms.get(autre, "") if autre else "", "lien": lien if type_ == "lien" else "", "mot": mot,
             "invites": [A.prenom(x["nom"]) for x in inv["personnes"] if A.prenom(x.get("nom") or "")],
             "sejour": {"du": inv.get("du") or "", "au": fin}}
    if not ETAT["base"].proposer(jeton, envoi, PROPOSITIONS_MAX):
        raise HTTPException(429, TROP)
    _envoyer_propositions()
    return {"message": MERCI, "propositions_restantes": max(0, PROPOSITIONS_MAX - ETAT["base"].propositions_de(jeton))}


def _envoyer_propositions() -> int:
    """Envoie à carnet les propositions en attente (POST /sillage/propositions, jeton commun). carnet muet : elles
    restent et repartent à la prochaine proposition ou la nuit. Refusée par carnet (400) : marquée, plus renvoyée."""
    if not ETAT["cfg"].jeton:
        return 0
    try:
        exiger_ecriture("carnet")        # lecture seule : les propositions restent gardées ici, rien ne part vers carnet
    except LectureSeule:
        return 0
    envoyees = 0
    for p in ETAT["base"].propositions_a_envoyer():
        try:
            r = _carnet_appel("POST", "/sillage/propositions", json=p["corps"])
        except httpx.HTTPError as exc:
            log.warning("Proposition non envoyée à carnet : %s", exc.__class__.__name__)
            break
        if r.status_code == 200:
            ETAT["base"].proposition_envoyee(p["id"])
            envoyees += 1
            _noter("proposition", "Une proposition d'un invité sur l'arbre est envoyée à carnet.", None, "carnet")
        elif r.status_code == 400:
            log.warning("Proposition refusée par carnet : %s", r.text[:200])
            ETAT["base"].proposition_envoyee(p["id"], "refusee")
        else:
            break
    return envoyees


# ================================================================ images (derrière la session)

def _vignette(photo: str, taille: str) -> Response:
    """0.10 : la vignette d'une photo, gardée sur disque après la première lecture dans Immich."""
    cle = f"{photo}-{taille}"
    garde_ = ETAT["cache"].lire(cle)
    if garde_:
        return _image(*garde_)
    contenu, sorte = ETAT["immich"].image(f"/assets/{photo}/thumbnail", "la lecture d'une image", size=taille)
    ETAT["cache"].garder(cle, contenu, sorte)
    return _image(contenu, sorte)


def _image(contenu: bytes, sorte: str) -> Response:
    return Response(contenu, media_type=sorte, headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/portrait/{personne}")
def portrait(personne: str):
    if personne not in _personnes():
        raise HTTPException(404, "Personne inconnue de Sillage.")
    return _image(*ETAT["immich"].image(f"/people/{personne}/thumbnail", "la lecture d'un portrait"))


@app.get("/api/vignette/{photo}")
def vignette(photo: str, grande: bool = False):
    """Seules les photos d'un chemin déjà calculé sont servies : Sillage n'ouvre pas tout Immich."""
    if not UUID.match(photo) or photo not in ETAT["connues"]:
        raise HTTPException(404, "Photo inconnue de Sillage.")
    return _vignette(photo, "preview" if grande else "thumbnail")


@app.get("/api/album/{photo}")
def album(photo: str):
    """0.12 : toutes les photos de l'album qui contient cette photo du chemin ; elles deviennent lisibles par Sillage."""
    if not UUID.match(photo) or photo not in ETAT["connues"]:
        raise HTTPException(404, "Photo inconnue de Sillage.")
    a = ETAT["immich"].album_complet(photo)
    if not a:
        return {"nom": "", "photos": [], "total": 0}
    ETAT["connues"].update({p["id"]: ETAT["connues"].get(p["id"]) or p["checksum"] for p in a["photos"]})
    return {"nom": a["nom"], "total": a["total"], "photos": [{"id": p["id"], "video": p["video"]} for p in a["photos"]]}


@app.get("/api/video/{photo}")
def video(photo: str, request: Request):
    """0.10 : la lecture d'une vidéo du chemin, pour le propriétaire (pas pour les invités)."""
    if not UUID.match(photo) or photo not in ETAT["connues"]:
        raise HTTPException(404, "Vidéo inconnue de Sillage.")
    entetes = {"range": request.headers["range"]} if request.headers.get("range") else {}
    r = ETAT["immich"].flux(f"/assets/{photo}/video/playback", "la lecture d'une vidéo", entetes)
    garder = {k: r.headers[k] for k in ("content-type", "content-length", "content-range", "accept-ranges") if k in r.headers}
    return StreamingResponse(r.iter_bytes(65536), status_code=r.status_code, headers=garder, background=BackgroundTask(r.close))


# ================================================================ services

# ================================================================ fiches « Connexion » (0.21.0, contrat 3, socle 0.11.0)
# GET /api/maison/services et POST /api/maison/services/{id}/verifier (session ou ANNEAU_CLE) : écran commun
# $lib/services/Services.svelte, et fiche « État » de l'Anneau. Essais légers, une lecture courte chacun, rien d'écrit :
# Immich rend sa version, carnet la liste des fiches liées, Immich la liste de ses tags (scans de Millésime),
# Chambre noire son tag des scans non datés. Sillage ne fait que lire : aucun geste.

def _pluriel(n: int, un: str, plusieurs: str) -> str:
    return f"{n} {un if n <= 1 else plusieurs}"


def _essai_immich():
    detail = f"Répond, version {ETAT['immich'].version()}."
    garde_ = ETAT.get("personnes")          # le nombre de personnes déjà lu (aucune lecture de plus pour l'essai)
    if garde_:
        detail += f" {_pluriel(len(garde_[1]), 'personne nommée', 'personnes nommées')}."
    return True, detail


def _essai_carnet():
    fiches, erreur = _de_carnet()
    if erreur:
        return False, erreur
    return True, f"Répond. {_pluriel(len(fiches), 'fiche liée', 'fiches liées')} à une personne d'Immich."


def _essai_chambre_noire():
    """Une réponse de Chambre noire dès que le jeton commun est posé (même si le tag est réglé ici : c'est la liaison qu'on
    éprouve), puis une lecture : la liste des tags d'Immich. Sans jeton commun, Chambre noire n'est pas interrogée et la
    phrase le dit. Les nombres de scans sont ceux du dernier calcul du chemin. (Millésime, fondu dans Chambre noire le
    18/12/2026, n'a plus de fiche à part.)"""
    tag_cn, raison = _tag_de_chambre_noire()                    # sans jeton commun : ("", "") sans rien demander
    if raison:
        return False, raison
    interrogee = bool(ETAT["cfg"].jeton)
    debut = "Répond." if interrogee else "Chambre noire n'est pas interrogée (pas de jeton commun) ; tags lus dans Immich."
    tags = [t.get("value") or "" for t in ETAT["immich"].etiquettes()]
    tag_estimee = str(_reglage("tag_estimee") or "").strip().rstrip("/")
    etat = ETAT.get("reperes_etat") or {}
    reglee = str(_reglage("tag_non_datee") or "").strip()
    tag_non_datee = reglee or tag_cn
    if tag_non_datee and tag_non_datee not in tags:
        d_ou = "réglé ici" if reglee else "donné par Chambre noire"
        return False, f"Le tag des scans non datés {d_ou} est introuvable dans Immich."
    if etat.get("lu"):
        return True, (f"{debut} {_pluriel(etat['estimees'], 'scan daté', 'scans datés')} par estimation, dits « vers … » ; "
                      f"{etat['non_datees']} en attente de date, hors du chemin.")
    n = sum(1 for v in tags if tag_estimee and calcul.estimation(v, tag_estimee))
    return True, f"{debut} Tags lisibles : {_pluriel(n, 'tag', 'tags')} d'estimation dans Immich."


SERVICES = maison.Services(APPLI)
SERVICES.ajouter(
    "immich", "Immich",
    lit="Sillage lit dans Immich les personnes, leurs photos, le nom des albums et les vignettes.",
    ecrit="Il n'y écrit rien : sa clé peut être limitée à la lecture.",
    regle=lambda: bool(ETAT["cfg"].immich_url and ETAT["cfg"].immich_cle),
    reglage="SILLAGE_IMMICH_URL et SILLAGE_IMMICH_CLE", essai=_essai_immich)
SERVICES.ajouter(
    "carnet", "carnet", genre="maison", cible="carnet",
    lit="Sillage lit dans carnet la liste des fiches liées à Immich (nom, groupes). Pas réglé ou sans réponse : "
        "la liste d'ouverture est celle des personnes nommées d'Immich.",
    ecrit="Il n'y écrit rien.",
    regle=lambda: bool(ETAT["cfg"].jeton), reglage="MAISON_JETON (jeton commun de la maison)", essai=_essai_carnet)
SERVICES.ajouter(
    "chambre-noire", "Chambre noire", genre="maison", cible="chambre-noire",
    lit="Sillage lit dans Immich les tags que Chambre noire pose sur les scans : le début des tags d'estimation et le tag "
        "complet des scans non datés (vide : celui que Chambre noire donne). La clé d'API doit pouvoir lire les tags. Pas "
        "réglé : les scans sont pris avec la date qu'ils portent dans Immich.",
    ecrit="Rien n'est écrit.",
    regle=lambda: bool(_reglage("tag_estimee") or _reglage("tag_non_datee") or ETAT["cfg"].jeton),
    reglage="MAISON_JETON (tag de Chambre noire), ou les deux tags ci-dessous", essai=_essai_chambre_noire,
    reglages_lien=REGLAGES_LIEN["chambre-noire"])
def _essai_registre():
    """0.28 : Sillage n'appelle pas Registre ; l'essai lit la dernière annonce reçue."""
    dernier = ETAT["base"].reglage("registre_dernier_appel")
    if not dernier:
        return False, "Rien reçu de Registre pour l'instant."
    return True, f"Dernière annonce de Registre le {dernier[:16].replace('T', ' à ')}."


SERVICES.ajouter(
    "registre", "Registre", genre="maison", cible="registre",
    lit="Chaque séjour annoncé par Registre (un lit : chambre, dates, invités, état ; PUT /registre/sejours/{id}, "
        "jeton commun MAISON_JETON). La page d'invitation de chaque chambre en est tirée.",
    ecrit="Rien chez Registre : la réponse à chaque annonce porte le chemin de la page de la chambre, que Registre "
          "donne à Home Assistant.",
    regle=lambda: bool(maison.jetons()), reglage="MAISON_JETON (jeton commun de la maison)", essai=_essai_registre,
    attente=lambda: None if ETAT["base"].reglage("registre_dernier_appel") else "La première annonce de séjour de Registre.")
# Monté APRÈS la garde : le dernier middleware ajouté passe en premier.
maison.monter_services(app, SERVICES, lambda r: "sessions" in ETAT and ETAT["sessions"].connecte(r.cookies))


@app.middleware("http")
async def _meme_origine_des_fiches(request: Request, appel):
    """« Vérifier » d'une fiche (POST /api/maison/services/{id}/verifier) passe par la route du socle, montée avant la
    garde : le contrôle de même origine est refait ici. L'Anneau appelle depuis son serveur, sans en-tête de navigateur."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith(maison.CHEMIN_SERVICES + "/"):
        try:
            _origine_permise(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return await appel(request)


# ================================================================ « À traiter » (contrat 4, socle 0.17)

def _sans_naissance() -> list[dict] | None:
    """Les personnes de carnet sans date de naissance dans Immich (de quoi calculer leur âge ; la date se met dans Immich).
    Seules comptent les personnes de carnet : les autres personnes nommées d'Immich ne sont rien que le propriétaire ait à décider.
    carnet muet : le dernier compte lu est gardé (pas de saut) ; jamais lu : rien. Sans carnet relié (pas de jeton commun ou
    aucune fiche liée) : None, il n'y a pas de tuile. Immich muet : le dernier compte aussi, sans faire tomber le calcul."""
    try:
        liste = list(_personnes().values())
    except (ErreurImmich, httpx.HTTPError) as exc:
        log.warning("À traiter : personnes illisibles (%s)", maison.message_erreur(exc))
        return ETAT.get("sans_naissance_dernier")
    etat = ETAT.get("carnet") or {}
    if not etat.get("regle"):
        return None
    if etat.get("erreur"):
        return ETAT.get("sans_naissance_dernier")
    if not etat.get("fiches"):
        return None
    lues = sorted(({"id": p["id"], "nom": p["name"].strip()} for p in liste
                   if p.get("carnet") and not calcul.jour(p.get("birthDate"))), key=lambda p: calcul._plat(p["nom"]))
    ETAT["sans_naissance_dernier"] = lues
    return lues


def _tuiles_a_traiter() -> list[dict]:
    """Ce qui attend une décision du propriétaire, et rien d'autre : le dossier de données qui refuse l'écriture (jamais
    acceptable) et les personnes de carnet sans date de naissance (leur âge ne se calcule pas ; elle se règle dans Immich).
    Ne sont pas publiés : les avis d'invités (traités dans Chambre noire), les compteurs qui informent sans rien attendre."""
    tuiles = []
    sans = _sans_naissance()
    if sans is not None:
        tuiles.append({"id": "sans-naissance", "nom": "Sans date de naissance", "nombre": len(sans)})
    if not ETAT.get("donnees_ecriture", True):
        tuiles.append({"id": ID_TUILE_DONNEES, "nom": "Dossier de données", "nombre": 1})
    return tuiles


@app.get("/api/a-traiter")
def a_traiter_detail():
    """Le détail de la tuile « Sans date de naissance » pour l'écran : les noms (l'Anneau n'en lit que le nombre)."""
    return {"sans_naissance": _sans_naissance() or [], "donnees_ecriture": bool(ETAT.get("donnees_ecriture", True))}


A_TRAITER = maison.monter_a_traiter(app, _tuiles_a_traiter, lambda r: "sessions" in ETAT and ETAT["sessions"].connecte(r.cookies),
                                    lien="#/a-traiter")


@app.middleware("http")
async def _oublier_a_traiter(request: Request, appel):
    """Tout geste d'écriture peut changer l'« À traiter » : la lecture suivante recalcule."""
    reponse = await appel(request)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and reponse.status_code < 400:
        A_TRAITER.oublier()
    return reponse


# Le Journal commun (routes du socle) : AVANT la route qui sert l'interface (adresse fourre-tout), APRÈS la garde.
historique.monter(app, lambda r: "sessions" in ETAT and ETAT["sessions"].connecte(r.cookies), exiger_ecriture)


# ================================================================ interface

PREFIXES_MACHINE = ("api", "ha", "externe")   # socle 0.12.5 : adresses lues par des programmes, jamais la page d'accueil


@app.get("/{chemin:path}")
def interface(chemin: str):
    # socle 0.12.5 : une adresse de programme inconnue répond 404 en JSON. Avant, elle recevait index.html en 200 :
    # l'écran n'arrivait pas à lire le JSON et restait sur « Lecture… » (audit du 12/12/2026).
    if chemin.split("/", 1)[0] in PREFIXES_MACHINE:
        raise HTTPException(404, "Adresse inconnue.")
    statique = ETAT["cfg"].static
    fichier = (statique / chemin).resolve() if chemin else None
    if fichier and fichier.is_file() and statique.resolve() in fichier.parents:
        return FileResponse(fichier)
    index = statique / "index.html"
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "Interface non compilée."}, status_code=404)
