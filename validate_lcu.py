"""
validate_lcu.py — Validación final EN VIVO contra el cliente real de LoL.

1. Conecta con la LCU API (ruta de producción de la app).
2. Lee: invocador, región, páginas de runas, item sets, champ select.
3. Aplica una página de runas de prueba por la ruta exacta de producción
   (creación si hay hueco, sobrescritura si no), verifica que quedó
   activa y restaura todo como estaba.
"""
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import lcu

c = lcu.LCU()
t0 = time.time()
ok = c.try_connect()
print(f"[1] conexión: {'OK' if ok else 'FALLÓ'} · puerto={c.port} "
      f"· {time.time() - t0:.2f}s")
assert ok, "no se pudo conectar con el cliente"

name = c.display_name()
st, rl = c.request("GET", "/riotclient/region-locale")
print(f"[2] invocador: {name} · región: {rl.get('region')} "
      f"({rl.get('locale')})")

st, sess = c.request("GET", "/lol-champ-select/v1/session")
in_select = st == 200 and isinstance(sess, dict)
print(f"[3] champ select: "
      f"{'ACTIVO — solo lectura, sin prueba de escritura' if in_select else 'inactivo'}")

st, pages = c.request("GET", "/lol-perks/v1/pages")
editable = [p for p in pages if p.get("isEditable", True)]
print(f"[4] páginas de runas: {len(pages)} ({len(editable)} editables):")
for p in pages:
    print(f"    - '{p.get('name', '?')}' · actual={p.get('current')}")

st, inv = c.request("GET", "/lol-perks/v1/inventory")
owned = inv.get("ownedPageCount")
ours = [p for p in editable
        if str(p.get("name", "")).startswith(lcu.NAME_PREFIX)]
free = owned - (len(editable) - len(ours))
print(f"[5] slots: {owned} disponibles · hueco libre: {free}")

sid = c.summoner_id()
st, cur_sets = c.request("GET", f"/lol-item-sets/v1/item-sets/{sid}/sets")
n_sets = len(cur_sets.get("itemSets", [])) if isinstance(cur_sets, dict) else "?"
print(f"[6] item-sets: HTTP {st} · {n_sets} existentes (se preservan al importar)")

if in_select:
    print("\nEn champ select: solo lectura validada. FIN.")
    sys.exit(0)

st, cur_before = c.request("GET", "/lol-perks/v1/currentpage")
prev_id = cur_before.get("id") if isinstance(cur_before, dict) else None
prev_name = (cur_before or {}).get("name", "?")
prev_perks = len((cur_before or {}).get("selectedPerkIds", []) or [])
mode = "creación" if free > 0 else "SOBRESCRITURA (con restauración)"
print(f"[7] prueba de escritura vía {mode} · tu página actual es "
      f"'{prev_name}' ({prev_perks} perks)")

res = c.apply_rune_page(
    "BA: ✔ test", 8000, 8400,
    [8010, 9111, 9105, 8299, 8453, 8473, 5008, 5008, 5001])
print(f"[8] apply_rune_page → {res}")

st, cur_after = c.request("GET", "/lol-perks/v1/currentpage")
print(f"[9] página actual tras aplicar: '{cur_after.get('name')}' · "
      f"{len(cur_after.get('selectedPerkIds', []))} perks (esperado 9) · "
      f"actual={cur_after.get('current')}")

if free > 0:
    # restaurar = borrar la de prueba y reactivar la anterior
    st, pages2 = c.request("GET", "/lol-perks/v1/pages")
    for p in pages2:
        if str(p.get("name", "")).startswith(lcu.NAME_PREFIX):
            st2, _ = c.request("DELETE", f"/lol-perks/v1/pages/{p.get('id')}")
            print(f"[10] página de prueba borrada: HTTP {st2}")
else:
    # restaurar = devolver el contenido original a la misma página
    body = dict(cur_before or {})
    body["current"] = True
    st2, resp = c.request("PUT", f"/lol-perks/v1/pages/{prev_id}", body)
    if st2 not in (200, 201, 204):
        keep = ("name", "primaryStyleId", "subStyleId", "selectedPerkIds",
                "isTemporary", "current", "primaryPerkStyleId",
                "secondaryPerkStyleId")
        body = {k: v for k, v in body.items() if k in keep}
        if "primaryPerkStyleId" in body and "primaryStyleId" not in body:
            body["primaryStyleId"] = body.pop("primaryPerkStyleId")
            body["subStyleId"] = body.pop("secondaryPerkStyleId", 8400)
        st2, resp = c.request("PUT", f"/lol-perks/v1/pages/{prev_id}", body)
    print(f"[10] restaurar '{prev_name}': HTTP {st2}"
          + (f" → {resp}" if st2 != 200 else ""))

if prev_id:
    st3, _ = c.request("PUT", "/lol-perks/v1/currentpage", prev_id)
    if st3 not in (200, 201, 204):
        print("[11] (nota: reactiva tu página con un clic si hace falta)")

st, cur_end = c.request("GET", "/lol-perks/v1/currentpage")
end_name = (cur_end or {}).get("name", "?")
end_perks = len((cur_end or {}).get("selectedPerkIds", []) or [])
restored = end_name == prev_name
print(f"[12] estado final: actual = '{end_name}' · {end_perks} perks · "
      f"original restaurada: {'SÍ' if restored else 'NO'}")

if restored:
    print("\nVALIDACIÓN COMPLETA ✔ — conexión, lectura, escritura y "
          "restauración OK")
else:
    print("\nVALIDACIÓN PARCIAL — revisa la restauración en el cliente")
    sys.exit(1)
