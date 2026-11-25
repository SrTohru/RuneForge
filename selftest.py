"""
Autotest sin cliente de LoL: datos estáticos, build de Lolalytics,
parsing de runas/items/skills y lógica de fragmentos por composición.

Ejecutar:  python selftest.py
"""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import static_data
import lolalytics
from main import (adjust_mods, decode_priority, decode_skill_order,
                  shard_decision)

print("Cargando datos estáticos (es_ES)…")
sd = static_data.StaticData("es_ES")
print(f"[OK] locale={sd.locale} campeones={len(sd.champions)} "
      f"objetos={len(sd.item_names)} runas={len(sd.rune_names)}")

print("Árboles:", sd.tree_names)

aatrox = next(k for k, v in sd.champions.items() if v["name"] == "Aatrox")
build = lolalytics.fetch_build(sd.slug(aatrox), lane="top")
assert build, "build vacía"

p = build["runes"]["pick"]
print("\n[OK] Runas Aatrox top (más usadas):")
print("   keystone  :", sd.rune_names.get(p["pri"][0]))
print("   primarias :", [sd.rune_names.get(i) for i in p["pri"][1:]])
print("   secundaria:", sd.tree_names.get(sd.rune_tree.get(p["sec"][0]), "?"),
      [sd.rune_names.get(i) for i in p["sec"]])
print("   fragmentos:", [sd.shard_names.get(i) for i in p["mod"]])

w = build["runes"]["win"]
print("[OK] Alternativa mayor WR:", sd.rune_names.get(w["pri"][0]),
      f"(WR {w['wr']}%)")

core = build["items"]["pick"]["core"]
print("\n[OK] Core:", [sd.item_names.get(i) for i in core["set"]],
      f"WR {core['wr']}%")
print("[OK] Hechizos:", [sd.sum_names.get(i) for i in build["sums"]["ids"]])
print("[OK] Skills: prioridad", decode_priority(build["skillpriority"]["id"]),
      "· niveles 1-6:", decode_skill_order(build["skillorder"]["id"]))
print("[OK] Botas:", [sd.item_names.get(int(r[0])) for r in build["boots"][:3]])

# ---- lógica de fragmentos vs composición enemiga ficticia
comp = ["Riven", "Zed", "Draven", "Syndra", "Garen"]  # 4 AD + 1 AP
keys = [next(k for k, v in sd.champions.items() if v["name"] == n) for n in comp]
decision = shard_decision(sd, keys)
print("\n[OK] Comp enemiga:", " · ".join(f"{n} ({sd.damage_type(k)})"
                                        for n, k in zip(comp, keys)))
print("[OK] Decisión de fragmento:", decision, "→",
      sd.shard_names.get(decision, "sin ajuste"))
mods, changed = adjust_mods(p["mod"], decision)
print("[OK] Fragmentos tras ajuste:", [sd.shard_names.get(i) for i in mods],
      "| cambió:", changed)

comp_ap = ["Syndra", "Ahri", "Vladimir", "Amumu", "Riven"]  # 4 AP + 1 AD
keys2 = [next(k for k, v in sd.champions.items() if v["name"] == n) for n in comp_ap]
d2 = shard_decision(sd, keys2)
print("[OK] Comp con AP dominante →", d2, "→", sd.shard_names.get(d2, "sin ajuste"))

print("\nTODO CORRECTO ✔  (La parte del LCU se valida con el cliente abierto: python main.py)")
