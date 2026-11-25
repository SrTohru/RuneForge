"""
Cliente para los endpoints JSON públicos (no oficiales) de Lolalytics.
Endpoint: https://a1.lolalytics.com/mega/  con  ep=build-full
Puede cambiar sin aviso; todo se cachea en disco por si acaso.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse

import static_data

BASE = "https://a1.lolalytics.com/mega/"


def parse_build(raw: dict):
    """Convierte el JSON crudo de Lolalytics en un dict normalizado."""
    try:
        h = raw.get("header") or {}
        s = raw.get("summary") or {}
        pick = s.get("pick") or {}
        win = s.get("win") or {}

        def page(r):
            st = r.get("set") or {}
            return {"pri": st.get("pri") or [], "sec": st.get("sec") or [],
                    "mod": st.get("mod") or [], "wr": r.get("wr"), "n": r.get("n")}

        def items(it):
            return {"start": it.get("start") or {},
                    "core": it.get("core") or {},
                    "item4": (it.get("item4") or [])[:3],
                    "item5": (it.get("item5") or [])[:3],
                    "item6": (it.get("item6") or [])[:3]}

        pick_page = page(pick.get("runes") or {})
        if not pick_page["pri"]:
            return None

        return {
            "valid": bool((raw.get("response") or {}).get("valid", True)),
            "cid": h.get("cid"), "lane": h.get("lane"), "queue": h.get("queue"),
            "n": h.get("n"), "wr": h.get("wr"), "pr": h.get("pr"),
            "tier": h.get("tier"), "rank": h.get("rank"),
            "rank_total": h.get("rankTotal"),
            "runes": {"pick": pick_page, "win": page(win.get("runes") or {})},
            "items": {"pick": items(pick.get("items") or {}),
                      "win": items(win.get("items") or {})},
            "boots": (raw.get("boots") or [])[:4],
            "start_alt": (raw.get("startSet") or [])[:3],
            "skillpriority": pick.get("skillpriority") or {},
            "skillorder": pick.get("skillorder") or {},
            "sums": pick.get("sums") or {},
        }
    except Exception:
        return None


def fetch_build(slug: str, lane: str | None = None, tier: str = "all",
                queue: str = "420", region: str = "all", window: str = "30",
                ttl: float = 3 * 3600):
    """Descarga (con caché en disco de 3 h) la build de un campeón/lane/elo.

    Devuelve el dict de parse_build() o None si Lolalytics no tiene datos.
    Lanza ConnectionError si no hay red y tampoco caché.
    """
    key = f"{slug}_{lane or 'any'}_{tier}_{queue}"
    path = os.path.join(static_data.cache_dir(), "la", f"{key}.json")

    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        try:
            with open(path, encoding="utf-8") as f:
                b = parse_build(json.load(f))
                if b:
                    return b
        except Exception:
            pass

    params = {"ep": "build-full", "c": slug, "tier": tier, "queue": queue,
              "patch": window, "region": region, "p": "d", "v": "1"}
    if lane:
        params["lane"] = lane
    url = BASE + "?" + urllib.parse.urlencode(params)

    err = None
    for attempt in range(2):
        try:
            data = static_data.http_get_json(url, timeout=25)
        except Exception as e:
            err = e
            time.sleep(1.0 + attempt)
            continue
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass
        return parse_build(data)

    # Sin red: aceptamos caché vieja antes que fallar
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return parse_build(json.load(f))
        except Exception:
            pass
    raise ConnectionError(f"Lolalytics no respondió ({err})")
