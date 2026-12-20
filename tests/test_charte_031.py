"""0.31 : la charte commune 0.17.0 dans Sillage : aucun secret renvoyé (§ 3.9), dossier de données et « À traiter »,
changelog, même origine, lecture seule, Journal commun (§ 11 : une ligne par geste, annulation « seulement si inchangé »,
reprise de l'ancien registre des corrections). Personnes, adresses (192.0.2.x) et jetons inventés ; aucun réseau."""
from __future__ import annotations

import asyncio
import dataclasses
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main, maison
from app.config import Config

from .faux_immich import CAMILLE, HOTE, HUGO, FauxImmich, ident
from .test_api import MDP, _attendre_le_fond, c, marque, monde  # noqa: F401 (fixtures)
from .test_arbre import FauxCarnet, _inviter, carnet  # noqa: F401 (fixtures)

CLE_ANNEAU = "cle-anneau-de-test-1234567890"


# ================================================================ § 3.9 : aucun secret dans aucune réponse

def test_aucune_reponse_ne_porte_un_secret_ni_une_adresse_privee(monde, monkeypatch):
    client, faux = monde
    secrets_ = {"MAISON_JETON": "jeton-commun-valeur-inventee-7731", "ANNEAU_CLE": CLE_ANNEAU,
                "SILLAGE_JETON_HA": "jeton-ha-valeur-inventee-5520"}
    for k, v in secrets_.items():
        monkeypatch.setenv(k, v)
    cle_immich = "cle-immich-valeur-inventee-9918"
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], jeton=secrets_["MAISON_JETON"], jeton_ha=secrets_["SILLAGE_JETON_HA"],
                                           immich_cle=cle_immich, immich_url="http://192.0.2.7:2283")
    main.ETAT["carnet_transport"] = httpx.MockTransport(lambda d: httpx.Response(200, json={"personnes": []}))
    main.ETAT["personnes"] = None
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    interdits = [MDP, cle_immich, "192.0.2.7", *secrets_.values()]
    adresses = [r.path for r in main.app.routes if "GET" in getattr(r, "methods", ()) and "{" not in r.path
                and not r.path.startswith(("/openapi", "/docs", "/redoc"))]
    adresses += [f"/api/chemin/{CAMILLE}", f"/api/chemin/{CAMILLE}/verifier", f"/api/arbre/{CAMILLE}", "/api/restaurer",
                 "/api/journal?origine=ecran"]
    vues = 0
    for adresse in adresses:
        if adresse.startswith(("/api/video", "/api/vignette", "/api/portrait", "/api/album", "/externe/", "/registre")):
            continue
        for entetes in ({}, {"Authorization": f"Bearer {CLE_ANNEAU}"}):
            r = client.get(adresse, headers=entetes)
            for interdit in interdits:
                assert interdit not in r.text, (adresse, interdit)
            vues += 1
    assert vues > 20
    # Les réglages d'usage ne contiennent aucune clé secrète : la déclaration est explicite
    assert main.ETAT["reglages"].secrets == () and main.REGLAGES_SECRETS == ()
    # Et la sauvegarde que lit l'Anneau (jeton commun) n'en porte pas non plus
    r = client.get("/externe/sauvegarde", headers={"Authorization": f"Bearer {secrets_['MAISON_JETON']}"})
    assert r.status_code == 200
    for interdit in interdits:
        assert interdit not in r.text


# ================================================================ dossier de données, état, « À traiter »

class CarnetDeTest:
    """Un faux carnet qui relie Camille et Hugo ; `muet` le fait tomber."""
    def __init__(self):
        self.muet = False
        self.transport = httpx.MockTransport(self)

    def __call__(self, d):
        if self.muet:
            raise httpx.ConnectError("muet")
        return httpx.Response(200, json={"personnes": [{"immich_id": CAMILLE, "nom": "Camille ROUSSEL"},
                                                       {"immich_id": HUGO, "nom": "Hugo MARCHAND"}]})


def _relier_carnet(muet=False):
    faux = CarnetDeTest()
    faux.muet = muet
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], carnet_url="http://carnet", jeton="jeton-de-test")
    main.ETAT["carnet_transport"] = faux.transport
    main.ETAT["personnes"] = None
    main.ETAT.pop("sans_naissance_dernier", None)
    main.A_TRAITER.oublier()
    return faux


