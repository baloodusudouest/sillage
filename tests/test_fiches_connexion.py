"""Fiches « Connexion » communes (contrat 3, socle 0.11.0) : forme de /api/maison/services, accès par session ou
ANNEAU_CLE seulement (jamais MAISON_JETON), « Vérifier » d'un service pas relié n'essaie rien, copies non retouchées
du module commun et de l'interface commune."""
import re
from pathlib import Path

import pytest

from app import main, maison
from app.config import APPLI
from tests.test_api import MDP, monde  # noqa: F401 — fixture du faux Immich (Sillage n'a pas de conftest)


@pytest.fixture
def client(monde):  # noqa: F811
    c, _ = monde
    return c


def connecter(c):
    assert c.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200

RACINE = Path(__file__).resolve().parent.parent
CLE = "cle-anneau-de-test-1234567890"
IDS = ["immich", "carnet", "chambre-noire", "registre"]
CHAMPS = {"id", "nom", "genre", "cible", "etat", "lit", "ecrit", "reglage", "detail", "verifie_le", "guide",
          "derniere_ecriture", "gestes", "importe_le", "contenu", "reglages"}


def test_forme_du_contrat_3(client):
    connecter(client)
    r = client.get("/api/maison/services")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    corps = r.json()
    assert corps["contrat"] == 3 and corps["appli"] == APPLI and corps["simule"] is False
    assert [s["id"] for s in corps["services"]] == IDS
    for s in corps["services"]:
        assert set(s) == CHAMPS and s["lit"] and s["ecrit"] and s["etat"] in maison.ETATS_SERVICE
        assert len(s["gestes"]) <= 1
        if s["etat"] == "pas_relie":
            assert s["reglage"]


def test_acces_session_ou_cle_anneau(client, monkeypatch):
    assert client.get("/api/maison/services").status_code == 401
    monkeypatch.setenv("MAISON_JETON", "jeton-commun-de-test-12345")
    entete = {"Authorization": "Bearer jeton-commun-de-test-12345"}
    assert client.get("/api/maison/services", headers=entete).status_code == 401
    monkeypatch.setenv("ANNEAU_CLE", CLE)
    assert client.get("/api/maison/services", headers={"Authorization": f"Bearer {CLE}"}).status_code == 200
    assert client.get("/api/maison/services", headers={"Authorization": "Bearer mauvaise"}).status_code == 401


def test_verifier_inconnu_et_pas_relie(client):
    connecter(client)
    assert client.post("/api/maison/services/inconnu/verifier").status_code == 404
    for s in client.get("/api/maison/services").json()["services"]:
        if s["etat"] == "pas_relie":
            apres = client.post(f"/api/maison/services/{s['id']}/verifier").json()
            assert apres["etat"] == "pas_relie" and apres["verifie_le"] is None


def test_copies_communes_non_retouchees():
    assert maison.CONTRAT == 3 and re.fullmatch(r"\d+\.\d+\.\d+", maison.VERSION_SOCLE)
    assert maison.empreinte_calculee() == maison.empreinte_ecrite()
    for nom in maison.FICHIERS_INTERFACE:
        ecrite, calculee = maison.empreinte_interface(RACINE / "frontend" / "src" / "lib" / "services" / nom)
        assert ecrite and ecrite == calculee, nom


def test_verifier_immich_ne_fait_que_lire(monde):
    """Sillage 0.21 : « Vérifier » d'Immich lit la version (une demande GET), rien d'autre ; le GET de la liste
    ne lance aucun essai."""
    c, faux = monde
    connecter(c)
    faux.demandes.clear()
    assert c.get("/api/maison/services").json()["services"][0]["etat"] == "relie"
    assert faux.demandes == []
    fiche = c.post("/api/maison/services/immich/verifier").json()
    assert fiche["etat"] == "repond" and fiche["detail"].startswith("Répond, version 3.4.1.") and fiche["verifie_le"]
    assert len(faux.demandes) == 1 and faux.demandes[0][0] == "GET" and faux.demandes[0][1].endswith("/server/version")


def test_une_seule_fiche_chambre_noire_avec_ses_deux_tags(monde):
    """0.31 : « Scans de Millésime » (fondu dans Chambre noire le 18/12/2026) n'a plus de fiche : Chambre noire porte les deux
    réglages de tags (reglages_lien) ; la fiche lit la liste des tags et dit si celui des non datées est introuvable."""
    c, faux = monde
    connecter(c)
    fiches = c.get("/api/maison/services").json()["services"]
    assert [f["nom"] for f in fiches].count("Chambre noire") == 1 and not any("Millésime" in f["nom"] for f in fiches)
    cn = next(f for f in fiches if f["id"] == "chambre-noire")
    assert [r["cle"] for r in cn["reglages"]] == ["tag_estimee", "tag_non_datee"]
    fiche = c.post("/api/maison/services/chambre-noire/verifier").json()
    assert fiche["etat"] == "repond" and fiche["genre"] == "maison" and fiche["cible"] == "chambre-noire"
    assert all(m == "GET" for m, _ in faux.demandes)
    assert c.put("/api/reglages", json={"tag_non_datee": "Lots/Absent"}).status_code == 200
    main.SERVICES._dernier.clear()                    # passer la limite des 30 s
    fiche = c.post("/api/maison/services/chambre-noire/verifier").json()
    assert fiche["etat"] == "ne_repond_pas" and "introuvable" in fiche["detail"]
