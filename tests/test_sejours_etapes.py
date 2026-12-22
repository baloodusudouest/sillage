"""0.32 : une étape de temps fort par séjour de Registre. Faux Immich, personnes, photos et séjours inventés."""
from __future__ import annotations

import pytest

from app import chemin as calcul, main

from .faux_immich import CAMILLE, ident, photo
from .test_api import MDP, etapes, monde  # noqa: F401  (fixture)
from .test_registre_029 import CAM, CAM_SANS, HUG, H, _annonce, ouvert  # noqa: F401


@pytest.fixture
def chez_nous(ouvert):  # noqa: F811
    client, faux = ouvert
    faux.photos[CAMILLE] += [photo("veille", "2026-06-09T18:00:00"), photo("jour1", "2026-06-10T09:00:00"),
                             photo("jour2", "2026-06-11T10:00:00"),
                             photo("jour3", "2026-06-12T23:00:00"), photo("apres", "2026-06-13T09:00:00")]
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    return client, faux


def _chemin(client):
    return etapes(client.get(f"/api/chemin/{CAMILLE}").json())


def _de_sejour(client):
    return [e for e in _chemin(client) if e.get("sejour")]


def _marque(client, **corps):
    return client.post(f"/api/chemin/{CAMILLE}/marque", json=corps)


def _retirer(client, rid="S", retirer=True):
    return _marque(client, sorte="hors_temps_forts", sejour=rid, retirer=retirer)


def _ids(e):
    return [p["id"] for p in e["photos"]]


def test_le_sejour_decoupe_l_etape_et_fait_un_temps_fort(chez_nous):
    client, _ = chez_nous
    avant = _chemin(client)
    assert any(len(e["photos"]) == 5 for e in avant)                 # cinq photos proches : une seule étape
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    apres = _chemin(client)
    s, = [e for e in apres if e.get("sejour")]
    assert (s["cle"], s["nom"], s["temps_fort"], s["nom_choisi"]) == ("sejour-S", "Séjour de juin 2026", True, False)
    assert _ids(s) == [ident("jour1"), ident("jour2"), ident("jour3")] and (s["debut"], s["fin"]) == ("2026-06-10", "2026-06-12")
    assert [_ids(e) for e in apres if ident("veille") in _ids(e) or ident("apres") in _ids(e)] == [[ident("veille")], [ident("apres")]]
    # tout ce qui n'est pas autour du séjour est inchangé
    loin = lambda liste: [e for e in liste if not e["debut"].startswith("2026-06")]
    assert loin(apres) == loin(avant)
    assert sum(len(e["photos"]) for e in apres) == sum(len(e["photos"]) for e in avant)


def test_les_jours_sont_ceux_de_paris(chez_nous):
    client, faux = chez_nous
    # photos avec fuseau : l'heure du mur (Paris, UTC+2) et l'instant diffèrent
    faux.photos[CAMILLE] += [photo("minuit", "2025-06-10T00:00:00", fileCreatedAt="2025-06-09T22:00:00.000Z"),
                             photo("trop_tard", "2025-06-13T00:00:00", fileCreatedAt="2025-06-12T22:00:00.000Z")]
    _annonce(client, "S", 1, "2025-06-10", "2025-06-12", [CAM])
    s, = _de_sejour(client)
    assert _ids(s) == [ident("minuit")] and s["debut"] == "2025-06-10"


def test_une_photo_sans_fuseau_garde_son_heure(chez_nous):
    """localDateTime et fileCreatedAt disent la même heure : c'est l'heure de Paris, sans décalage."""
    client, faux = chez_nous
    nue = lambda nom, quand: photo(nom, quand, fileCreatedAt=quand + ".000Z")
    faux.photos[CAMILLE] += [nue("soir_du_depart", "2025-06-12T23:30:00"), nue("veille_au_soir", "2025-06-09T22:30:00")]
    _annonce(client, "S", 1, "2025-06-10", "2025-06-12", [CAM])
    s, = _de_sejour(client)
    assert _ids(s) == [ident("soir_du_depart")]
    r = client.get("/registre/sejours/S/photos", headers=H).json()
    assert [p["id"] for p in r["photos"]] == [ident("soir_du_depart")]


def test_un_sejour_separe_deux_etapes_de_meme_nom(chez_nous):
    client, faux = chez_nous
    faux.photos[CAMILLE] += [photo("apero1", "2025-06-01T19:00:00"), photo("pendant", "2025-06-10T19:00:00"),
                             photo("apero2", "2025-06-20T19:00:00")]
    faux.albums.update({ident("apero1"): "Apéro", ident("apero2"): "Apéro"})
    aperos = lambda: [_ids(e) for e in _chemin(client) if e["nom"] == "Apéro"]
    assert aperos() == [[ident("apero1"), ident("apero2")]]
    _annonce(client, "S", 1, "2025-06-09", "2025-06-11", [CAM])
    assert aperos() == [[ident("apero1")], [ident("apero2")]]


def test_la_gazette_ne_recoit_un_sejour_que_nomme(chez_nous):
    client, _ = chez_nous
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    noms = lambda: [e["nom"] for e in client.get(f"/externe/personnes/{CAMILLE}/etapes", headers=H).json()["etapes"]]
    assert noms() and not any(n.startswith("Séjour") for n in noms())
    s, = _de_sejour(client)
    assert _marque(client, sorte="titre", effacer=_ids(s), poser=s["phare"], valeur="Cabane").status_code == 200
    assert "Cabane" in noms()