def _a_traiter(client):
    r = client.get("/api/maison/a-traiter")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    return r.json()


def test_a_traiter_sans_naissance_et_acces(monde, monkeypatch):
    client, _ = monde
    _relier_carnet()
    assert client.get("/api/maison/a-traiter").status_code == 401
    monkeypatch.setenv("ANNEAU_CLE", CLE_ANNEAU)
    assert client.get("/api/maison/a-traiter", headers={"Authorization": "Bearer mauvaise"}).status_code == 401
    r = client.get("/api/maison/a-traiter", headers={"Authorization": f"Bearer {CLE_ANNEAU}"})
    assert r.status_code == 200 and r.json()["lien"] == "#/a-traiter"
    assert client.post("/api/maison/a-traiter", headers={"Authorization": f"Bearer {CLE_ANNEAU}"}).status_code in (401, 405, 403)
    main.A_TRAITER.oublier()
    corps = client.get("/api/maison/a-traiter", headers={"Authorization": f"Bearer {CLE_ANNEAU}"}).json()
    assert [(t["id"], t["nom"], t["nombre"]) for t in corps["tuiles"]] == [("sans-naissance", "Sans date de naissance", 1)]
    assert corps["tuiles"][0]["lien"] == "#/a-traiter?tuile=sans-naissance" and corps["total"] == 1
    # Le détail de l'écran porte les noms (jamais l'Anneau) ; Hugo seul n'a pas de date de naissance dans le faux Immich
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    assert client.get("/api/a-traiter").json()["sans_naissance"] == [{"id": HUGO, "nom": "Hugo MARCHAND"}]


def test_a_traiter_vide_quand_tout_est_renseigne(monde):
    client, faux = monde
    _relier_carnet()
    for p in faux.personnes:
        p["birthDate"] = p["birthDate"] or "1990-01-01"
    main.ETAT["personnes"] = None
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    main.A_TRAITER.oublier()
    assert _a_traiter(client)["tuiles"][0]["nombre"] == 0 and _a_traiter(client)["total"] == 0


def test_immich_muet_ne_fait_pas_tomber_l_a_traiter(monde):
    client, faux = monde
    _relier_carnet()
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    faux.refuse = 500
    main.ETAT["personnes"] = None
    main.A_TRAITER.oublier()
    corps = _a_traiter(client)
    assert "erreur" not in corps and corps["total"] == 0


def test_un_geste_change_le_nombre_a_la_lecture_suivante(monde):
    client, faux = monde
    _relier_carnet()
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    assert _a_traiter(client)["total"] == 1
    for p in faux.personnes:
        p["birthDate"] = p["birthDate"] or "1990-01-01"
    main.ETAT["personnes"] = None
    assert _a_traiter(client)["total"] == 1                       # le calcul de la dernière minute est gardé
    assert client.post("/api/nouveautes/vu").status_code == 200   # un geste d'écriture : la lecture suivante est neuve
    assert _a_traiter(client)["total"] == 0


def test_dossier_de_donnees_qui_refuse_l_ecriture(monde, monkeypatch):
    client, _ = monde
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    assert client.get("/api/etat").json() == {"donnees_ecriture": True, "lecture_seule": False, "origine_lecture_seule": ""}
    monkeypatch.setattr(main, "_essai_ecriture", lambda dossier: "ecriture")
    with pytest.raises(OSError):
        main.verifier_donnees()
    assert client.get("/api/etat").json()["donnees_ecriture"] is False
    tuile = next(t for t in _a_traiter(client)["tuiles"] if t["id"] == "donnees")
    assert tuile == {"id": "donnees", "nom": "Dossier de données", "nombre": 1, "lien": "#/a-traiter?tuile=donnees"}
    # La boucle d'une heure : le tour échoue, la tâche passe en erreur dans /health, la boucle continue
    async def dormir(_s):
        return None
    asyncio.run(main.surveiller_donnees(dormir=dormir, tours=2))
    tache = next(t for t in maison.TACHES.etat(avec_messages=True) if t["nom"] == main.TACHE_DONNEES)
    assert tache["type"] == "reguliere" and tache["periode_s"] == 3600 and tache["derniere_erreur"]
    assert "refuse l'écriture" in tache["message"]
    monkeypatch.undo()
    assert main.verifier_donnees() is True and client.get("/api/etat").json()["donnees_ecriture"] is True


