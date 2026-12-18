"""0.29.1 : recherches d'Immich en forme structurée (`filter` + `cursor`), valable pour Immich 3.4 et 4.0.
Faux Immich : refuse (400) tout mélange avec un champ à plat déconseillé, comme le vrai. Photos inventées."""
from __future__ import annotations

import httpx

from app.immich import Immich

from .faux_immich import CAMILLE, HUGO, FauxImmich, ident, photo


def _immich(faux: FauxImmich) -> Immich:
    return Immich("http://immich.test", "cle", transport=httpx.MockTransport(faux.repondre))


def _faux(n: int = 5) -> FauxImmich:
    faux = FauxImmich()
    faux.photos[CAMILLE] = [photo(f"p{i}", f"2020-01-0{i + 1}T10:00:00") for i in range(n)]
    return faux


def test_pagination_par_curseur_sur_plusieurs_pages():
    faux = _faux(5)
    faux.page_max = 2
    ids = [p["id"] for p in _immich(faux).photos_de(CAMILLE)]
    assert ids == [ident(f"p{i}") for i in range(5)]
    assert len(faux.recherches) == 3                      # 2 + 2 + 1 photos
    assert "cursor" not in faux.recherches[0]
    assert faux.recherches[1]["cursor"] == "2" and faux.recherches[2]["cursor"] == "4"


def test_aucun_champ_a_plat_n_est_envoye():
    faux = _faux(3)
    faux.page_max = 2
    immich = _immich(faux)
    list(immich.photos_de(CAMILLE))
    list(immich.photos_ensemble([CAMILLE, HUGO]))
    list(immich.photos_entre(CAMILLE, "2020-01-01T00:00:00Z", "2020-12-31T00:00:00Z"))
    immich.ids_du_tag("tag-inconnu")
    assert len(faux.recherches) >= 4
    for corps in faux.recherches:
        assert set(corps) <= {"filter", "size", "cursor", "withPeople"}
        assert corps["filter"]["trashedAt"] == {"eq": None}     # corbeille écartée explicitement
        assert not {"page", "personIds", "tagIds", "takenAfter", "takenBefore", "withDeleted"} & set(corps)


def test_formes_du_filtre():
    faux = _faux(2)
    immich = _immich(faux)
    list(immich.photos_ensemble([CAMILLE, HUGO]))
    assert faux.recherches[-1]["filter"]["personIds"] == {"all": [CAMILLE, HUGO]}
    immich.ids_du_tag("t1")
    assert faux.recherches[-1]["filter"]["tagIds"] == {"any": ["t1"]}
    assert "withPeople" not in faux.recherches[-1]


def test_le_faux_refuse_le_melange_comme_le_vrai():
    faux = _faux(1)
    r = _immich(faux).client.post("/search/metadata", json={"filter": {"trashedAt": {"eq": None}}, "page": 1})
    assert r.status_code == 400