def test_un_geste_sans_effet_ne_va_pas_au_journal(chez_nous):
    client, _ = chez_nous
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    _chemin(client)
    lignes = lambda: len(client.get("/api/journal").json()["lignes"])
    avant = lignes()
    assert _retirer(client, retirer=False).status_code == 200 and lignes() == avant
    assert _retirer(client).status_code == 200 and lignes() == avant + 1
    assert _retirer(client).status_code == 200 and lignes() == avant + 1


def test_retrait_garde_apres_recalcul_puis_retour(chez_nous):
    client, faux = chez_nous
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    _chemin(client)
    r = _retirer(client)
    assert r.status_code == 200
    s, = [e for e in etapes(r.json()) if e.get("sejour")]
    assert s["temps_fort"] is False and s["hors_temps_forts"] is True
    # une photo plus ancienne arrive dans le séjour : la première photo change, le choix reste
    faux.photos[CAMILLE].append(photo("tot", "2026-06-10T07:00:00"))
    s, = [e for e in etapes(client.get(f"/api/chemin/{CAMILLE}?frais=true").json()) if e.get("sejour")]
    assert s["temps_fort"] is False and len(s["photos"]) == 4
    # un titre ne le remet pas dans les temps forts ; le titre choisi l'emporte sur le nom proposé
    assert _marque(client, sorte="titre", effacer=_ids(s), poser=s["phare"], valeur="Cabane").status_code == 200
    s, = _de_sejour(client)
    assert (s["nom"], s["nom_choisi"], s["temps_fort"]) == ("Cabane", True, False)
    assert _retirer(client, retirer=False).status_code == 200
    assert _de_sejour(client)[0]["temps_fort"] is True


def test_retrait_note_au_journal_et_annulable(chez_nous):
    client, _ = chez_nous
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    _chemin(client)
    assert _retirer(client).status_code == 200
    ligne = client.get("/api/journal").json()["lignes"][0]
    assert ligne["phrase"].startswith("Séjour retiré des temps forts") and ligne["annulable"]
    assert client.post(f"/api/journal/{ligne['id']}/annuler").status_code == 200
    assert _de_sejour(client)[0]["temps_fort"] is True


def test_sejour_sans_photo_test_ou_sans_immich_id(chez_nous):
    client, _ = chez_nous
    _annonce(client, "VIDE", 1, "2024-01-01", "2024-01-03", [CAM])
    _annonce(client, "NOM", 1, "2026-06-10", "2026-06-12", [CAM_SANS])          # jamais par le nom
    _annonce(client, "ESSAI", 1, "2026-06-10", "2026-06-12", [CAM], test=True)
    _annonce(client, "AUTRE", 1, "2026-06-10", "2026-06-12", [HUG])             # pas son séjour à elle
    assert _de_sejour(client) == []
    assert _retirer(client, "AUTRE").status_code == 404
    assert _marque(client, sorte="hors_temps_forts", sejour="x").status_code == 422


def test_sejour_repris_compte_puis_annule_perd_son_etape(chez_nous):
    client, _ = chez_nous
    _annonce(client, "R", 1, "2026-06-10", "2026-06-12", [CAM], repris=True)
    assert [e["cle"] for e in _de_sejour(client)] == ["sejour-R"]
    _annonce(client, "R", 2, "2026-06-10", "2026-06-12", [CAM], etat="annule", repris=True)
    assert _de_sejour(client) == []
    assert any(len(e["photos"]) == 5 for e in _chemin(client))


def test_sillage_prepare_refait_a_l_annonce(chez_nous, monkeypatch):
    client, _ = chez_nous
    demandes = []
    monkeypatch.setattr(main, "_demander", lambda personnes, *a, **k: demandes.append(personnes))
    main.ETAT["base"].garder_sillage(CAMILLE, "e", "c", {"chapitres": []}, {})
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM, HUG])
    assert demandes == [[CAMILLE]]                                  # seuls les sillages déjà préparés
    _annonce(client, "T", 1, "2026-07-10", "2026-07-12", [CAM], test=True)
    assert len(demandes) == 1


def test_fiche_registre_en_attente_avant_la_premiere_annonce(chez_nous):
    client, _ = chez_nous
    fiche = lambda: next(s for s in client.get("/api/maison/services").json()["services"] if s["id"] == "registre")
    assert fiche()["etat"] == "attente"
    _annonce(client, "S", 1, "2026-06-10", "2026-06-12", [CAM])
    assert fiche()["etat"] != "attente"


def test_deux_sejours_qui_se_touchent_ne_doublent_aucune_photo():
    photos = [photo("a", "2026-06-10T10:00:00"), photo("b", "2026-06-12T10:00:00"), photo("c", "2026-06-14T10:00:00")]
    r = calcul.calculer({"id": CAMILLE, "name": "Camille"}, photos, lambda ids: {},
                        sejours=[{"id": "2", "arrivee": "2026-06-12", "depart": "2026-06-14"},
                                 {"id": "1", "arrivee": "2026-06-10", "depart": "2026-06-12"},
                                 {"id": "double", "arrivee": "2026-06-10", "depart": "2026-06-12"}])
    assert [(e["cle"], len(e["photos"])) for e in etapes(r)] == [("sejour-1", 2), ("sejour-2", 1)] and r["photos"] == 3


def test_nom_propose():
    assert calcul.nom_de_sejour("2026-08-03") == "Séjour d’août 2026"
    assert calcul.nom_de_sejour("2026-10-03") == "Séjour d’octobre 2026"
    assert calcul.nom_de_sejour("2026-04-03") == "Séjour d’avril 2026"
