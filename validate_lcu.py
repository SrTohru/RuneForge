"""
validate_lcu.py — Validación EN VIVO no destructiva contra el cliente.

1. Conecta con la LCU API (ruta de producción de la app).
2. Lee: invocador, región, páginas, item sets, champ select.
3. Aplica una página de prueba por la ruta exacta de producción y
   restaura TODO según el modo usado:
   - 'actualizada'  → tu página 'BA:' previa recupera su contenido
   - 'creada'       → la página de prueba se borra
   - 'sobrescrita'  → tu página actual previa recupera su contenido
"""
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import lcu

TEST_PERKS = [8010, 9111, 9105, 8299, 8453, 8473, 5008, 5008, 5001]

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
      f"{'ACTIVO — sin prueba de escritura' if in_select else 'inactivo'}")

st, pages = c.request("GET", "/lol-perks/v1/pages")
real = [p for p in pages if not p.get("isTemporary")]
print(f"[4] páginas de runas: {len(pages)} "
      f"({len(real)} permanentes):")
for p in pages:
    print(f"    - '{p.get('name', '?')}' · actual={p.get('current')} "
          f"· temporal={p.get('isTemporary')}")

st, cur_before = c.request("GET", "/lol-perks/v1/currentpage")
prev = cur_before if isinstance(cur_before, dict) else None
prev_name = (prev or {}).get("name", "?")
ours_before = [p for p in real
               if p.get("isEditable", True)
               and str(p.get("name", "")).startswith(lcu.NAME_PREFIX)]
had_ours = ours_before[0] if ours_before else None
print(f"[5] página 'BA:' previa: "
      f"'{had_ours.get('name') if had_ours else '(ninguna)'}' · "
      f"actual antes del test: '{prev_name}'")

sid = c.summoner_id()
st, cur_sets = c.request("GET", f"/lol-item-sets/v1/item-sets/{sid}/sets")
n_sets = len(cur_sets.get("itemSets", [])) if isinstance(cur_sets, dict) else "?"
print(f"[6] item-sets: HTTP {st} · {n_sets} existentes (se preservan)")

if in_select:
    print("\nEn champ select: solo lectura validada. FIN.")
    sys.exit(0)

res = c.apply_rune_page("BA: ✔ test", 8000, 8400, TEST_PERKS)
print(f"[7] apply_rune_page → {res}")

st, cur_after = c.request("GET", "/lol-perks/v1/currentpage")
print(f"[8] página actual tras aplicar: '{cur_after.get('name')}' · "
      f"{len(cur_after.get('selectedPerkIds', []))} perks (esperado 9) · "
      f"actual={cur_after.get('current')}")


def put_back(page, label):
    body = dict(page or {})
    body["current"] = True
    st2, resp = c.request("PUT", f"/lol-perks/v1/pages/{page['id']}", body)
    if st2 not in (200, 201, 204):
        keep = ("name", "primaryStyleId", "subStyleId", "selectedPerkIds",
                "isTemporary", "current", "primaryPerkStyleId",
                "secondaryPerkStyleId")
        body = {k: v for k, v in body.items() if k in keep}
        if "primaryPerkStyleId" in body and "primaryStyleId" not in body:
            body["primaryStyleId"] = body.pop("primaryPerkStyleId")
            body["subStyleId"] = body.pop("secondaryPerkStyleId", 8400)
        st2, resp = c.request("PUT", f"/lol-perks/v1/pages/{page['id']}", body)
    print(f"[9] restaurar {label}: HTTP {st2}"
          + (f" → {resp}" if st2 not in (200, 201, 204) else ""))
    return st2 in (200, 201, 204)


mode = res.get("mode")
if mode == "actualizada" and had_ours:
    put_back(had_ours, f"'{had_ours.get('name')}' (contenido previo)")
elif mode == "creada":
    st, pages2 = c.request("GET", "/lol-perks/v1/pages")
    for p in pages2:
        if str(p.get("name", "")).startswith(lcu.NAME_PREFIX) \
                and p.get("name") != prev_name:
            st2, _ = c.request("DELETE", f"/lol-perks/v1/pages/{p.get('id')}")
            print(f"[9] página de prueba borrada: HTTP {st2}")
    if prev and prev.get("id") and not had_ours:
        c.request("PUT", "/lol-perks/v1/currentpage", prev.get("id"))
        print(f"[9] reactivada '{prev_name}' como actual")
elif mode == "sobrescrita" and prev:
    put_back(prev, f"'{prev_name}' (contenido previo)")

st, cur_end = c.request("GET", "/lol-perks/v1/currentpage")
end_name = (cur_end or {}).get("name", "?")
restored = end_name == prev_name
print(f"[10] estado final: actual = '{end_name}' · "
      f"original restaurada: {'SÍ' if restored else 'NO'}")

if restored:
    print("\nVALIDACIÓN COMPLETA ✔ — conexión, lectura, escritura y "
          "restauración no destructiva OK")
else:
    print("\nVALIDACIÓN PARCIAL — revisa la restauración en el cliente")
    sys.exit(1)
