"""Le chemin d'une personne : ses photos rangées en étapes, les étapes en chapitres d'âge.

Une étape est un groupe de photos proches en dates (moins de deux jours entre deux photos qui se
suivent). Elle porte le nom de l'album de sa photo phare, à défaut celui de son dossier, à défaut
sa date. Rien ici ne parle à Immich : les fonctions reçoivent ce qui a été lu.

0.14 : les scans que Millésime a datés par estimation (`estimees` : photo → (année, marge)) forment une étape
par année, dite « vers 1975 » ; les scans pas encore datés (`non_datees`) restent hors du chemin, comptés.
Une date de fin (`personne["fin"]`, décès) arrête le chemin : ce qui est daté après est compté à part.

0.32 : les photos prises pendant un séjour de la personne (`sejours`, annoncés par Registre) forment une étape par séjour,
de l'arrivée au départ inclus (jours de Paris). Cette étape est un temps fort, sauf si elle en a été retirée à la main
(marque « hors_temps_forts » sous la clé « sejour:<id> ») ; les autres photos gardent le regroupement habituel."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")            # les dates d'un séjour sont des jours de Paris
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")
ECART = timedelta(days=2)
MEME_NOM = timedelta(days=60)   # 0.9 : deux étapes du même nom à moins de deux mois d'écart n'en font qu'une
MOTS = ("mariage", "noces", "bapteme", "communion", "anniversaire", "diplome", "remise", "naissance",
        "noel", "vacances", "voyage", "fete")
# Une date en tête de nom de dossier : « 2004 », « 2004-04 », « 2004-04-01 », « 20040401 », « 01-04-2004 ».
# Seulement une vraie date : « 50 ans de mariage » garde son nombre.
_MOIS, _JOUR = r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])"
_DATE_EN_TETE = re.compile(rf"^(?:(?:19|20)\d{{2}}(?:[-._/]{_MOIS}(?:[-._/]{_JOUR})?)?|(?:19|20)\d{{6}}|{_JOUR}[-._/]{_MOIS}[-._/](?:19|20)\d{{2}})(?=$|[\s_\-–—])")


def sans_date_en_tete(nom: str) -> str:
    """Retire la ou les dates qui ouvrent le nom (« 2004-04-01 - 2004-04-03 Voyage » → « Voyage »)."""
    nom = nom.strip()
    for _ in range(2):
        court = _DATE_EN_TETE.sub("", nom, count=1)
        if court == nom:
            break
        nom = re.sub(r"^(?:[\s_\-–—]+|au\s+|et\s+)+", "", court)
    return nom.strip(" -_–—")


def _plat(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")


def visible(photo: dict) -> bool:
    """Ce qui est à la corbeille, archivé, masqué ou verrouillé dans Immich n'est pas montré."""
    return (not photo.get("isTrashed") and not photo.get("isArchived")
            and photo.get("visibility") in (None, "timeline"))


