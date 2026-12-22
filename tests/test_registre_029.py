"""0.29 : séjours « repris » et « test » de Registre (aucun effet de bord), capacités de /health, photos d'un séjour
(GET /registre/sejours/{id}/photos) et miniatures relayées (GET /registre/photos/{asset_id}/miniature), avec un faux
Immich. Personnes et photos inventées."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import pytest

from app import main
from app.base import Base

from .faux_immich import CAMILLE, HUGO, IMAGE, ident, photo
from .test_api import monde  # noqa: F401  (fixture)

COMMUN = "jeton-commun-essai"
H = {"Authorization": f"Bearer {COMMUN}"}
CAM = {"nom": "Camille ROUSSEL", "personne_id": "p-cam", "immich_id": CAMILLE}
HUG = {"nom": "Hugo MARCHAND", "personne_id": "p-hugo", "immich_id": HUGO}
HUG_LIBRE = {"nom": "Hugo MARCHAND", "personne_id": "", "immich_id": ""}     # nom libre, comme un homonyme
CAM_SANS = {"nom": "Camille ROUSSEL", "personne_id": "p-cam", "immich_id": ""}   # carnet, mais pas d'immich_id


@pytest.fixture
def ouvert(monde, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    main.REFUS_MINIATURES.clear()
    return monde


def _annonce(client, rid, version, arrivee, depart, invites, etat="termine", chambre="ami", **plus):
    corps = {"id": rid, "version": version, "chambre": chambre, "arrivee": arrivee, "depart": depart, "etat": etat,
             "invites": invites, **plus}
    r = client.put(f"/registre/sejours/{rid}", headers=H, json=corps)
    assert r.status_code == 200, r.text
    return r.json()


def j(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def instant(nom, utc, **plus):
    """Une photo inventée prise à cet instant UTC (fileCreatedAt) à Paris, comme Immich : localDateTime est l'heure du mur."""
    local = datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone(main.calcul.PARIS)
    return photo(nom, f"{local:%Y-%m-%dT%H:%M:%S}", fileCreatedAt=utc, **plus)


# Séjour d'été (Paris = UTC+2) du 10 au 12 juin 2026, départ inclus
ETE = ("2026-06-10", "2026-06-12")


def _photos_ete(faux):
    faux.photos[CAMILLE] += [
        instant("veille", "2026-06-09T21:59:59.000Z"),      # 23:59:59 à Paris le 9 : dehors
        instant("arrivee", "2026-06-09T22:00:00.000Z"),     # 00:00:00 à Paris le 10 : dedans (borne incluse)
        instant("milieu", "2026-06-11T10:30:00.000Z", aussi=[HUGO]),
        instant("depart", "2026-06-12T21:59:59.000Z"),      # 23:59:59 à Paris le 12 : dedans (départ inclus)
        instant("lendemain", "2026-06-12T22:00:00.000Z"),   # 00:00:00 à Paris le 13 : dehors
        instant("video", "2026-06-11T08:00:00.000Z", type="VIDEO"),
        instant("corbeille", "2026-06-11T09:00:00.000Z", isTrashed=True),
        instant("archive", "2026-06-11T09:30:00.000Z", isArchived=True),
    ]
    faux.photos[HUGO] += [instant("milieu", "2026-06-11T10:30:00.000Z"), instant("hugo_seul", "2026-06-11T12:00:00.000Z")]