def test_essai_d_ecriture_dit_ok_ecriture_ou_effacement(tmp_path):
    assert main._essai_ecriture(tmp_path) == "ok" and not (tmp_path / ".essai-ecriture").exists()
    assert main._essai_ecriture(tmp_path / "absent") == "ecriture"


# ================================================================ changelog

def test_changelog_donne_la_version_et_les_versions(monde):
    client, _ = monde
    assert client.get("/api/changelog").status_code == 401
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    corps = client.get("/api/changelog").json()
    assert corps["version"] == main.__version__ and 1 <= len(corps["versions"]) <= 10
    assert corps["versions"][0]["version"] == main.__version__ and corps["versions"][0]["texte"]
    assert all("<script" not in v["texte"].lower() for v in corps["versions"])      # texte brut : l'écran ne le lit jamais comme du HTML


# ================================================================ même origine, lecture seule

def test_une_ecriture_venue_d_un_autre_site_est_refusee(c):
    etranger = {"Origin": "https://autre-site.example"}
    for methode, adresse, corps in (("put", "/api/reglages", {"cache_mo": 90}), ("post", "/api/nouveautes/vu", {}),
                                    ("post", f"/api/chemin/{CAMILLE}/marque", {"sorte": "retiree", "poser": "x"}),
                                    ("post", "/api/maison/services/immich/verifier", {}),
                                    ("post", "/api/journal/1/annuler", {}), ("post", "/api/sillages/preparer", {})):
        r = getattr(c, methode)(adresse, json=corps, headers=etranger)
        assert r.status_code == 403, (adresse, r.status_code)
    assert c.get("/api/reglages").json()["reglages"]["cache_mo"] == 500
    meme = {"Origin": "http://testserver"}
    assert c.put("/api/reglages", json={"cache_mo": 90}, headers=meme).status_code == 200


def test_lecture_seule_la_proposition_reste_gardee_et_rien_ne_part_vers_carnet(monde, carnet, monkeypatch):
    client, _ = monde
    jeton = _inviter(client)
    a = client.get(f"/api/invite/{jeton}/arbre").json()["arbre"]
    cam = next(p for p in a["personnes"] if p["invite"])
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], lecture_seule=True, origine_lecture_seule="maison")
    with pytest.raises(main.LectureSeule):
        main.exiger_ecriture("carnet")
    avant = len(carnet.vues)
    r = client.post(f"/api/invite/{jeton}/arbre/proposition", json={"personne": cam["id"], "type": "nom", "champ": "nom",
                                                                    "valeur": "ROUSSEL-MARCHAND"})
    assert r.status_code == 200 and not carnet.recues                                   # l'invité n'y voit rien
    assert not [v for v in carnet.vues[avant:] if v[1] == "/sillage/propositions"]
    assert len(main.ETAT["base"].propositions_a_envoyer()) == 1                         # gardée, repartira
    s = client.post("/api/connexion", json={"mot_de_passe": MDP})
    assert s.status_code == 200
    assert client.get("/api/session").json()["lecture_seule"] is True
    assert client.get("/api/etat").json()["lecture_seule"] is True
    # Les réglages de l'appli restent permis en lecture seule (charte § 8)
    assert client.put("/api/reglages", json={"cache_mo": 120}).status_code == 200
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], lecture_seule=False, origine_lecture_seule="")
    assert main._envoyer_propositions() == 1 and carnet.recues[0]["valeur"] == "ROUSSEL-MARCHAND"


# ================================================================ Journal commun

def lignes(client, **q):
    r = client.get("/api/journal", params=q)
    assert r.status_code == 200, r.text
    return r.json()["lignes"]


def test_le_journal_demande_la_session(monde):
    client, _ = monde
    assert client.get("/api/journal").status_code == 401
    assert client.post("/api/journal/1/annuler").status_code == 401


