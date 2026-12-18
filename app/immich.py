"""Ce que Sillage demande à Immich : uniquement des lectures.

Trois gestes, pas un de plus : lire une adresse (GET), chercher des photos (POST /search/metadata,
qui est une lecture malgré sa méthode), et lire une image. Sillage n'a aucune fonction qui écrit
dans Immich ; un test le vérifie sur ce fichier."""
from __future__ import annotations

import httpx

LECTURES_EN_POST = ("/search/metadata",)


class ErreurImmich(Exception):
    pass


class Immich:
    def __init__(self, url: str, cle: str, transport: httpx.BaseTransport | None = None):
        self.client = httpx.Client(base_url=url + "/api", headers={"x-api-key": cle, "Accept": "application/json"},
                                   timeout=httpx.Timeout(60, connect=10), transport=transport)

    def fermer(self) -> None:
        self.client.close()

    def _lire(self, chemin: str, quoi: str, corps: dict | None = None, **params):
        if corps is not None and chemin not in LECTURES_EN_POST:
            raise ErreurImmich("Sillage ne fait que lire Immich.")
        try:
            r = self.client.post(chemin, json=corps) if corps is not None else self.client.get(chemin, params=params or None)
        except httpx.HTTPError as exc:
            raise ErreurImmich(f"Immich injoignable pendant {quoi} ({exc.__class__.__name__}).") from exc
        if r.status_code in (401, 403):
            raise ErreurImmich(f"Immich refuse {quoi} : la clé d'API de Sillage n'en a pas le droit ({r.status_code}).")
        if r.status_code >= 400:
            raise ErreurImmich(f"Immich a refusé {quoi} ({r.status_code}).")
        return r

    def version(self) -> str:
        v = self._lire("/server/version", "la lecture de la version").json()
        return f"{v['major']}.{v['minor']}.{v['patch']}"

    def personnes(self) -> list[dict]:
        """Toutes les personnes, page par page (les masquées aussi : c'est Sillage qui trie)."""
        sortie, page = [], 1
        while page:
            r = self._lire("/people", "la lecture des personnes", page=page, size=1000, withHidden="true").json()
            sortie += r.get("people", [])
            page = page + 1 if r.get("hasNextPage") else 0
        return sortie

    def _chercher(self, filtre: dict, quoi: str, personnes: bool = True):
        """Recherche d'Immich en forme structurée (`filter` + `cursor`, v3.2 et suivantes, donc Immich 3.4 et 4.0) :
        aucun champ à plat déconseillé, la corbeille est écartée explicitement, pages suivies par `nextCursor`."""
        filtre = {**filtre, "trashedAt": {"eq": None}}
        curseur = None
        while True:
            corps = {"filter": filtre, "size": 1000}
            if personnes:
                corps["withPeople"] = True
            if curseur:
                corps["cursor"] = curseur
            r = self._lire("/search/metadata", quoi, corps=corps).json()
            yield from r["assets"]["items"]
            curseur = r["assets"].get("nextCursor")
            if not curseur:
                return

    def photos_de(self, personne: str):
        """Toutes les photos et vidéos visibles où la personne est reconnue."""
        yield from self.photos_ensemble([personne])

    def photos_ensemble(self, personnes: list[str]):
        """Les photos où toutes ces personnes sont reconnues ensemble (`all` : intersection)."""
        yield from self._chercher({"personIds": {"all": list(personnes)}}, "la lecture des photos d'une personne")

    def photos_entre(self, personne: str, apres: str, avant: str):
        """0.29 : les photos et vidéos où la personne est reconnue, prises entre deux instants (ISO 8601, UTC :
        `takenAt` gte/lte, bornes comprises comme les anciens `takenAfter`, `takenBefore`). Une lecture, comme `photos_de`."""
        yield from self._chercher({"personIds": {"all": [personne]}, "takenAt": {"gte": apres, "lte": avant}},
                                  "la lecture des photos d'un séjour")

    def photo(self, photo: str) -> dict | None:
        """0.29 : une photo avec les personnes reconnues dessus (GET /assets/{id}) ; None si Immich ne la connaît pas."""
        try:
            r = self.client.get(f"/assets/{photo}")
        except httpx.HTTPError as exc:
            raise ErreurImmich(f"Immich injoignable pendant la lecture d'une photo ({exc.__class__.__name__}).") from exc
        if r.status_code == 404:
            return None
        if r.status_code in (401, 403):
            raise ErreurImmich(f"Immich refuse la lecture d'une photo : la clé d'API de Sillage n'en a pas le droit ({r.status_code}).")
        if r.status_code >= 400:
            raise ErreurImmich(f"Immich a refusé la lecture d'une photo ({r.status_code}).")
        return r.json()

    def etiquettes(self) -> list[dict]:
        """0.14 : tous les tags d'Immich ({id, value}) : pour retrouver ceux que Millésime pose sur les scans."""
        return self._lire("/tags", "la lecture des tags").json()

    def ids_du_tag(self, tag: str) -> list[str]:
        """0.14 : les identifiants des photos qui portent ce tag (une recherche, donc une lecture)."""
        return [a["id"] for a in self._chercher({"tagIds": {"any": [tag]}}, "la lecture des photos d'un tag", personnes=False)]

    def album_de(self, photo: str) -> str:
        """Le nom du premier album qui contient la photo ; vide si elle n'est dans aucun."""
        albums = self._lire("/albums", "la lecture des albums d'une photo", assetId=photo).json()
        return albums[0].get("albumName", "") if albums else ""

    def album_complet(self, photo: str, limite: int = 600) -> dict | None:
        """0.12 : le premier album qui contient la photo, avec ses photos (les plus anciennes d'abord) ; None sans album."""
        albums = self._lire("/albums", "la lecture des albums d'une photo", assetId=photo).json()
        if not albums:
            return None
        a = self._lire(f"/albums/{albums[0]['id']}", "la lecture d'un album").json()
        actifs = [x for x in a.get("assets") or [] if not x.get("isTrashed") and x.get("visibility", "timeline") != "hidden"]
        actifs.sort(key=lambda x: x.get("localDateTime") or x.get("fileCreatedAt") or "")
        return {"id": a.get("id", ""), "nom": a.get("albumName", ""), "total": len(actifs),
                "photos": [{"id": x["id"], "video": x.get("type") == "VIDEO", "checksum": x.get("checksum") or "",
                            "personnes": [p.get("id") for p in x.get("people") or []]} for x in actifs[:limite]]}

    def flux(self, chemin: str, quoi: str, entetes: dict[str, str]) -> httpx.Response:
        """0.10 : une vidéo, lue par morceaux (l'en-tête Range du navigateur est transmis). À fermer après usage."""
        try:
            r = self.client.send(self.client.build_request("GET", chemin, headers=entetes), stream=True)
        except httpx.HTTPError as exc:
            raise ErreurImmich(f"Immich injoignable pendant {quoi} ({exc.__class__.__name__}).") from exc
        if r.status_code >= 400:
            r.close()
            if r.status_code in (401, 403):
                raise ErreurImmich(f"Immich refuse {quoi} : la clé d'API de Sillage n'en a pas le droit ({r.status_code}).")
            raise ErreurImmich(f"Immich a refusé {quoi} ({r.status_code}).")
        return r

    def image(self, chemin: str, quoi: str, **params) -> tuple[bytes, str]:
        r = self._lire(chemin, quoi, **params)
        return r.content, r.headers.get("content-type", "image/jpeg")