def _photos(client, rid="S", **params):
    r = client.get(f"/registre/sejours/{rid}/photos", headers=H, params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- capacités

def test_health_annonce_les_capacites(monde):
    client, _ = monde
    assert client.get("/health").json()["capacites"] == ["repris", "test"]


# ---------------------------------------------------------------- repris et test : aucun effet de bord

def test_repris_ne_cree_ni_page_ni_jeton_et_laisse_la_chambre(ouvert, monkeypatch):
    client, _ = ouvert
    base = main.ETAT["base"]
    en_cours = _annonce(client, "EC", 1, j(-1), j(2), [CAM], etat="en_cours")
    avant = base.invitations()
    appels = []
    monkeypatch.setattr(main, "_en_fond", lambda *a: appels.append(a))
    # un séjour repris, même chambre, qui chevauche le séjour en cours : la page ne bouge pas
    r = _annonce(client, "R1", 1, j(0), j(1), [HUG], etat="en_cours", repris=True)
    assert r == {"version_recue": 1}                                    # accusé sans chemin
    assert base.invitations() == avant and appels == []
    assert base.registre_sejour("R1")["repris"] is True and base.registre_sejour("R1")["version"] == 1
    # un repris dans une chambre sans page : toujours rien
    _annonce(client, "R2", 1, j(0), j(3), [CAM], etat="reserve", chambre="ado", repris=True)
    assert [i["chambre"] for i in base.invitations()] == ["ami"] and appels == []
    # il n'entre jamais dans la page quand un autre séjour de la chambre est annoncé
    suite = _annonce(client, "EC", 2, j(-1), j(2), [CAM], etat="en_cours")
    assert suite["chemin"] == en_cours["chemin"]
    inv = client.get(f"/api/invite/{suite['chemin'].rsplit('/', 1)[1]}").json()
    assert inv["invites"] == ["Camille ROUSSEL"]


def test_repris_passe_de_faux_a_vrai_sans_toucher_la_page(ouvert):
    client, _ = ouvert
    base = main.ETAT["base"]
    _annonce(client, "A", 1, j(0), j(2), [CAM], etat="en_cours")
    avant = base.invitations()
    r = _annonce(client, "A", 2, j(0), j(2), [CAM], etat="en_cours", repris=True)
    assert r == {"version_recue": 2} and base.invitations() == avant


def test_test_ne_cree_aucune_page_ni_jeton(ouvert, monkeypatch):
    client, _ = ouvert
    base = main.ETAT["base"]
    appels = []
    monkeypatch.setattr(main, "_en_fond", lambda *a: appels.append(a))
    r = _annonce(client, "T", 1, j(0), j(2), [CAM], etat="en_cours", test=True)
    assert r == {"version_recue": 1, "chemin": ""} and base.invitations() == [] and appels == []
    assert base.registre_sejour("T")["test"] is True
    assert base.registre_vivants("ami") == []                           # il ne fait jamais une page
    # test peut passer de vrai à faux (version + 1) : séjour normal, la page se fait
    r = _annonce(client, "T", 2, j(0), j(2), [CAM], etat="en_cours", test=False)
    assert r["chemin"].startswith("/invite/") and base.registre_sejour("T")["test"] is False


def test_rejouee_sans_effet_et_sans_chemin_pour_repris(ouvert):
    client, _ = ouvert
    base = main.ETAT["base"]
    _annonce(client, "R", 3, j(0), j(2), [CAM], etat="reserve", repris=True)
    r = _annonce(client, "R", 3, j(5), j(9), [HUG], etat="annule", repris=True)         # même version
    r2 = _annonce(client, "R", 2, j(5), j(9), [HUG], etat="annule", repris=True)        # plus ancienne
    assert r == r2 == {"version_recue": 3}
    s = base.registre_sejour("R")
    assert (s["arrivee"], s["etat"], s["invites"][0]["nom"]) == (j(0), "reserve", "Camille ROUSSEL")
    assert base.invitations() == []


def test_drapeaux_booleens_seulement(ouvert):
    client, _ = ouvert
    corps = {"id": "X", "version": 1, "chambre": "ami", "arrivee": j(0), "depart": j(1), "etat": "reserve", "invites": []}
    assert client.put("/registre/sejours/X", headers=H, json={**corps, "repris": "oui"}).status_code == 422
    assert client.put("/registre/sejours/X", headers=H, json={**corps, "test": 1}).status_code == 422
    assert main.ETAT["base"].registre_sejour("X") is None


def test_base_de_la_0_28_recoit_les_colonnes(tmp_path):
    chemin = tmp_path / "ancienne.db"
    c = sqlite3.connect(chemin)
    c.execute("CREATE TABLE registre_sejours (id TEXT PRIMARY KEY, version INTEGER NOT NULL, chambre TEXT NOT NULL, "
              "arrivee TEXT NOT NULL, depart TEXT NOT NULL, etat TEXT NOT NULL, invites TEXT NOT NULL DEFAULT '[]', "
              "recu_le TEXT NOT NULL)")
    c.execute("INSERT INTO registre_sejours VALUES ('V', 4, 'ami', '2026-01-01', '2026-01-02', 'termine', '[]', 'x')")
    c.commit()
    c.close()
    base = Base(chemin)
    v = base.registre_sejour("V")
    assert v["repris"] is False and v["test"] is False and v["version"] == 4


# ---------------------------------------------------------------- photos d'un séjour

def test_fenetre_de_dates_bornes_incluses_heure_de_paris(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM])
    r = _photos(client)
    assert [p["id"] for p in r["photos"]] == [ident("arrivee"), ident("milieu"), ident("depart")]
    assert [p["date"] for p in r["photos"]] == ["2026-06-10T00:00:00", "2026-06-11T12:30:00", "2026-06-12T23:59:59"]
    assert r["photos"][0]["miniature"] == f"/registre/photos/{ident('arrivee')}/miniature"
    assert all(p["personnes"] == ["Camille ROUSSEL"] for p in r["photos"][:1])
    # la recherche d'Immich est faite par personne et par dates (avec une marge, le tri exact est fait par Sillage)
    recherche = faux.recherches[-1]
    assert recherche["filter"]["personIds"] == {"all": [CAMILLE]}
    assert recherche["filter"]["takenAt"]["gte"] < "2026-06-09T22:00:00Z"
    assert recherche["filter"]["takenAt"]["lte"] > "2026-06-12T22:00:00Z"


