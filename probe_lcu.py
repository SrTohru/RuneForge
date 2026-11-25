"""probe_lcu.py — mapa de endpoints de la LCU (estado actual del cliente)."""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import lcu

c = lcu.LCU()
assert c._from_process(), "sin credenciales del proceso"
print(f"puerto={c.port}\n")

ENDPOINTS = [
    "/lol-summoner/v1/current-summoner",
    "/lol-gameflow/v1/phase",
    "/lol-gameflow/v1/session",
    "/lol-champ-select/v1/session",
    "/lol-perks/v1/pages",
    "/lol-perks/v1/currentpage",
    "/lol-perks/v1/inventory",
    "/lol-lobby/v2/lobby",
    "/riotclient/region-locale",
    "/lol-item-sets/v1/item-sets/1/sets",
    "/lol-login/v1/session",
]
for e in ENDPOINTS:
    try:
        st, d = c.request("GET", e)
        txt = str(d).replace("\n", " ")
        print(f"  HTTP {st}  {e}\n           → {txt[:100]}")
    except lcu.LcuError as ex:
        print(f"  ERROR   {e}\n           → {ex}")
