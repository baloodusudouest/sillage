"""0.28 : les séjours viennent de Registre (PUT /registre/sejours/{id}, jeton commun) ; page d'invitation de la chambre
refaite (en cours, sinon prochain, lits qui le chevauchent) ; chemin rendu dans l'accusé ; version déjà reçue sans
effet ; jamais rouvert ; /ha/sejour fermée en service. Personnes inventées."""
from __future__ import annotations

import dataclasses
from datetime import date, timedelta

from app import main

from .faux_immich import CAMILLE, HUGO
from .test_api import monde  # noqa: F401  (fixture)

COMMUN = "jeton-commun-essai"
H = {"Authorization": f"Bearer {COMMUN}"}


def j(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _annonce(client, rid, version, arrivee, depart, invites, etat="reserve", chambre="ami"):
    r = client.put(f"/registre/sejours/{rid}", headers=H, json={
        "id": rid, "version": version, "chambre": chambre, "arrivee": arrivee, "depart": depart, "etat": etat,
        "invites": invites})
    assert r.status_code == 200, r.text
    return r.json()


CAM = [{"nom": "Camille ROUSSEL", "personne_id": "p-cam", "immich_id": CAMILLE}]
HUG = [{"nom": "Hugo MARCHAND", "personne_id": "p-hugo", "immich_id": ""}]


def _invitation(client, chemin):
    return client.get(f"/api/invite/{chemin.rsplit('/', 1)[1]}").json()


def test_porte_et_jeton(monde, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    assert client.put("/registre/sejours/A", json={}).status_code == 401
    assert client.put("/registre/sejours/A", json={}, headers={"Authorization": "Bearer faux"}).status_code == 401
    r = _annonce(client, "A", 1, j(0), j(2), CAM)
    assert r["version_recue"] == 1 and r["chemin"].startswith("/invite/")


def test_porte_ha_fermee_en_service(monde, monkeypatch):
    client, _ = monde
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], jeton_ha="jeton-ha", porte_ha_sejours=False)
    r = client.post("/ha/sejour", json={"chambre": "ami"}, headers={"Authorization": "Bearer jeton-ha"})
    assert r.status_code == 410 and "Registre" in r.json()["detail"]
    from app import config
    monkeypatch.setenv("SILLAGE_PORTE_HA_SEJOURS", "oui")
    monkeypatch.setenv("MAISON_PASSWORD", "essai-essai-essai")
    monkeypatch.setenv("SILLAGE_IMMICH_CLE", "cle-essai")
    monkeypatch.setenv("SILLAGE_IMMICH_URL", "http://immich.essai")
    assert config.charger().porte_ha_sejours is True


def test_deux_lits_une_page_ensemble_et_chacun(monde, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    _annonce(client, "A", 1, j(0), j(2), CAM)
    r = _annonce(client, "B", 1, j(0), j(2), HUG)          # Hugo retrouvé par son nom
    inv = _invitation(client, r["chemin"])
    assert inv["invites"] == ["Camille ROUSSEL", "Hugo MARCHAND"] and inv["commun"]["ensemble"]
    assert [c["nom"] for c in inv["chacun"]] == ["Camille ROUSSEL", "Hugo MARCHAND"]


def test_affiche_en_cours_sinon_prochain(monde, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    _annonce(client, "B", 1, j(10), j(12), HUG)
    r = _annonce(client, "A", 1, j(0), j(2), CAM)
    assert _invitation(client, r["chemin"])["invites"] == ["Camille ROUSSEL"]       # en cours d'abord
    r = _annonce(client, "A", 2, j(0), j(2), CAM, etat="termine")
    assert _invitation(client, r["chemin"])["invites"] == ["Hugo MARCHAND"]         # puis le prochain
    r = _annonce(client, "B", 2, j(10), j(12), HUG, etat="annule")
    assert r["chemin"] == "" and main.ETAT["base"].invitations() == []


def test_version_deja_recue_et_jamais_rouvert(monde, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    r1 = _annonce(client, "A", 2, j(0), j(2), CAM)
    r2 = _annonce(client, "A", 1, j(5), j(6), HUG)
    assert r2 == {"version_recue": 2, "chemin": r1["chemin"]}
    _annonce(client, "A", 3, j(0), j(2), CAM, etat="annule")
    r = _annonce(client, "A", 4, j(0), j(2), CAM)
    assert r["chemin"] == "" and main.ETAT["base"].registre_sejour("A")["etat"] == "annule"


def test_changement_de_chambre_libere_l_ancienne(monde, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", COMMUN)
    _annonce(client, "A", 1, j(0), j(2), CAM, chambre="ami")
    _annonce(client, "A", 2, j(0), j(2), CAM, chambre="ado")
    assert [i["chambre"] for i in main.ETAT["base"].invitations()] == ["ado"]
    assert HUGO  # (fixture inventée)
