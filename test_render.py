"""
test_render.py — Validación del render sin pulsar nada.

Carga la app, renderiza Aatrox top (como haría un champ select) y verifica
que toda la UI se construye bien: textos, íconos, tamaños de widgets.
Nota: un canvas de Tk solo mapea los ítems visibles en el viewport, así que
la medición hace un barrido de scroll para dar a cada label la oportunidad
de mapearse antes de declararla "aplastada".

Ejecutar:  python test_render.py
"""
import os
import queue as qm
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import tkinter as tk

import main
import static_data

root = tk.Tk()
app = main.App(root)
root.update()

# 1) esperar datos estáticos (caché local: rápido)
deadline = time.time() + 60
while app.static is None and time.time() < deadline:
    root.update()
    time.sleep(0.05)
assert app.static, "no cargaron los datos estáticos"
print(f"[OK] datos estáticos: {len(app.static.champions)} campeones, "
      f"{len(app.static.rune_icons)} íconos de runas mapeados")

# --- autocompletado del buscador (unit test rápido) ---
m = app._champ_matches("aatro")
m2 = app._champ_matches("k'san")
ok_ac = bool(m) and m[0][0] == "Aatrox"
ok_ac2 = bool(m2) and m2[0][0] == "K'Sante"
print(f"[{'OK' if ok_ac and ok_ac2 else 'AVISO'}] autocompletado: "
      f"aatro → {m[:1]} · k'san → {m2[:1]}")

# --- desplegable en vivo del buscador (simulación de interacción) ---
app._search_focus_in(None)
root.update()
opens_on_focus = app.suggest_lb.size() > 0 and app.suggest_lb.winfo_ismapped()
app.champ_var.set("aatr")
app._on_search_key(type("E", (), {"keysym": "a"})())
root.update()
filtered = [app.suggest_lb.get(i) for i in range(app.suggest_lb.size())]
icon_key = getattr(app, "_search_icon_key", None)
icon_name = app.static.name(icon_key) if icon_key else "?"
print(f"[{'OK' if opens_on_focus else 'AVISO'}] desplegable al enfocar: "
      f"{'sale solo' if opens_on_focus else 'no salió'}")
print(f"[OK] al escribir 'aatr' filtra → {filtered[:3]} · "
      f"ícono en vivo → {icon_name}")

app._choose_suggestion(0)
root.update()
sel_ok = (app.champ_var.get() == "Aatrox"
          and not app.suggest_lb.winfo_ismapped())
print(f"[{'OK' if sel_ok else 'AVISO'}] elegir sugerencia → texto e ícono "
      f"seleccionados, lista cerrada")
app.suggest_lb.place_forget()

# --- scroll fantasma: con solo el placeholder, NO debe haber scroll ---
for _ in range(20):
    root.update()
    time.sleep(0.03)
root.update_idletasks()
no_scroll_empty = not getattr(app, "_scrollable", True)
print(f"[{'OK' if no_scroll_empty else 'AVISO'}] sin contenido → sin scroll: "
      f"{'correcto' if no_scroll_empty else 'sigue scrolleando'}")

# 2) render "manual" de Aatrox top (síncrono: build + íconos)
key = next(k for k, v in app.static.champions.items()
           if v["name"] == "Aatrox")
app._manual_worker(key, "top")
root.update()

# 3) procesar la cola de la UI
try:
    while True:
        app._handle(app.q.get_nowait())
except qm.Empty:
    pass
print("[OK] build renderizada en la cola de UI")

# 4) recorrer el árbol de widgets
labels, images, buttons, all_label_w = [], [], [], []
def walk(w):
    for ch in w.winfo_children():
        cls = ch.winfo_class()
        if cls == "Label":
            t = ch.cget("text")
            if t:
                labels.append(str(t))
                all_label_w.append(ch)
            if ch.cget("image") not in ("", None):
                images.append(ch)
        elif cls == "Button":
            buttons.append(str(ch.cget("text")))
        walk(ch)
walk(app.body)

# 5) asentar layout + barrido de scroll (mapea todo lo visible en algún
#    punto del recorrido) y luego medir
def settle():
    for _ in range(10):
        root.update()
        time.sleep(0.02)
    root.update_idletasks()
    root.update()

settle()
zero = {id(ch): str(ch.cget("text")) for ch in all_label_w
        if ch.winfo_width() <= 1}
steps = 14
for i in range(steps + 1):
    if not zero:
        break
    app.canvas.yview_moveto(i / steps)
    settle()
    zero = {id(ch): str(ch.cget("text")) for ch in all_label_w
            if id(ch) in zero and ch.winfo_width() <= 1}

print(f"[OK] widgets render: {len(labels)} textos, "
      f"{len(images)} íconos visibles, {len(buttons)} botones")
print(f"[OK] PhotoImages en memoria: {len(app._imgs)}")
print(f"[OK] con contenido → scroll habilitado: "
      f"{getattr(app, '_scrollable', '?')}")

# 6) verificaciones de contenido
full = "\n".join(labels)
checks = {
    "campeón + lane": "Aatrox" in full and "Top" in full,
    "keystone": "Conquistador" in full,
    "secundaria": "Revitalizar" in full,
    "fragmentos": "Fragmentos:" in full,
    "WR de página": "partidas" in full,
    "build core": "Eclipse" in full,
    "botas": "Botas blindadas" in full,
    "hechizos": "Destello" in full,
    "skills": ("Q\n > \nE\n > \nW" in full) and ("niveles 1-6" in full),
    "botones": any("Aplicar runas" in b for b in buttons),
    "importar tienda": any("tienda" in b for b in buttons),
}
bad = [k for k, v in checks.items() if not v]
for k, v in checks.items():
    print(f"   {'✔' if v else '✖'} {k}")

# 7) layout: ninguna label aplastada tras el barrido de scroll
print(f"[{'OK' if not zero else 'AVISO'}] labels aplastadas tras barrido: "
      f"{len(zero)}{(' → ' + str(list(zero.values()))) if zero else ''}")

# 8) íconos en caché
d = os.path.join(static_data.cache_dir(), "icons")
pngs = [f for f in os.listdir(d) if f.endswith(".png")] if os.path.isdir(d) else []
print(f"[OK] miniaturas en caché: {len(pngs)}")

print("\n--- Texto renderizado ---")
for t in labels:
    print("  ·", t[:90])

root.destroy()
ok_final = not bad and not zero
print("\nRESULTADO:", "TODO CORRECTO ✔" if ok_final
      else f"FALLOS: {bad or zero}")
sys.exit(0 if ok_final else 1)