def test_un_reglage_s_inscrit_et_s_annule_seulement_s_il_est_inchange(c):
    assert c.put("/api/reglages", json={"mots": ["kermesse"], "cache_mo": 80}).status_code == 200
    l = lignes(c)[0]
    assert l["origine"] == "ecran" and l["annulable"] and not l["annulee"]
    assert l["phrase"].startswith("Réglage modifié : ") and "Place des vignettes" in l["phrase"] and "Mots des temps forts" in l["phrase"]
    assert "cache_mo" not in l["phrase"] and "mots" not in l["phrase"].replace("Mots", "")      # jamais un nom technique
    # Changé depuis : l'annulation refuse, rien n'est remis
    assert c.put("/api/reglages", json={"cache_mo": 90}).status_code == 200
    r = c.post(f"/api/journal/{l['id']}/annuler")
    assert r.status_code == 409 and "a changé" in r.json()["detail"]
    assert c.get("/api/reglages").json()["reglages"]["cache_mo"] == 90
    # L'annulation de la dernière : remet l'ancienne valeur, une ligne « Annulé : … » est ajoutée
    dernier = lignes(c)[0]
    assert c.post(f"/api/journal/{dernier['id']}/annuler").status_code == 200
    assert c.get("/api/reglages").json()["reglages"]["cache_mo"] == 80
    assert lignes(c)[0]["phrase"].startswith("Annulé")
    assert main.ETAT["cache"].limite == 80 * 1024 * 1024                                        # les effets suivent


def test_les_hotes_s_inscrivent_par_leurs_identifiants_jamais_leurs_noms(monde, c):
    _, faux = monde
    faux.personnes.append({"id": HOTE, "name": "Alex DUPRÉ", "birthDate": None, "isHidden": False})
    main.ETAT["personnes"] = None
    assert c.put("/api/reglages", json={"hotes": [HOTE]}).status_code == 200
    l = lignes(c)[0]
    assert "Hôtes" in l["phrase"] and "Alex" not in str(l) and "DUPRÉ" not in str(l)
    assert c.post(f"/api/journal/{l['id']}/annuler").status_code == 200
    assert c.get("/api/reglages").json()["reglages"]["hotes"] == []
    # Un hôte qui n'est plus dans Immich : l'annulation d'un retrait le dit, ne remet rien
    assert c.put("/api/reglages", json={"hotes": [HOTE]}).status_code == 200
    assert c.put("/api/reglages", json={"hotes": []}).status_code == 200
    retrait = lignes(c)[0]
    faux.personnes[:] = [p for p in faux.personnes if p["id"] != HOTE]
    main.ETAT["personnes"] = None
    r = c.post(f"/api/journal/{retrait['id']}/annuler")
    assert r.status_code == 409 and c.get("/api/reglages").json()["reglages"]["hotes"] == []


def test_une_valeur_refusee_n_ecrit_rien_au_journal(c):
    avant = lignes(c)
    r = c.put("/api/reglages", json={"cache_mo": "beaucoup", "mots": ["ok"]})
    assert r.status_code == 400 and r.json()["champ"] == "cache_mo"
    assert lignes(c) == avant and c.get("/api/reglages").json()["reglages"]["mots"] != ["ok"]


def test_une_correction_s_inscrit_en_phrase_et_s_annule_si_inchangee(monde, c):
    c.get(f"/api/chemin/{CAMILLE}")
    etapes = [e for ch in c.get(f"/api/chemin/{CAMILLE}").json()["chapitres"] for e in ch["etapes"]]
    photo = etapes[0]["photos"][0]["id"]
    marque(c, sorte="retiree", poser=photo)
    l = lignes(c)[0]
    assert l["phrase"] == "Photo retirée du chemin dans le sillage de Camille ROUSSEL." and l["annulable"]
    assert photo not in l["phrase"] and "retiree" not in l["phrase"]
    assert c.post(f"/api/journal/{l['id']}/annuler").status_code == 200                      # remise : le chemin la reprend
    assert photo in {p["id"] for ch in c.get(f"/api/chemin/{CAMILLE}").json()["chapitres"] for e in ch["etapes"] for p in e["photos"]}
    # Refaite puis défaite à la main (« Remettre » dans le chemin) : la ligne n'est plus annulable
    marque(c, sorte="retiree", poser=photo)
    l = lignes(c)[0]
    marque(c, sorte="retiree", effacer=[photo])
    r = c.post(f"/api/journal/{l['id']}/annuler")
    assert r.status_code == 409 and "a changé" in r.json()["detail"]