def test_fuseau_d_hiver(ouvert):
    client, faux = ouvert
    faux.photos[CAMILLE] += [instant("h_veille", "2027-01-09T22:59:59.000Z"), instant("h_arrivee", "2027-01-09T23:00:00.000Z"),
                             instant("h_depart", "2027-01-11T22:59:59.000Z"), instant("h_lendemain", "2027-01-11T23:00:00.000Z")]
    _annonce(client, "S", 1, "2027-01-10", "2027-01-11", [CAM])      # Paris = UTC+1
    assert [p["id"] for p in _photos(client)["photos"]] == [ident("h_arrivee"), ident("h_depart")]


def test_photo_sans_instant_utc_prend_l_heure_locale_comme_heure_de_paris(ouvert):
    client, faux = ouvert
    faux.photos[CAMILLE] += [photo("locale", "2026-06-12T23:30:00"), photo("locale_apres", "2026-06-13T00:00:00")]
    _annonce(client, "S", 1, *ETE, [CAM])
    assert [p["id"] for p in _photos(client)["photos"]] == [ident("locale")]


def test_plusieurs_invites_noms_et_une_seule_fois(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM, HUG])
    par_id = {p["id"]: p for p in _photos(client)["photos"]}
    assert par_id[ident("milieu")]["personnes"] == ["Camille ROUSSEL", "Hugo MARCHAND"]     # une photo, deux personnes
    assert par_id[ident("hugo_seul")]["personnes"] == ["Hugo MARCHAND"]
    assert len(par_id) == 4 and ident("video") not in par_id


def test_limite_et_ordre(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM])
    assert [p["id"] for p in _photos(client, limite=2)["photos"]] == [ident("arrivee"), ident("milieu")]
    assert len(_photos(client)["photos"]) == 3
    assert client.get("/registre/sejours/S/photos?limite=0", headers=H).status_code == 422


def test_invite_sans_immich_id_aucune_photo_et_immich_pas_interroge(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM_SANS])
    assert _photos(client) == {"page": "", "photos": []}
    assert faux.demandes == []


def test_homonyme_en_nom_libre_n_obtient_rien(ouvert):
    client, faux = ouvert
    _photos_ete(faux)                                   # Immich connaît un « Hugo MARCHAND »
    _annonce(client, "S", 1, *ETE, [HUG_LIBRE])
    assert _photos(client)["photos"] == []
    assert faux.demandes == []                          # ni recherche par son nom, ni lecture d'Immich
    # avec un invité qui a un immich_id à côté, seul celui-ci compte
    _annonce(client, "S2", 1, *ETE, [HUG_LIBRE, CAM])
    assert {n for p in _photos(client, "S2")["photos"] for n in p["personnes"]} == {"Camille ROUSSEL"}