def date_de(photo: dict) -> datetime | None:
    brut = photo.get("localDateTime") or photo.get("fileCreatedAt") or ""
    try:
        return datetime.fromisoformat(brut.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def quand_paris(photo: dict) -> datetime | None:
    """Le moment de la prise de vue en heure de Paris (sans fuseau) : `fileCreatedAt` (instant UTC d'Immich) converti,
    sinon `localDateTime` pris tel quel comme heure de Paris.
    0.32 : quand `localDateTime` (heure du mur, que le « Z » d'Immich ne qualifie pas) dit la même heure que
    `fileCreatedAt` en UTC, la photo n'avait pas de fuseau : c'est déjà l'heure de Paris, elle n'est pas décalée."""
    def lire(cle: str) -> datetime | None:
        try:
            return datetime.fromisoformat(str(photo.get(cle) or "").replace("Z", "+00:00"))
        except ValueError:
            return None
    local, instant = lire("localDateTime"), lire("fileCreatedAt")
    local = local.replace(tzinfo=None) if local else None
    if instant is None or instant.tzinfo is None:
        return local
    if local == instant.astimezone(timezone.utc).replace(tzinfo=None):
        return local
    return instant.astimezone(PARIS).replace(tzinfo=None)


def nom_de_sejour(arrivee: str) -> str:
    """Le nom proposé d'une étape de séjour (« Séjour de juin 2026 », mois de l'arrivée). Aucun nom de lieu ici : le dépôt
    est public."""
    d = date.fromisoformat(arrivee)
    mois = MOIS[d.month - 1]
    return f"Séjour {'d’' if mois[0] in 'ao' else 'de '}{mois} {d.year}"


def jour(texte: str | None) -> date | None:
    try:
        return date.fromisoformat((texte or "")[:10])
    except ValueError:
        return None


def age(naissance: date, le: date) -> int:
    return le.year - naissance.year - ((le.month, le.day) < (naissance.month, naissance.day))


MUETS = ("dcim", "camera", "camera roll", "pellicule", "photos", "images", "pictures", "upload", "library", "import",
         "mobilebackup", "whatsapp images", "screenshots", "captures", "divers", "vrac", "nouveau dossier", "new folder")


def nom_du_dossier(photo: dict, muets: tuple[str, ...] = ()) -> str:
    """Le nom du dossier qui porte la photo, sans sa date de tête ; vide s'il ne dit rien
    (une date seule, un nom d'appareil, un dossier fourre-tout)."""
    morceaux = (photo.get("originalPath") or "").replace("\\", "/").split("/")
    if len(morceaux) < 2:
        return ""
    brut = morceaux[-2].strip()
    nom = sans_date_en_tete(brut)
    sourds = {_plat(m) for m in MUETS + tuple(muets)}
    if re.fullmatch(r"\d{3}[A-Za-z_]{3,8}", brut) or _plat(brut) in sourds or _plat(nom) in sourds or _LOT.search(_plat(nom)):   # « 100APPLE », « DCIM », lot de scans
        return ""
    return nom if re.search(r"[^\W\d_]{3}", nom) else ""


# 0.10 : un nom de lot de numérisation dit comment la photo est arrivée, pas ce qu'elle montre
_LOT = re.compile(r"\b(numerisation|numerise(?:e|es|s)?|scans?|scannee?s?)\b")


def nom_d_album(nom: str, muets: tuple[str, ...] = ()) -> str:
    """0.10 : le nom d'un album comme nom d'étape, sans l'année en tête (« 2007 - Soirée » → « Soirée ») ;
    vide pour un lot de numérisation (« 1998 Numérisation … ») ou un nom qui ne dit rien."""
    court = sans_date_en_tete(nom or "")
    sourds = {_plat(m) for m in MUETS + tuple(muets)}
    if _LOT.search(_plat(court)) or _plat(court) in sourds:
        return ""
    return court if re.search(r"[^\W\d_]{3}", court) else ""


def _taille_du_visage(photo: dict, personne: str) -> float:
    plus_grand = 0.0
    for p in photo.get("people") or []:
        if p.get("id") != personne:
            continue
        for v in p.get("faces") or []:
            surface = (v.get("imageWidth") or 0) * (v.get("imageHeight") or 0)
            if surface:
                plus_grand = max(plus_grand, abs((v["boundingBoxX2"] - v["boundingBoxX1"])
                                                 * (v["boundingBoxY2"] - v["boundingBoxY1"])) / surface)
    return plus_grand


def photo_phare(groupe: list[dict], personne: str) -> dict:
    """Le plus grand visage de la personne dans le groupe ; une image plutôt qu'une vidéo."""
    return max(groupe, key=lambda p: (p.get("type") != "VIDEO", _taille_du_visage(p, personne), bool(p.get("isFavorite"))))


def grouper(photos: Iterable[tuple[datetime, dict]]) -> list[list[tuple[datetime, dict]]]:
    groupes: list[list[tuple[datetime, dict]]] = []
    for quand, photo in sorted(photos, key=lambda x: x[0]):
        if groupes and quand - groupes[-1][-1][0] <= ECART:
            groupes[-1].append((quand, photo))
        else:
            groupes.append([(quand, photo)])
    return groupes


def majuscule(nom: str) -> str:
    """La première lettre en majuscule, le reste tel qu'il est écrit (« noël chez mamie » → « Noël chez mamie »)."""
    nom = nom.strip()
    return nom[:1].upper() + nom[1:]


def _plus_frequent(noms: list[str]) -> str:
    noms = [n for n in noms if n]
    return max(noms, key=lambda n: (noms.count(n), -noms.index(n))) if noms else ""


def _au_mois(e: dict) -> bool:
    """Une étape de scans datés au mois ou à l'année : toutes ses photos tombent le 1er du mois."""
    return all(date_de(p) and date_de(p).day == 1 for p in e["groupe"])


def estimation(valeur: str, debut: str) -> tuple[int, int] | None:
    """0.14 : l'année et la marge d'un tag de Millésime (« Date estimée/1975 ±3 » → (1975, 3)) ; None sinon."""
    if not debut or not valeur.startswith(debut + "/"):
        return None
    m = re.fullmatch(r"\s*((?:18|19|20)\d{2})\s*(?:±\s*(\d{1,2}))?\s*", valeur[len(debut) + 1:])
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def regrouper(etapes: list[dict], personne: str) -> list[dict]:
    """0.9 : moins d'étapes, plus parlantes.
    - Les étapes du même nom proposé (album, dossier) à moins de deux mois d'écart n'en font qu'une, même si
      d'autres étapes passent entre elles : « Apéro » toutes les semaines devient une étape, avec le nombre de fois.
    - Les scans sans nom datés au 1er du mois se réunissent par année (« 1998 »).
    0.32 : deux étapes séparées par une étape de séjour ne sont jamais réunies.
    Le nom proposé décide, pas le nom donné à la main ni le masquage (posés sur une seule photo de l'étape) :
    l'étape réunie prend le nom donné, la photo phare choisie et le masquage de n'importe laquelle de ses parties."""
    reunies: list[dict] = []
    dernier: dict[str, dict] = {}
    for e in sorted(etapes, key=lambda x: x["debut"]):
        if e.get("sejour"):                                # 0.32 : rien ne se réunit par-dessus un séjour
            dernier.clear()
        if e.get("vers") is not None or e.get("sejour"):   # 0.14, 0.32 : étape par année ou par séjour, rien à réunir
            reunies.append(e)
            continue
        if e["propose"]:
            cle = "nom:" + _plat(e["propose"])
            proche = dernier.get(cle)
            if proche and e["debut"] - proche["fin"] > MEME_NOM:
                proche = None
        elif _au_mois(e):
            cle = f"annee:{e['debut'].year}"
            proche = dernier.get(cle)
        else:
            reunies.append(e)
            continue
        if proche is None:
            e = {**e, "parties": [e]}
            if cle.startswith("annee:"):
                e["quand"] = str(e["debut"].year)
            reunies.append(e)
            dernier[cle] = e
            continue
        proche["parties"].append(e)
        proche["fin"] = max(proche["fin"], e["fin"])
        proche["groupe"] = proche["groupe"] + e["groupe"]
    for e in reunies:
        parties = e.pop("parties", None)
        if not parties or len(parties) == 1:
            continue
        e["fois"] = len(parties) if not e.get("quand") else 1
        e["titre"] = next((x["titre"] for x in parties if x["titre"]), "")
        e["masquee"] = any(x["masquee"] for x in parties)
        choisie = next((x["phare"] for x in parties if x["phare_choisie"]), None)
        e["phare_choisie"] = choisie is not None
        e["phare"] = choisie or max(parties, key=lambda x: len(x["groupe"]))["phare"]
    return reunies


def calculer(personne: dict, photos: Iterable[dict], noms_d_albums: Callable[[list[str]], dict[str, str]],
             mots: tuple[str, ...] = (), marques: dict[str, dict[str, str]] | None = None,
             muets: tuple[str, ...] = (), decennies: bool = False,
             estimees: dict[str, tuple[int, int]] | None = None, non_datees: set[str] | frozenset = frozenset(),
             sejours: Iterable[dict] = ()) -> dict:
    """Le chemin complet. `decennies` : chapitres par décennie du calendrier (« Années 1990 ») au lieu de l'âge,
    pour le chemin commun de plusieurs personnes. `noms_d_albums` reçoit des identifiants de photos et rend, pour celles qui sont dans un
    album, le nom de cet album. `marques` : les corrections faites à la main, par empreinte de fichier.
    `estimees` / `non_datees` (0.14) : les scans datés par Millésime, et ceux qui attendent une date.
    `sejours` (0.32) : les séjours de la personne, {id, arrivee, depart} ; une photo ne va que dans un seul (le plus ancien
    quand deux se chevauchent), un séjour sans photo ne fait pas d'étape. Un scan à date estimée n'y entre jamais."""
    mots = tuple(_plat(m) for m in (mots or MOTS))
    marques = marques or {}
    marque = lambda p: marques.get(p.get("checksum") or "", {})
    naissance = jour(personne.get("birthDate"))
    fin = jour(personne.get("fin"))
    estimees = estimees or {}
    datees, vers, sans_date, avant, apres, scans, de_cote = [], {}, 0, 0, 0, 0, []
    sejours = sorted(sejours, key=lambda s: (s["arrivee"], s["id"]))
    en_sejour: dict[str, list[tuple[datetime, dict]]] = {}
    for p in photos:
        if not visible(p):
            continue
        m = marque(p)
        if "pas_elle" in m or "retiree" in m:
            de_cote.append({"id": p["id"], "sorte": "pas_elle" if "pas_elle" in m else "retiree", "video": p.get("type") == "VIDEO"})
            continue
        estimee = estimees.get(p["id"])
        if estimee is None and p["id"] in non_datees:     # scan qui attend sa date : hors du chemin, compté
            scans += 1
            continue
        quand = date_de(p)
        if quand is None:
            sans_date += 1
        elif naissance and quand.date() < naissance:
            avant += 1
        elif fin and quand.date() > fin:
            apres += 1
        elif estimee is not None:                         # 0.14 : une étape par année estimée
            vers.setdefault(estimee[0], []).append((quand, p, estimee[1]))
        else:
            ici = quand_paris(p) if sejours else None
            le = ici.date().isoformat() if ici else ""
            s = next((s for s in sejours if s["arrivee"] <= le <= s["depart"]), None)
            if s:
                en_sejour.setdefault(s["id"], []).append((ici, p))
            else:
                datees.append((quand, p))

    groupes = [(g, None) for g in grouper(datees)]
    for annee, liste in sorted(vers.items()):
        liste.sort(key=lambda x: x[0])
        groupes.append(([(q, p) for q, p, _ in liste], max(m for _, _, m in liste)))
    etapes = []
    for groupe, marge in groupes:
        du_groupe = [p for _, p in groupe]
        choisie = next((p for p in du_groupe if "phare" in marque(p)), None)
        etapes.append({"debut": groupe[0][0], "fin": groupe[-1][0], "phare": choisie or photo_phare(du_groupe, personne["id"]),
                       "phare_choisie": choisie is not None, "groupe": du_groupe,
                       "titre": next((marque(p)["titre"] for p in du_groupe if marque(p).get("titre")), ""),
                       "masquee": any("masquee" in marque(p) for p in du_groupe),
                       **({"vers": marge, "quand": f"vers {groupe[0][0].year}"} if marge is not None else {})})
    for s in sejours:
        groupe = sorted(en_sejour.get(s["id"], []), key=lambda x: x[0])
        if not groupe:
            continue
        du_groupe = [p for _, p in groupe]
        choisie = next((p for p in du_groupe if "phare" in marque(p)), None)
        etapes.append({"debut": groupe[0][0], "fin": groupe[-1][0], "phare": choisie or photo_phare(du_groupe, personne["id"]),
                       "phare_choisie": choisie is not None, "groupe": du_groupe,
                       "titre": next((marque(p)["titre"] for p in du_groupe if marque(p).get("titre")), ""),
                       "masquee": any("masquee" in marque(p) for p in du_groupe),
                       "sejour": s["id"], "nom_sejour": nom_de_sejour(s["arrivee"]),
                       "hors_temps_forts": "hors_temps_forts" in marques.get(f"sejour:{s['id']}", {})})
    # Le nom vient de l'album : celui de la photo phare, de la première et de la dernière, le plus fréquent des trois.
    temoins = {id(e): list(dict.fromkeys(p["id"] for p in (e["phare"], e["groupe"][0], e["groupe"][-1]))) for e in etapes}
    albums = noms_d_albums([i for e in etapes if not e["titre"] for i in temoins[id(e)]])

    for e in etapes:
        e["propose"] = e["nom_sejour"] if e.get("sejour") else majuscule(_plus_frequent([nom_d_album(albums.get(i, ""), muets) for i in temoins[id(e)]])
                                 or nom_du_dossier(e["phare"], muets))
    etapes = regrouper(etapes, personne["id"])

    chapitres: list[dict] = []
    masquees = 0
    for e in etapes:
        debut = e["debut"].date()
        nom = majuscule(e["titre"] or e["propose"])
        ans = age(naissance, debut) if naissance else None
        if decennies:
            cle, titre = f"annees-{debut.year // 10 * 10}", f"Années {debut.year // 10 * 10}"
        elif ans is None:
            cle, titre = str(debut.year), str(debut.year)
        else:
            dizaine = ans // 10 * 10
            cle, titre = f"age-{dizaine}", f"{dizaine} à {dizaine + 9} ans"
        if not chapitres or chapitres[-1]["cle"] != cle:
            chapitres.append({"cle": cle, "titre": titre, "etapes": []})
        masquees += e["masquee"]
        chapitres[-1]["etapes"].append({
            "cle": f"sejour-{e['sejour']}" if e.get("sejour") else f"vers-{e['debut'].year}" if e.get("vers") is not None else f"{e['debut']:%Y%m%d%H%M%S}", "nom": nom, "nom_choisi": bool(e["titre"]), "debut": debut.isoformat(),
            "fin": e["fin"].date().isoformat(), "quand": e.get("quand", ""), "fois": e.get("fois", 1), "age": ans, "vers": e.get("vers"), "nombre": len(e["groupe"]), "phare": e["phare"]["id"],
            "phare_choisie": e["phare_choisie"], "masquee": e["masquee"],
            "temps_fort": not e["hors_temps_forts"] if e.get("sejour")
                          else bool(nom) and (bool(e["titre"]) or any(m in _plat(nom) for m in mots)),
            **({"sejour": e["sejour"], "hors_temps_forts": e["hors_temps_forts"]} if e.get("sejour") else {}),
            "photos": [{"id": p["id"], "video": p.get("type") == "VIDEO"} for p in e["groupe"]]})
    return {
        "personne": {"id": personne["id"], "nom": personne.get("name") or "", "naissance": naissance.isoformat() if naissance else None,
                     "fin": fin.isoformat() if fin else None, "fin_source": personne.get("fin_source") if fin else None,
                     "decede": bool(personne.get("decede") or fin)},
        "chapitres": chapitres,
        "etapes": sum(len(c["etapes"]) for c in chapitres) - masquees, "masquees": masquees, "photos": len(datees) + sum(len(v) for v in vers.values()) + sum(len(v) for v in en_sejour.values()),
        "ecartees": {"avant_naissance": avant, "sans_date": sans_date, "apres_fin": apres, "scans_non_dates": scans},
        "de_cote": de_cote,
    }