def test_j_ai_vu_s_inscrit_et_s_annule(c):
    c.post("/api/nouveautes/vu")
    l = lignes(c)[0]
    assert l["phrase"] == "« Quoi de neuf » : tout est marqué comme vu." and l["annulable"]
    vu = main.ETAT["base"].reglage("nouveautes_vues_le")
    assert vu and c.post(f"/api/journal/{l['id']}/annuler").status_code == 200
    assert not main.ETAT["base"].reglage("nouveautes_vues_le")
    c.post("/api/nouveautes/vu")
    l = lignes(c)[0]
    main.ETAT["base"].poser_reglage("nouveautes_vues_le", "2030-01-01T00:00:00")
    assert c.post(f"/api/journal/{l['id']}/annuler").status_code == 409


def test_les_gestes_des_autres_ont_leur_origine(monde, carnet, c):
    client, _ = monde
    jeton = _inviter(client)
    assert any(x["origine"] == "externe" and "Home Assistant" in x["phrase"] for x in lignes(c))
    photo = next(iter(main.ETAT["invites"][jeton]["_phares"]))
    from .test_api import op  # noqa: F401
    c.post("/api/sillages/preparer")
    assert any(x["phrase"] == "Préparation de tous les sillages lancée." and x["origine"] == "ecran" for x in lignes(c))
    main._rafraichir_tout()
    nuit = [x for x in lignes(c) if x["phrase"].startswith("Mise à jour de la nuit")]
    assert nuit and nuit[0]["origine"] == "automatique" and not nuit[0]["annulable"]
    assert photo


def test_registre_et_chambre_noire_laissent_une_phrase_sans_nom_d_invite(monde, c, monkeypatch):
    client, _ = monde
    monkeypatch.setenv("MAISON_JETON", "jeton-commun-valeur-inventee")
    ent = {"Authorization": "Bearer jeton-commun-valeur-inventee"}
    r = client.put("/registre/sejours/s1", headers=ent, json={
        "id": "s1", "version": 1, "chambre": "ami", "arrivee": "2027-01-02", "depart": "2027-01-04", "etat": "reserve",
        "invites": [{"nom": "Camille ROUSSEL", "personne_id": "", "immich_id": CAMILLE}]})
    assert r.status_code == 200, r.text
    l = next(x for x in lignes(c) if x["service"] == "registre")
    assert l["origine"] == "externe" and "chambre « ami »" in l["phrase"] and "2 janv. 2027" in l["phrase"]
    assert "Camille" not in l["phrase"] and "chambre_ami" not in l["phrase"]
    assert not l["annulable"]


# ---------------------------------------------------------------- reprise de l'ancien registre des corrections

def _vieillir(chemin, empreinte="somme-%"):
    """Date d'avant la 0.31 pour les marques de ces photos (la base d'avant n'a pas la limite de reprise)."""
    import sqlite3 as _sq
    c = _sq.connect(chemin)
    c.execute("UPDATE marques SET le = '2026-11-20T10:00:00' WHERE empreinte LIKE ?", (empreinte,))
    c.commit()
    c.close()


def _poser_anciennes(base, n):
    for i in range(n):
        base.marquer(CAMILLE, "retiree", [], f"somme-ancienne-{i}")
    base.marquer(CAMILLE, "titre", [], "somme-titre", "Été à la mer")


def test_annuler_une_correction_tient_meme_si_immich_ne_repond_plus(monde, c, monkeypatch):
    c.get(f"/api/chemin/{CAMILLE}")
    photo = [e for ch in c.get(f"/api/chemin/{CAMILLE}").json()["chapitres"] for e in ch["etapes"]][0]["photos"][0]["id"]
    marque(c, sorte="retiree", poser=photo)
    ligne = lignes(c)[0]
    def muet(personne):
        raise httpx.ConnectError("Immich muet")
    monkeypatch.setattr(main, "_apres_correction", muet)
    assert c.post(f"/api/journal/{ligne['id']}/annuler").status_code == 200
    assert main.ETAT["base"].marques(CAMILLE) == {}                  # la marque est bien remise


