"""
Datos estáticos de League of Legends (Data Dragon + CommunityDragon),
descargados una vez y cacheados en disco. No requiere clave de API.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

APP_NAME = "lol-build-assistant"
DD_BASE = "https://ddragon.leagueoflegends.com/cdn"
CD_PERKS = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/{loc}/v1/perks.json"

# Campeones cuyo daño es mayormente mágico aunque Data Dragon no los
# etiquete como "Mage" (heurística para ajustar fragmentos vs composición).
AP_OVERRIDES = {
    "Akali", "Amumu", "Blitzcrank", "Braum", "Diana", "Elise", "Evelynn",
    "Fiddlesticks", "Gragas", "Katarina", "Kennen", "Malphite", "Maokai",
    "Mordekaiser", "Nautilus", "NunuWillump", "Ornn", "Rakan", "Rell",
    "RenataGlasc", "Rumble", "Sejuani", "Singed", "Swain", "Sylas",
    "TahmKench", "Thresh", "Vladimir", "Yuumi", "Zac",
}

# Nombres de fragmentos de estadística (respaldo si falla CommunityDragon).
SHARD_NAMES_ES = {
    5001: "Salud progresiva", 5002: "Armadura", 5003: "Resistencia mágica",
    5005: "Vel. de ataque", 5007: "Celeridad de hab.",
    5008: "Fuerza adaptativa", 5010: "Vel. de movimiento", 5011: "Salud",
    5012: "Resistencias progresivas", 5013: "Tenacidad y anti-ralentización",
}


class StaticDataError(RuntimeError):
    pass


def cache_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP_NAME, "cache")
    os.makedirs(d, exist_ok=True)
    return d


def http_get_json(url: str, timeout: float = 20.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (LoLBuildAssistant/1.0; uso personal)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _disk_cached(path: str, fetch, ttl: float | None = None):
    """Devuelve el JSON cacheado en `path`; lo descarga si falta o expiró."""
    if os.path.exists(path):
        if ttl is None or time.time() - os.path.getmtime(path) < ttl:
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    data = fetch()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass
    return data


class StaticData:
    """Nombres e íconos de campeones, objetos, runas, hechizos y fragmentos."""

    def __init__(self, locale: str = "es_ES"):
        self.locale = None
        errors = []
        for cand in (locale, "es_ES", "en_US"):
            try:
                self._load(cand)
                self.locale = cand
                return
            except Exception as e:
                errors.append(f"{cand}: {e}")
        raise StaticDataError(" | ".join(errors))

    def _load(self, locale: str):
        version = http_get_json("https://ddragon.leagueoflegends.com/api/versions.json")[0]
        self.version = version
        base = f"{DD_BASE}/{version}/data/{locale}"

        champs = _disk_cached(
            os.path.join(cache_dir(), f"dd_{version}_champion_{locale}.json"),
            lambda: http_get_json(f"{base}/champion.json"))
        items = _disk_cached(
            os.path.join(cache_dir(), f"dd_{version}_item_{locale}.json"),
            lambda: http_get_json(f"{base}/item.json"))
        runes = _disk_cached(
            os.path.join(cache_dir(), f"dd_{version}_runes_{locale}.json"),
            lambda: http_get_json(f"{base}/runesReforged.json"))
        sums = _disk_cached(
            os.path.join(cache_dir(), f"dd_{version}_summoner_{locale}.json"),
            lambda: http_get_json(f"{base}/summoner.json"))

        self.champions: dict[int, dict] = {}
        for c in champs["data"].values():
            self.champions[int(c["key"])] = {
                "dd_id": c["id"],          # p. ej. "MonkeyKing"
                "name": c["name"],
                "slug": c["id"].lower(),   # slug que usa Lolalytics
                "tags": c.get("tags", []),
            }

        self.item_names: dict[int, str] = {
            int(k): v["name"] for k, v in items["data"].items()}

        self.rune_names: dict[int, str] = {}
        self.rune_icons: dict[int, str] = {}
        self.rune_tree: dict[int, int] = {}
        self.tree_names: dict[int, str] = {}
        self.tree_icons: dict[int, str] = {}
        for tree in runes:
            self.tree_names[tree["id"]] = tree["name"]
            self.tree_icons[tree["id"]] = tree.get("icon", "")
            for slot in tree["slots"]:
                for r in slot["runes"]:
                    self.rune_names[r["id"]] = r["name"]
                    self.rune_icons[r["id"]] = r.get("icon", "")
                    self.rune_tree[r["id"]] = tree["id"]

        self.sum_names: dict[int, str] = {}
        self.sum_icons: dict[int, str] = {}
        for v in sums["data"].values():
            key = int(v["key"])
            self.sum_names[key] = v["name"]
            img = (v.get("image") or {}).get("full", "")
            if img:
                self.sum_icons[key] = img

        self.shard_names: dict[int, str] = dict(SHARD_NAMES_ES)
        self.shard_icons: dict[int, str] = {}
        try:
            loc = locale.lower() if len(locale) == 5 else "default"
            perks = _disk_cached(
                os.path.join(cache_dir(), f"cd_perks_{loc}.json"),
                lambda: http_get_json(CD_PERKS.format(loc=loc)),
                ttl=7 * 86400)
            for p in perks:
                if 5000 <= p["id"] < 8100:
                    self.shard_names[p["id"]] = p["name"]
                    # '/lol-game-data/assets/v1/perk-images/...' →
                    # 'perk-images/...' (rutas públicas del CDN de DDragon)
                    ip = (p.get("iconPath") or "").replace(
                        "/lol-game-data/assets/v1/", "")
                    if ip:
                        self.shard_icons[p["id"]] = ip
        except Exception:
            pass  # nos quedamos con el respaldo en español

    # ---------------- helpers ----------------

    def name(self, champ_key: int) -> str:
        c = self.champions.get(champ_key)
        return c["name"] if c else f"Campeón {champ_key}"

    def slug(self, champ_key: int):
        c = self.champions.get(champ_key)
        return c["slug"] if c else None

    def icon_url(self, champ_key: int):
        c = self.champions.get(champ_key)
        return f"{DD_BASE}/{self.version}/img/champion/{c['dd_id']}.png" if c else None

    def perk_image_url(self, icon_path: str) -> str:
        """URL de imágenes de runas/árboles/fragmentos (perk-images)."""
        return f"https://ddragon.leagueoflegends.com/cdn/img/{icon_path}"

    def item_icon_url(self, item_id: int) -> str:
        return f"{DD_BASE}/{self.version}/img/item/{item_id}.png"

    def spell_icon_url(self, image_full: str) -> str:
        return f"{DD_BASE}/{self.version}/img/spell/{image_full}"

    def damage_type(self, champ_key: int) -> str:
        """'AD', 'AP' o '?' — heurística simple para ajustar fragmentos."""
        c = self.champions.get(champ_key)
        if not c:
            return "?"
        if c["dd_id"] in AP_OVERRIDES:
            return "AP"
        if "Mage" in set(c["tags"]):
            return "AP"
        return "AD"