def test_immich_id_mal_forme_est_ignore(ouvert):
    client, faux = ouvert
    _annonce(client, "S", 1, *ETE, [{"nom": "X", "personne_id": "", "immich_id": "pas-un-uuid"}])
    assert _photos(client)["photos"] == [] and faux.demandes == []


def test_sejour_inconnu_404(ouvert):
    client, faux = ouvert
    assert client.get("/registre/sejours/INCONNU/photos", headers=H).status_code == 404
    assert faux.demandes == []


def test_page_seulement_si_c_est_celle_du_sejour(ouvert):
    client, _ = ouvert
    en_cours = _annonce(client, "EC", 1, j(-1), j(2), [CAM], etat="en_cours")
    _annonce(client, "R", 1, j(-1), j(2), [HUG], etat="en_cours", repris=True)
    assert _photos(client, "EC")["page"] == en_cours["chemin"] != ""
    assert _photos(client, "R")["page"] == ""            # un séjour repris n'a pas de page (celle de la chambre est à d'autres)
    _annonce(client, "FINI", 1, j(-30), j(-28), [CAM], etat="termine")
    assert _photos(client, "FINI")["page"] == ""


def test_photos_d_un_sejour_repris_et_d_un_sejour_test(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "R", 1, *ETE, [CAM], repris=True)
    _annonce(client, "T", 1, *ETE, [CAM], test=True)
    assert len(_photos(client, "R")["photos"]) == 3 and len(_photos(client, "T")["photos"]) == 3
    assert main.ETAT["base"].invitations() == []


# ---------------------------------------------------------------- miniature

def test_miniature_d_une_photo_du_sejour(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM])
    r = client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H)
    assert r.status_code == 200 and r.content == IMAGE and r.headers["content-type"].startswith("image/")
    n = sum(1 for m, c in faux.demandes if c.endswith("/thumbnail"))
    assert client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H).content == IMAGE
    assert sum(1 for m, c in faux.demandes if c.endswith("/thumbnail")) == n == 1       # le cache sert la seconde


def test_miniature_hors_de_tout_sejour_404(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    faux.photos[CAMILLE].append(instant("autre_jour", "2026-07-01T10:00:00.000Z"))
    faux.photos[HUGO].append(instant("hugo_juin", "2026-06-11T12:00:00.000Z"))
    _annonce(client, "S", 1, *ETE, [CAM])
    for nom in ("veille", "lendemain", "autre_jour", "video", "corbeille", "archive", "hugo_seul", "hugo_juin"):
        r = client.get(f"/registre/photos/{ident(nom)}/miniature", headers=H)
        assert r.status_code == 404, nom
    assert client.get("/registre/photos/inconnue/miniature", headers=H).status_code == 404
    assert client.get(f"/registre/photos/{ident('absente')}/miniature", headers=H).status_code == 404
    assert not any(c.endswith("/thumbnail") for _, c in faux.demandes)                 # aucun octet lu pour un refus


def test_miniature_sans_aucun_invite_immich_404_sans_toucher_immich(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM_SANS, HUG_LIBRE])
    assert client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H).status_code == 404
    assert faux.demandes == []


def test_miniature_d_un_sejour_repris_est_servie(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "R", 1, *ETE, [CAM], repris=True)
    assert client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H).status_code == 200


# ---------------------------------------------------------------- porte

def test_jeton_vide_porte_fermee(monde, monkeypatch):
    client, faux = monde
    monkeypatch.delenv("MAISON_JETON", raising=False)
    monkeypatch.delenv("MAISON_JETON_ANCIEN", raising=False)
    for adresse in ("/registre/sejours/S/photos", f"/registre/photos/{ident('milieu')}/miniature"):
        assert client.get(adresse).status_code == 404                                  # comme PUT /registre/sejours
        assert client.get(adresse, headers={"Authorization": "Bearer "}).status_code == 404
        assert client.get(adresse, headers=H).status_code == 404                       # même avec un jeton : fermée
    assert faux.demandes == []