def test_ancien_registre_repris_sans_perte_ni_doublon(tmp_path):
    faux = FauxImmich()
    def demarrer():
        main.ETAT.clear()
        main.ETAT.update(cfg=Config(password=MDP, immich_url="http://immich", immich_cle="cle", data=tmp_path,
                                    static=tmp_path / "static", attente_connexion=False, synchrone=True),
                         immich=main.Immich("http://immich", "cle", transport=faux.transport()),
                         chambre_noire_transport=httpx.MockTransport(lambda d: httpx.Response(200, json={"regle": False})))
        return TestClient(main.app)
    # Premier démarrage : la base d'avant la 0.31 a déjà des corrections
    from app.base import Base
    b = Base(tmp_path / "sillage.db")
    _poser_anciennes(b, 3)
    b.fermer()
    _vieillir(tmp_path / "sillage.db")
    with demarrer() as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        repris = [x for x in lignes(client) if "reprise de l'ancien registre" in x["phrase"]]
        assert len(repris) == 4 and not any(x["annulable"] for x in repris)
        assert any("Étape nommée « Été à la mer »" in x["phrase"] for x in repris)
        assert all("somme-" not in x["phrase"] and CAMILLE not in x["phrase"] for x in repris)   # le détail technique reste replié
        assert all(x["detail"] and "photo somme-" in x["detail"] for x in repris)
    # Deuxième démarrage : rien n'est repris deux fois ; une correction de plus se rattrape seule
    with demarrer() as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        assert len([x for x in lignes(client, page=1) if "reprise de l'ancien registre" in x["phrase"]]) == 4
        main.ETAT["base"].marquer(CAMILLE, "masquee", [], "somme-neuve")
        _vieillir(tmp_path / "sillage.db")                       # une ancienne correction de plus (journal refait, base restaurée)
    with demarrer() as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        assert len([x for x in lignes(client) if "reprise de l'ancien registre" in x["phrase"]]) == 5


def test_une_correction_faite_apres_la_0_31_n_est_jamais_reprise_en_double(tmp_path):
    """Retirer, annuler, retirer, redémarrer : le Journal garde les lignes des gestes, aucune ligne « reprise »."""
    faux = FauxImmich()
    def demarrer():
        main.ETAT.clear()
        main.ETAT.update(cfg=Config(password=MDP, immich_url="http://immich", immich_cle="cle", data=tmp_path,
                                    static=tmp_path / "static", attente_connexion=False, synchrone=True),
                         immich=main.Immich("http://immich", "cle", transport=faux.transport()),
                         chambre_noire_transport=httpx.MockTransport(lambda d: httpx.Response(200, json={"regle": False})))
        return TestClient(main.app)
    with demarrer() as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        client.get(f"/api/chemin/{CAMILLE}")
        photo = [e for ch in client.get(f"/api/chemin/{CAMILLE}").json()["chapitres"] for e in ch["etapes"]][0]["photos"][0]["id"]
        marque(client, sorte="retiree", poser=photo)
        ligne = lignes(client)[0]
        assert ligne["annulable"] and client.post(f"/api/journal/{ligne['id']}/annuler").status_code == 200
        marque(client, sorte="retiree", poser=photo)
    with demarrer() as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        assert [x for x in lignes(client) if "reprise de l'ancien registre" in x["phrase"]] == []


def test_journal_illisible_ne_bloque_aucun_geste(monde, c, monkeypatch):
    main.ETAT["journal"] = None                      # comme une base de journal illisible au démarrage
    assert c.put("/api/reglages", json={"cache_mo": 70}).status_code == 200
    assert c.post("/api/nouveautes/vu").status_code == 200
    assert c.get("/api/reglages").json()["reglages"]["cache_mo"] == 70


def test_un_dossier_refuse_au_demarrage_se_voit_tout_de_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(maison, "TACHES", maison.Taches())
    monkeypatch.setattr(main, "_inscriptible", lambda dossier: False)
    faux = FauxImmich()
    main.ETAT.clear()
    main.ETAT.update(cfg=Config(password=MDP, immich_url="http://immich", immich_cle="cle", data=tmp_path,
                                static=tmp_path / "static", attente_connexion=False, synchrone=True),
                     immich=main.Immich("http://immich", "cle", transport=faux.transport()),
                     chambre_noire_transport=httpx.MockTransport(lambda d: httpx.Response(200, json={"regle": False})))
    with TestClient(main.app) as client:
        client.post("/api/connexion", json={"mot_de_passe": MDP})
        assert client.get("/api/etat").json()["donnees_ecriture"] is False
        assert "donnees" in [t["id"] for t in _a_traiter(client)["tuiles"]]
        t = next(t for t in maison.TACHES.etat(avec_messages=True) if t["nom"] == main.TACHE_DONNEES)
        assert t["derniere_erreur"] and t["derniere_reussite"] is None and client.get("/health").status_code == 200
    main.ETAT.clear()