def test_mauvais_jeton_401(ouvert):
    client, faux = ouvert
    for adresse in ("/registre/sejours/S/photos", f"/registre/photos/{ident('milieu')}/miniature"):
        assert client.get(adresse).status_code == 401
        assert client.get(adresse, headers={"Authorization": "Bearer faux"}).status_code == 401
    assert faux.demandes == []


# ---------------------------------------------------------------- revue d'Ultron (9 et 10)

def test_miniature_d_un_sejour_annule_est_refusee(ouvert):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM], etat="annule")
    assert client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H).status_code == 404
    assert faux.demandes == []                                   # aucun séjour possible : Immich n'est pas appelé
    assert _photos(client)["photos"] == []                       # et ses photos ne sont pas listées (elles seraient refusées)
    _annonce(client, "S2", 1, *ETE, [CAM], etat="termine")        # un séjour tenu, aux mêmes dates : la photo passe
    assert client.get(f"/registre/photos/{ident('milieu')}/miniature", headers=H).status_code == 200


def test_refus_gardes_dix_minutes_sans_relire_immich(ouvert, monkeypatch):
    client, faux = ouvert
    _photos_ete(faux)
    _annonce(client, "S", 1, *ETE, [CAM])
    adresse = f"/registre/photos/{ident('veille')}/miniature"
    assert client.get(adresse, headers=H).status_code == 404
    lectures = len(faux.demandes)
    assert lectures == 1
    assert client.get(adresse, headers=H).status_code == 404
    assert len(faux.demandes) == lectures                        # le refus vient de la mémoire
    # au bout de dix minutes, Immich est relu
    maintenant = main.time.monotonic()
    monkeypatch.setattr(main.time, "monotonic", lambda: maintenant + main.REFUS_DUREE_S + 1)
    assert client.get(adresse, headers=H).status_code == 404
    assert len(faux.demandes) == lectures + 1
    # une annonce de séjour efface les refus : la photo devient permise tout de suite
    _annonce(client, "L", 1, "2026-06-09", "2026-06-09", [CAM])
    assert client.get(adresse, headers=H).status_code == 200


def test_test_qui_change_refait_la_page_de_la_chambre(ouvert):
    client, _ = ouvert
    base = main.ETAT["base"]
    _annonce(client, "A", 1, j(-1), j(2), [CAM], etat="en_cours")
    r = _annonce(client, "B", 1, j(-1), j(2), [HUG], etat="en_cours")                 # couple : une page pour deux
    page = client.get(f"/api/invite/{r['chemin'].rsplit('/', 1)[1]}").json()
    assert page["invites"] == ["Camille ROUSSEL", "Hugo MARCHAND"]
    # B passe en test : il sort de la page de la chambre
    r = _annonce(client, "B", 2, j(-1), j(2), [HUG], etat="en_cours", test=True)
    assert r == {"version_recue": 2, "chemin": ""}
    inv = base.invitations()
    assert len(inv) == 1 and client.get(f"/api/invite/{inv[0]['jeton']}").json()["invites"] == ["Camille ROUSSEL"]
    # un séjour test qui reste test : rien ne bouge ; puis B revient (test faux) : il rentre dans la page
    jeton = inv[0]["jeton"]
    _annonce(client, "B", 3, j(-1), j(2), [HUG], etat="en_cours", test=True)
    assert base.invitations()[0]["jeton"] == jeton
    r = _annonce(client, "B", 4, j(-1), j(2), [HUG], etat="en_cours", test=False)
    assert client.get(f"/api/invite/{r['chemin'].rsplit('/', 1)[1]}").json()["invites"] == ["Camille ROUSSEL", "Hugo MARCHAND"]


def test_seul_sejour_de_la_chambre_passe_en_test_la_page_part(ouvert):
    client, _ = ouvert
    base = main.ETAT["base"]
    _annonce(client, "A", 1, j(-1), j(2), [CAM], etat="en_cours")
    assert len(base.invitations()) == 1
    _annonce(client, "A", 2, j(-1), j(2), [CAM], etat="en_cours", test=True)
    assert base.invitations() == []                                # un séjour test reste hors des pages