def test_la_copie_de_nuit_prend_aussi_journal_db(tmp_path, monkeypatch):
    import asyncio
    from app.base import Base
    b = Base(tmp_path / "sillage.db")
    b.fermer()
    j = main.historique.Journal(tmp_path / "journal.db")
    j.ecrire("reglage", "Réglage modifié : Place des vignettes.", "ecran", None, {"a": 1}, {"a": 2}, False)
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(main.maison, "prochaine_copie", lambda heure: datetime.now(timezone.utc) - timedelta(seconds=1))   # l'heure est passée
    async def pas_d_attente(_):
        return None
    asyncio.run(main.maison.planifier_copie("sillage", [tmp_path / "sillage.db"], tmp_path / "copies", dormir=pas_d_attente, tours=1))
    noms = {p.name for p in (tmp_path / "copies").rglob("*") if p.is_file()}
    assert any(n.startswith("journal") for n in noms) and any(n.startswith("sillage") for n in noms), noms


def test_chambre_noire_en_panne_ou_non_interrogee_se_dit_honnetement(monde, c):
    def en_panne(demande):
        raise httpx.ConnectError("hors service")
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], jeton="jeton-de-test")
    c.put("/api/reglages", json={"tag_non_datee": ""})
    main.ETAT["chambre_noire_transport"] = httpx.MockTransport(en_panne)
    r = c.post("/api/maison/services/chambre-noire/verifier")
    assert r.status_code == 200, r.text
    texte = r.text
    assert "Chambre noire ne répond pas" in texte and "Répond." not in texte
    # le tag est réglé ici : Chambre noire est tout de même interrogée dès que le jeton commun est posé
    c.put("/api/reglages", json={"tag_non_datee": "Lots/Non datée"})
    assert "Chambre noire ne répond pas" in c.post("/api/maison/services/chambre-noire/verifier").text


def test_sans_jeton_commun_chambre_noire_n_est_pas_interrogee_et_ne_dit_pas_repond(monde, c):
    main.ETAT["cfg"] = dataclasses.replace(main.ETAT["cfg"], jeton="")
    corps = c.post("/api/maison/services/chambre-noire/verifier").text
    assert "n'est pas interrogée" in corps and "Répond." not in corps


def test_a_traiter_ne_compte_que_les_personnes_de_carnet(monde):
    client, faux = monde
    faux.personnes.append({"id": "autre-sans-naissance", "name": "Personne SANSFICHE", "birthDate": None, "isHidden": False})
    _relier_carnet()
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    assert client.get("/api/a-traiter").json()["sans_naissance"] == [{"id": HUGO, "nom": "Hugo MARCHAND"}]
    assert _a_traiter(client)["total"] == 1


def test_carnet_muet_garde_le_dernier_compte_lu(monde):
    client, faux = monde
    carnet = _relier_carnet()
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    assert _a_traiter(client)["total"] == 1
    carnet.muet = True
    main.ETAT["personnes"] = None
    main.A_TRAITER.oublier()
    corps = _a_traiter(client)
    assert corps["total"] == 1 and corps["tuiles"][0]["nombre"] == 1       # pas de saut vers « toutes les personnes d'Immich »
    assert client.get("/api/a-traiter").json()["sans_naissance"] == [{"id": HUGO, "nom": "Hugo MARCHAND"}]


def test_sans_carnet_relie_pas_de_tuile_sans_naissance(monde):
    client, _ = monde
    assert client.post("/api/connexion", json={"mot_de_passe": MDP}).status_code == 200
    main.A_TRAITER.oublier()
    corps = _a_traiter(client)                                              # le fixture n'a ni jeton commun ni carnet
    assert corps["tuiles"] == [] and corps["total"] == 0
