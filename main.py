"""
Runeforge — builds y runas recomendadas de League of Legends (uso personal;
no respaldado por Riot Games).

- Detecta tu campeón en champ select (vía LCU API del cliente).
- Descarga la build recomendada desde Lolalytics (más usada + alternativa
  con mayor winrate), con íconos reales del juego (Data Dragon).
- Aplica las runas automáticamente al cliente, ajustando el fragmento
  defensivo según el daño (AD/AP) del equipo enemigo.
- Muestra items, skills y hechizos; opcionalmente importa la build a la
  tienda de objetos del juego (item sets).

Ejecutar:  python main.py   (o el acceso directo "Runeforge")
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import queue
import sys
import threading
import time
import traceback
import unicodedata
import urllib.request

import tkinter as tk
from tkinter import ttk

import lolalytics
import lcu
import static_data

APP_TITLE = "Runeforge"
PAGE_PREFIX = lcu.NAME_PREFIX

# LCU assignedPosition -> lane de Lolalytics
LCU_LANES = {"top": "top", "jungle": "jungle", "middle": "middle",
             "bottom": "bottom", "utility": "support"}
LANE_LABELS = {"top": "Top", "jungle": "Selva", "middle": "Mid",
               "bottom": "Bot", "support": "Soporte"}
MANUAL_LANES = {"Auto": None, "Top": "top", "Selva": "jungle",
                "Mid": "middle", "Bot": "bottom", "Soporte": "support"}
TIERS = ["all", "iron", "bronze", "silver", "gold", "platinum", "emerald",
         "diamond", "master", "grandmaster", "challenger",
         "gold_plus", "platinum_plus", "emerald_plus", "diamond_plus",
         "master_plus"]

DEFENSIVE_SHARDS = {5001, 5002, 5003, 5012}  # válidos en la fila defensiva

# Paleta estilo Hextech (cliente de LoL)
C_BG = "#060b14"; C_PANEL = "#0a1428"; C_CARD = "#0d1826"; C_CHIP = "#13263a"
C_CARD2 = "#1a3450"  # hover de chips/selectores
C_BD = "#27415c"; C_BD_GOLD = "#4a3f22"
C_TEXT = "#f0e6d2"; C_MUTED = "#8ea3b8"
C_GOLD = "#c8aa6e"; C_GOLD_B = "#f0c674"; C_DARK = "#081018"
C_OK = "#43d17a"; C_ERR = "#e84057"; C_WARN = "#f0c674"
C_AD = "#ff9f6b"; C_AP = "#7ec8ff"
SKILL_COLORS = {"Q": C_GOLD_B, "W": C_AP, "E": C_OK, "R": "#c07cf0"}


# ---------------------------------------------------------------------------
# Utilidades

def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def fmt_pct(x) -> str:
    return "—" if x is None else f"{x:.1f}%"


def fmt_n(x) -> str:
    if x is None:
        return "0"
    x = int(x)
    if x >= 1_000_000:
        return f"{x / 1_000_000:.2f}M"
    if x >= 1_000:
        return f"{x / 1_000:.1f}k"
    return str(x)


def decode_skill_order(order_id, levels: int = 6) -> str:
    m = {"1": "Q", "2": "W", "3": "E", "4": "R"}
    return " ".join(m.get(ch, "?") for ch in str(order_id)[:levels])


def decode_priority(prio: str) -> str:
    return " > ".join(dict.fromkeys(str(prio).upper()))


def tier_color(t: str | None) -> str:
    if not t:
        return C_MUTED
    return {"S": C_OK, "A": "#a3e635", "B": C_GOLD_B,
            "C": C_AD, "D": C_ERR}.get(str(t)[0].upper(), C_MUTED)


def shard_decision(static: static_data.StaticData,
                   enemy_keys: list[int]) -> int | None:
    """5002 (Armadura) / 5003 (RM) / None según el daño del equipo enemigo."""
    ad = ap = 0
    for k in enemy_keys:
        t = static.damage_type(k)
        if t == "AD":
            ad += 1
        elif t == "AP":
            ap += 1
    if ad >= 3 and ad > ap:
        return 5002
    if ap >= 3 and ap > ad:
        return 5003
    return None


def adjust_mods(mods: list, decision: int | None):
    """Cambia solo el fragmento de la fila defensiva. Devuelve (mods, cambió)."""
    if not decision or len(mods) != 3 or mods[2] not in DEFENSIVE_SHARDS:
        return list(mods), False
    m = list(mods)
    changed = m[2] != decision
    m[2] = decision
    return m, changed


class Settings(dict):
    PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
    DEFAULTS = {"tier": "all", "auto_runas": True, "auto_items": False,
                "locale": "es_ES", "last_install_dir": None}

    @classmethod
    def load(cls):
        d = dict(cls.DEFAULTS)
        try:
            with open(cls.PATH, encoding="utf-8") as f:
                loaded = json.load(f)
            d.update({k: v for k, v in loaded.items() if k in cls.DEFAULTS})
        except Exception:
            pass
        return cls(d)

    def save(self):
        try:
            with open(self.PATH, "w", encoding="utf-8") as f:
                json.dump(dict(self), f, ensure_ascii=False, indent=2)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Aplicación

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.settings = Settings.load()

        self.static: static_data.StaticData | None = None
        self.lcu = lcu.LCU()
        self.lcu_ok = False
        self._gf_cache: dict = {}
        self._next_lcu_try = 0.0

        self.builds: dict = {}
        self.builds_lock = threading.Lock()
        self.lcu_lock = threading.Lock()
        self._imgs: dict = {}          # íconos ya cargados en memoria
        self._champ_lookup: dict[str, int] = {}
        self._selected_champ_key: int | None = None
        self._suggest_keys: list = []
        self._champ_name_pairs: list = []
        self._norm_names: dict = {}
        self._search_icon_key = None
        self._suppress_focus_list = False
        self._poll_interval = 4.0      # adaptativo: 2 s en champ select
        self.search_button = None

        self._current = None           # (build, meta) mostrado
        self.session = None            # info de champ select
        self.last_sig = None
        self.applied = None            # (champ, decision) del último auto-apply
        self.manual_pick = False
        self._apply_status: dict[str, tk.Label] = {}
        self._apply_cards: dict[str, tk.Frame] = {}

        self._build_ui()
        threading.Thread(target=self._load_static, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        self.root.after(150, self._pump)

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        self.root.title(APP_TITLE)
        self.root.geometry("980x800")
        self.root.minsize(820, 640)
        self.root.configure(bg=C_BG)
        self._set_window_icon()

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", background=C_BG, foreground=C_TEXT,
                        font=("Segoe UI", 10))
        style.configure("Vertical.TScrollbar", background=C_CHIP,
                        troughcolor=C_BG, bordercolor=C_BG, arrowcolor=C_MUTED,
                        lightcolor=C_CHIP, darkcolor=C_CHIP)

        # ---- encabezado
        head = tk.Frame(self.root, bg=C_PANEL)
        head.pack(fill="x")
        h1 = tk.Frame(head, bg=C_PANEL)
        h1.pack(fill="x", padx=16, pady=(10, 6))
        logo = self._logo_image()
        if logo:
            tk.Label(h1, image=logo, bg=C_PANEL).pack(side="left", padx=(0, 8))
        tk.Label(h1, text="RUNEFORGE", bg=C_PANEL, fg=C_GOLD_B,
                 font=("Segoe UI", 16, "bold")).pack(side="left")
        tk.Label(h1, text="builds y runas · LoL", bg=C_PANEL, fg=C_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(8, 0), pady=(5, 0))
        self.client_var = tk.StringVar(value="○ Esperando el cliente de LoL…")
        self.client_label = tk.Label(h1, textvariable=self.client_var,
                                     bg=C_PANEL, fg=C_MUTED,
                                     font=("Segoe UI", 9))
        self.client_label.pack(side="right")
        tk.Frame(head, bg=C_GOLD, height=1).pack(fill="x")

        # ---- controles
        ctrl = tk.Frame(self.root, bg=C_BG)
        ctrl.pack(fill="x", padx=16, pady=(8, 0))

        self.auto_var = tk.BooleanVar(value=bool(self.settings["auto_runas"]))
        tk.Checkbutton(ctrl, text="Aplicar runas automáticamente",
                       variable=self.auto_var, bg=C_BG, fg=C_TEXT,
                       selectcolor=C_CHIP, activebackground=C_BG,
                       activeforeground=C_TEXT,
                       command=self._toggle_auto).pack(side="left")

        self.auto_items_var = tk.BooleanVar(value=bool(self.settings["auto_items"]))
        tk.Checkbutton(ctrl, text="Importar build a la tienda",
                       variable=self.auto_items_var, bg=C_BG, fg=C_TEXT,
                       selectcolor=C_CHIP, activebackground=C_BG,
                       activeforeground=C_TEXT,
                       command=self._toggle_auto_items).pack(side="left",
                                                             padx=(16, 0))

        tk.Label(ctrl, text="Elo:", bg=C_BG, fg=C_MUTED).pack(side="left",
                                                              padx=(16, 4))
        self.tier_var = tk.StringVar(value=self.settings["tier"])
        self._dark_option(ctrl, self.tier_var, TIERS, width=11,
                          cmd=self._on_tier_change).pack(side="left")
        tk.Label(ctrl, text="Fuente: Lolalytics · últimos 30 días", bg=C_BG,
                 fg=C_MUTED).pack(side="right")

        # ---- línea de champ select
        self.sess_var = tk.StringVar(
            value="Fuera de champ select — la app reacciona sola al entrar a "
                  "selección.")
        tk.Label(self.root, textvariable=self.sess_var, bg=C_BG, fg=C_MUTED,
                 font=("Segoe UI", 10), anchor="w").pack(fill="x", padx=18,
                                                         pady=(8, 0))

        # ---- búsqueda manual (con autocompletado + ícono del campeón)
        search = tk.Frame(self.root, bg=C_BG)
        search.pack(fill="x", padx=16, pady=(8, 0))
        tk.Label(search, text="Buscar:", bg=C_BG,
                 fg=C_MUTED).pack(side="left")
        self.search_icon_label = tk.Label(search, bg=C_BG)
        self.search_icon_label.pack(side="left", padx=(6, 4))
        self.champ_var = tk.StringVar()
        self.champ_entry = tk.Entry(
            search, textvariable=self.champ_var, width=22, bd=0,
            relief="flat", bg=C_CHIP, fg=C_TEXT, insertbackground=C_TEXT,
            highlightthickness=1, highlightbackground=C_BD,
            highlightcolor=C_GOLD, font=("Segoe UI", 11))
        self.champ_entry.pack(side="left", ipady=5, padx=(0, 10))
        self.champ_entry.bind("<KeyRelease>", self._on_search_key)
        self.champ_entry.bind("<Down>", self._search_focus_list)
        self.champ_entry.bind("<Return>", lambda e: self._choose_suggestion())
        self.champ_entry.bind("<Escape>",
                              lambda e: self.suggest_lb.place_forget())
        self.champ_entry.bind("<FocusOut>", self._search_focus_out)
        self.champ_entry.bind("<FocusIn>", self._search_focus_in)

        tk.Label(search, text="Rol:", bg=C_BG, fg=C_MUTED).pack(side="left",
                                                                 padx=(0, 4))
        self.lane_var = tk.StringVar(value="Auto")
        self._dark_option(search, self.lane_var,
                          list(MANUAL_LANES.keys()), width=8).pack(side="left")
        self.search_button = self._gold_button(search, "Ver build",
                                               self._on_manual)
        self.search_button.pack(side="left", padx=10)

        # lista flotante de sugerencias del autocompletado
        self.suggest_lb = tk.Listbox(
            self.root, bg=C_CARD, fg=C_TEXT, bd=0,
            highlightthickness=1, highlightbackground=C_BD,
            selectbackground=C_GOLD, selectforeground=C_DARK,
            activestyle="none", font=("Segoe UI", 10), height=10)
        self.suggest_lb.bind("<ButtonRelease-1>", self._suggestion_click)
        self.suggest_lb.bind("<Return>", lambda e: self._choose_suggestion())
        self.suggest_lb.bind("<Escape>",
                             lambda e: self.suggest_lb.place_forget())
        self.suggest_lb.bind("<FocusOut>",
                             lambda e: self.suggest_lb.place_forget())
        self._set_search_icon(None)

        # ---- pie: log (se empaqueta ANTES del cuerpo para reservar su espacio)
        foot = tk.Frame(self.root, bg=C_PANEL)
        foot.pack(fill="x", side="bottom")
        tk.Frame(foot, bg=C_GOLD, height=1).pack(fill="x")
        self.log_var = tk.StringVar(value="")
        tk.Label(foot, textvariable=self.log_var, bg=C_PANEL, fg=C_MUTED,
                 anchor="w", font=("Segoe UI", 9), padx=12,
                 pady=4).pack(fill="x")

        # ---- cuerpo con scroll
        outer = tk.Frame(self.root, bg=C_BG)
        outer.pack(fill="both", expand=True, padx=(4, 0))
        self.canvas = tk.Canvas(outer, bg=C_BG, highlightthickness=0)
        vs = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=C_BG)
        self.body_win = self.canvas.create_window((0, 0), window=self.body,
                                                  anchor="nw")
        self._scrollable = False
        self.body.bind("<Configure>", self._on_content_change)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self._render_placeholder("Esperando champ select… o busca un campeón "
                                 "arriba y pulsa «Ver build».")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---- scroll: solo cuando el contenido NO cabe (evita el scroll fantasma)
    def _on_canvas_resize(self, event):
        self.canvas.itemconfigure(self.body_win, width=event.width)
        self._update_scrollregion()

    def _on_content_change(self, _event):
        self._update_scrollregion()

    def _update_scrollregion(self):
        """scrollregion = max(contenido, viewport). Si todo el contenido
        cabe en pantalla, no hay scroll posible ni rueda activa."""
        bbox = self.canvas.bbox("all")
        content_h = (bbox[3] - bbox[1]) if bbox else 0
        content_w = bbox[2] if bbox else 0
        view_h = max(self.canvas.winfo_height(), 1)
        view_w = max(self.canvas.winfo_width(), 1)
        self._scrollable = content_h > view_h
        self.canvas.configure(
            scrollregion=(0, 0, max(content_w, view_w),
                          max(content_h, view_h)))
        if not self._scrollable:
            self.canvas.yview_moveto(0)

    def _on_wheel(self, event):
        if self._scrollable:
            self.canvas.yview_scroll(-1 * (event.delta // 120), "units")
        return "break"

    # ------------------------------------------------------- estilos/íconos

    def _set_window_icon(self):
        here = os.path.dirname(os.path.abspath(__file__))
        ico = os.path.join(here, "app.ico")
        png = os.path.join(here, "app_icon.png")
        try:
            if os.path.exists(ico):
                self.root.iconbitmap(ico)
                return
        except Exception:
            pass
        try:
            if os.path.exists(png):
                img = tk.PhotoImage(file=png)
                self._imgs["window_icon"] = img
                self.root.iconphoto(True, img)
        except Exception:
            pass

    def _logo_image(self):
        if "logo" in self._imgs:
            return self._imgs["logo"]
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "app_icon.png")
        try:
            img = tk.PhotoImage(file=path)
            w = img.width()
            f = max(1, round(w / 28))   # logo pequeño para el encabezado
            img = img.subsample(f, f)
            self._imgs["logo"] = img
            return img
        except Exception:
            return None

    def _gold_button(self, parent, text, cmd):
        return tk.Button(parent, text=text, bg=C_GOLD, fg=C_DARK,
                         activebackground=C_GOLD_B, bd=0, padx=14, pady=5,
                         cursor="hand2", font=("Segoe UI", 10, "bold"),
                         command=cmd)

    def _dark_option(self, parent, var, values, cmd=None, width=10):
        """Selector oscuro clásico (sin los campos blancos de ttk)."""
        w = tk.OptionMenu(parent, var, *values, command=cmd)
        w.configure(bg=C_CHIP, fg=C_TEXT, activebackground=C_CARD2,
                    activeforeground=C_TEXT, bd=0, highlightthickness=1,
                    highlightbackground=C_BD, relief="flat", padx=8, pady=3,
                    width=width, font=("Segoe UI", 10), cursor="hand2")
        m = w["menu"]
        m.configure(bg=C_CARD, fg=C_TEXT, activebackground=C_GOLD,
                    activeforeground=C_DARK, bd=0, font=("Segoe UI", 10))
        return w

    def _icon_img(self, kind: str, key):
        """PhotoImage desde la caché de disco (o None). Sin red: los íconos
        se descargan siempre en hilos de fondo, nunca en la GUI."""
        path = os.path.join(static_data.cache_dir(), "icons",
                            f"{kind}_{key}.png")
        if path in self._imgs:
            return self._imgs[path]
        if not os.path.exists(path):
            return None
        try:
            img = tk.PhotoImage(file=path)
        except Exception:
            return None
        self._imgs[path] = img
        return img

    def _icon_fit(self, kind: str, key, max_px: int):
        """_icon_img garantizando tamaño máximo (subsample barato)."""
        img = self._icon_img(kind, key)
        if img is None:
            return None
        w = img.width()
        if w <= max_px:
            return img
        ck = f"fit_{kind}_{key}_{max_px}"
        if ck in self._imgs:
            return self._imgs[ck]
        f = max(1, round(w / max_px))
        sm = img.subsample(f, f)
        self._imgs[ck] = sm
        return sm

    # ------------------------------------------------------------ tarjetas

    def _render_placeholder(self, text: str):
        for w in self.body.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)
        c = tk.Frame(self.body, bg=C_CARD, highlightthickness=1,
                     highlightbackground=C_BD)
        c.pack(fill="x", padx=48, pady=(48, 24))
        logo = self._logo_image()
        if logo:
            tk.Label(c, image=logo, bg=C_CARD).pack(pady=(26, 0))
        tk.Label(c, text="RUNEFORGE", bg=C_CARD, fg=C_GOLD_B,
                 font=("Segoe UI", 22, "bold")).pack(pady=(10, 2))
        tk.Label(c, text="builds y runas · lo más ligero posible", bg=C_CARD,
                 fg=C_MUTED, font=("Segoe UI", 10)).pack()
        tk.Label(c, text=text, bg=C_CARD, fg=C_TEXT, font=("Segoe UI", 11),
                 wraplength=560, justify="center").pack(padx=24, pady=(16, 26))

    def _card(self, parent, title: str, accent: str = C_GOLD):
        box = tk.Frame(parent, bg=C_CARD, highlightthickness=1,
                       highlightbackground=accent)
        box.pack(fill="both", expand=True, pady=6)
        inner = tk.Frame(box, bg=C_CARD, padx=14, pady=12)
        inner.pack(fill="both", expand=True)
        tk.Label(inner, text=title.upper(), bg=C_CARD, fg=C_GOLD,
                 font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        content = tk.Frame(inner, bg=C_CARD)
        content.pack(fill="both", expand=True, pady=(8, 0))
        return content

    # ------------------------------------------------------- datos estáticos

    def _load_static(self):
        try:
            sd = static_data.StaticData(self.settings["locale"])
            self.q.put(("static", sd, None))
        except Exception as e:
            self.q.put(("static", None, str(e)))

    # ------------------------------------------------------------- worker LCU

    def _worker(self):
        while not self.stop.is_set():
            try:
                self._tick()
            except Exception:
                msg = traceback.format_exc(limit=2).replace("\n", " ")[:220]
                self.q.put(("log", f"Error interno: {msg}", C_ERR))
            # Intervalo adaptativo: poco trabajo cuando no hay nada vigilar
            self.stop.wait(self._poll_interval)

    def _tick(self):
        if not self.lcu_ok:
            self._poll_interval = 6.0
            if time.time() >= self._next_lcu_try:
                self._next_lcu_try = time.time() + 5.0
                if self.lcu.try_connect(self.settings.get("last_install_dir")):
                    self.lcu_ok = True
                    self._gf_cache = {}
                    if self.lcu.install_dir:
                        self.settings["last_install_dir"] = self.lcu.install_dir
                        self.settings.save()
                    self.q.put(("lcu", True, self.lcu.display_name()))
            return

        # Detección de champ select sondeando la sesión directamente: funciona
        # en todas las versiones del cliente (404 = no estás en selección; el
        # endpoint /lol-gameflow/v1/phase puede no existir en clientes nuevos).
        try:
            sess = self.lcu.champ_select()
        except lcu.LcuError:
            self.lcu_ok = False
            self._poll_interval = 6.0
            self.q.put(("lcu", False, ""))
            return

        if not sess:
            self._poll_interval = 4.0
            if self.session is not None:
                self.session = None
                self.last_sig = None
                self.applied = None
                self.manual_pick = False
                self.q.put(("session", None))
            return

        self._poll_interval = 2.0

        my_cell = sess.get("localPlayerCellId", -1)
        team = next((t for t in sess.get("myTeam", [])
                     if t.get("cellId") == my_cell), {})
        champ = team.get("championId") or 0
        pos = team.get("assignedPosition") or ""
        if not champ:
            for grp in sess.get("actions", []):
                for a in grp or []:
                    if (a.get("type") == "pick"
                            and a.get("actorCellId") == my_cell
                            and a.get("championId")):
                        champ = a["championId"]
        enemies = tuple(sorted(
            (e.get("championId") or 0) for e in sess.get("theirTeam", [])
            if (e.get("championId") or 0) > 0))

        sig = (champ, pos, enemies)
        if sig == self.last_sig:
            return
        prev_champ = self.last_sig[0] if self.last_sig else 0
        self.last_sig = sig

        if not self._gf_cache.get("queue"):
            gf = self.lcu.gameflow()
            self._gf_cache = {"queue": (gf.get("queue") or {}).get("id"),
                              "map": (gf.get("map") or {}).get("id")}
        aram = self._gf_cache.get("queue") == 450
        lane = None if (aram or not pos) else LCU_LANES.get(pos)

        self.q.put(("session", {"champ": champ, "lane": lane,
                                "enemies": list(enemies), "aram": aram}))

        if not champ:
            return
        if champ != prev_champ:
            self.manual_pick = False
            self.applied = None

        build = self._get_build(champ, lane, aram)
        if build is None:
            return
        decision = shard_decision(self.static, list(enemies)) if self.static else None

        # primero las runas (lo importante), después los íconos (adorno)
        if self.settings["auto_runas"] and not self.manual_pick:
            if self.applied != (champ, decision):
                ok, msg, applied = self._apply_page(
                    build, "pick", decision, champ,
                    LANE_LABELS.get(lane, "General"))
                if ok:
                    self.applied = (champ, decision)
                self.q.put(("apply", {"ok": ok, "msg": msg, "kind": "pick"}))
                if ok and self.settings["auto_items"]:
                    self.q.put(("log", self._import_itemset(build, champ, lane),
                                C_OK))

        self._ensure_icons(build, champ, enemies)
        self.q.put(("build", build, {"champ_key": champ, "lane": lane,
                                     "enemies": list(enemies),
                                     "decision": decision}))

    def _get_build(self, champ_key: int, lane: str | None,
                   aram: bool = False):
        if not self.static:
            return None
        c = self.static.champions.get(champ_key)
        if not c:
            return None
        tier = self.settings["tier"]
        queue = "450" if aram else "420"
        cache_key = (c["slug"], lane, tier, queue)
        with self.builds_lock:
            if cache_key in self.builds:
                return self.builds[cache_key]
        try:
            build = lolalytics.fetch_build(c["slug"], lane=lane, tier=tier,
                                           queue=queue)
        except Exception as e:
            self.q.put(("log", f"No se pudo descargar la build: {e}", C_ERR))
            return None
        if not build:
            if lane:  # la lane no encaja con el campeón → usar su lane principal
                return self._get_build(champ_key, None, aram)
            self.q.put(("log", "Lolalytics no devolvió datos para ese "
                               "campeón/elo.", C_ERR))
            return None
        with self.builds_lock:
            self.builds[cache_key] = build
            if len(self.builds) > 80:  # caché acotado (~pocos MB)
                self.builds.clear()
        return build

    # ------------------------------------------------------- íconos (red)

    def _icon_urls(self, build, champ_key: int, enemies) -> dict:
        """URL de cada miniatura necesaria para pintar una build."""
        sd = self.static
        urls: dict[str, str] = {}
        if sd.champions.get(champ_key):
            urls[f"champ_{champ_key}"] = sd.icon_url(champ_key)
        for k in enemies or []:
            if sd.champions.get(k):
                urls[f"champ_{k}"] = sd.icon_url(k)

        for r in build["runes"].values():
            for i in r["pri"] + r["sec"]:
                p = sd.rune_icons.get(i)
                if p:
                    urls[f"rune_{i}"] = sd.perk_image_url(p)
            for i in r["mod"]:
                p = sd.shard_icons.get(i)
                if p:
                    urls[f"shard_{i}"] = sd.perk_image_url(p)
            for ids in (r["pri"], r["sec"]):
                if ids:
                    tid = sd.rune_tree.get(ids[0])
                    p = sd.tree_icons.get(tid)
                    if p:
                        urls[f"tree_{tid}"] = sd.perk_image_url(p)

        item_ids: list[int] = []
        it = build["items"]["pick"]
        item_ids += list(it["start"].get("set") or [])
        item_ids += list(it["core"].get("set") or [])
        for key in ("item4", "item5", "item6"):
            item_ids += [e.get("id") for e in it.get(key) or []]
        for row in build.get("boots") or []:
            try:
                item_ids.append(int(row[0]))
            except Exception:
                pass
        for row in build.get("start_alt") or []:
            try:
                item_ids += [int(x) for x in str(row[0]).split("_")]
            except Exception:
                pass
        for i in dict.fromkeys(x for x in item_ids if x):
            if sd.item_names.get(i):
                urls[f"item_{i}"] = sd.item_icon_url(i)

        for s in build.get("sums", {}).get("ids") or []:
            fn = sd.sum_icons.get(s)
            if fn:
                urls[f"spell_{s}"] = sd.spell_icon_url(fn)
        return urls

    def _ensure_icons(self, build, champ_key: int, enemies):
        """Descarga en paralelo (8 hilos) las miniaturas que falten.
        Son ~45 PNG de 2-4 KB por campeón, UNA sola vez (quedan en caché
        para siempre). Se llama solo desde hilos de fondo, nunca en la GUI."""
        if not self.static:
            return
        urls = self._icon_urls(build, champ_key, enemies)
        d = os.path.join(static_data.cache_dir(), "icons")
        os.makedirs(d, exist_ok=True)
        todo = {}
        for name, url in urls.items():
            path = os.path.join(d, name + ".png")
            if not os.path.exists(path):
                todo[name] = (url, path)
        if not todo:
            return

        def dl(item):
            _, (url, path) = item
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=12) as r:
                    data = r.read()
                with open(path, "wb") as f:
                    f.write(data)
            except Exception:
                pass

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(dl, todo.items()))

    # ------------------------------------------------------- aplicar runas

    def _apply_page(self, build, kind, decision, champ_key, lane_label):
        """Aplica al cliente la página 'pick' o 'win'. Devuelve (ok, msg, sig)."""
        if not (self.lcu_ok and self.static):
            return False, "el cliente de LoL no está conectado", None
        page = build["runes"][kind]
        pri, sec, mods = page["pri"], page["sec"], page["mod"]
        if not pri or not sec:
            return False, "página de runas incompleta", None
        style_p = self.static.rune_tree.get(pri[0])
        style_s = self.static.rune_tree.get(sec[0])
        if style_p is None or style_s is None:
            return False, "no pude identificar los árboles de runas", None

        mods2, _ = adjust_mods(mods, decision)
        ids = pri + sec + mods2
        fallback = pri + sec + list(mods)
        name = f"{PAGE_PREFIX} {self.static.name(champ_key)} · {lane_label}"
        try:
            with self.lcu_lock:
                res = self.lcu.apply_rune_page(name, style_p, style_s, ids,
                                               fallback_perk_ids=fallback)
        except lcu.LcuError as e:
            return False, str(e), None
        keystone = self.static.rune_names.get(pri[0], "?")
        msg = f"Runas aplicadas: {keystone}"
        if decision and mods2[2] == decision:
            msg += f" · Fragmento: {self.static.shard_names.get(decision)}"
        if res["mode"] == "sobrescrita":
            msg += " (página actual sobrescrita)"
        return True, msg, (champ_key, decision)

    def _import_itemset(self, build, champ_key, lane) -> str:
        if not (self.lcu_ok and self.static):
            return "El cliente no está conectado; no importé la build."
        try:
            sid = self.lcu.summoner_id()
            if sid is None:
                return "No pude identificar a tu invocador para importar la build."
            item_set = self._make_item_set(build, champ_key, lane)
            with self.lcu_lock:
                self.lcu.write_item_set(sid, item_set)
            return "Build importada: aparecerá en la pestaña de objetos de la tienda."
        except lcu.LcuError as e:
            return f"No importé la build: {e}"

    def _make_item_set(self, build, champ_key, lane) -> dict:
        st = self.static
        pick = build["items"]["pick"]
        lane_label = LANE_LABELS.get(lane, "General")
        blocks = []

        def blk(title, pairs):
            items = [{"count": c, "id": str(i)} for i, c in pairs
                     if st.item_names.get(i)]
            if items:
                blocks.append({"type": title, "items": items,
                               "minSummonerLevel": -1,
                               "maxSummonerLevel": -1,
                               "showIfSummonerSpell": "",
                               "hideIfSummonerSpell": ""})

        start = pick["start"]
        counts = start.get("count") or [1] * len(start.get("set") or [])
        blk("Inicio", zip(start.get("set") or [], counts))
        blk("Core", [(i, 1) for i in (pick["core"].get("set") or [])])
        for title, key in (("4º objeto", "item4"), ("5º objeto", "item5"),
                           ("6º objeto", "item6")):
            blk(title, [(e.get("id"), 1) for e in pick.get(key) or []])
        boots = []
        for row in build.get("boots") or []:
            try:
                i = int(row[0])
                if st.item_names.get(i):
                    boots.append((i, 1))
            except Exception:
                continue
        blk("Botas", boots[:3])
        for row in build.get("start_alt") or []:
            try:
                ids = [int(x) for x in str(row[0]).split("_")]
                blk("Inicio alternativo", [(i, 1) for i in ids])
            except Exception:
                continue

        return {"uid": f"ba-{champ_key}",
                "title": f"{PAGE_PREFIX} {st.name(champ_key)} {lane_label}",
                "associatedChampions": [champ_key], "associatedMaps": [],
                "blocks": blocks, "map": "SR", "mode": "any",
                "preferredItemSlots": [], "sortrank": 0}

    # ------------------------------------------------------------- eventos UI

    def _toggle_auto(self):
        self.settings["auto_runas"] = bool(self.auto_var.get())
        self.settings.save()
        if self.auto_var.get():
            self.last_sig = None  # fuerza re-evaluar en el próximo tick

    def _toggle_auto_items(self):
        self.settings["auto_items"] = bool(self.auto_items_var.get())
        self.settings.save()

    def _on_tier_change(self, _=None):
        self.settings["tier"] = self.tier_var.get()
        self.settings.save()
        with self.builds_lock:
            self.builds.clear()
        self.last_sig = None
        self.q.put(("log", f"Elo de datos cambiado a '{self.settings['tier']}' "
                           "(se recargarán las builds).", C_WARN))

    # ------------------------------------- autocompletado del buscador

    def _champ_matches(self, text: str, limit: int = 10):
        """Prefix matches primero, luego 'contiene'; ignora acentos/mayúsculas."""
        if not self.static:
            return []
        t = norm(text.strip())
        if not t:
            return []
        pref = [(n, k) for n, k in self._champ_name_pairs
                if self._norm_names[n].startswith(t)]
        cont = [(n, k) for n, k in self._champ_name_pairs
                if t in self._norm_names[n] and (n, k) not in pref]
        return (pref + cont)[:limit]

    def _on_search_key(self, event):
        if event.keysym in ("Up", "Down", "Return", "Escape", "Shift_L",
                            "Shift_R", "Control_L", "Control_R",
                            "Alt_L", "Alt_R"):
            return
        self._show_suggestions()
        # el ícono se actualiza EN VIVO con la primera sugerencia
        matches = self._champ_matches(self.champ_var.get())
        if matches:
            self._set_search_icon(matches[0][1])
        key = self._champ_lookup.get(norm(self.champ_var.get().strip()))
        if key is not None:
            self._selected_champ_key = key

    def _search_focus_in(self, _event):
        if getattr(self, "_suppress_focus_list", False):
            self._suppress_focus_list = False  # acaba de elegir de la lista
            return
        self._show_suggestions()

    def _show_suggestions(self):
        if not self.static:
            return
        text = self.champ_var.get().strip()
        if text:
            matches = self._champ_matches(text)
        else:
            # al entrar al campo (sin escribir): lista completa de inicio
            matches = self._champ_name_pairs[:10]
        lb = self.suggest_lb
        lb.delete(0, "end")
        self._suggest_keys = []
        if not matches:
            lb.place_forget()
            return
        for name, key in matches:
            lb.insert("end", name)
            self._suggest_keys.append(key)
        e = self.champ_entry
        x = e.winfo_rootx() - self.root.winfo_rootx()
        y = e.winfo_rooty() - self.root.winfo_rooty() + e.winfo_height()
        lb.configure(height=max(1, min(len(matches), 10)))
        lb.place(x=x, y=y, width=max(e.winfo_width(), 200))

    def _search_focus_list(self, _event):
        if self.suggest_lb.winfo_ismapped() and self.suggest_lb.size() > 0:
            self.suggest_lb.focus_set()
            self.suggest_lb.selection_clear(0, "end")
            self.suggest_lb.selection_set(0)
            self.suggest_lb.activate(0)
        return "break"

    def _suggestion_click(self, event):
        if self.suggest_lb.size():
            self._choose_suggestion(self.suggest_lb.nearest(event.y))

    def _choose_suggestion(self, index=None):
        keys = getattr(self, "_suggest_keys", [])
        if not keys or not self.suggest_lb.winfo_ismapped():
            return
        if index is None:
            cur = self.suggest_lb.curselection()
            index = cur[0] if cur else 0
        if not (0 <= index < len(keys)):
            return
        key = keys[index]
        self._selected_champ_key = key
        self.champ_var.set(self.static.name(key))
        self._set_search_icon(key)
        self.suggest_lb.place_forget()
        self._suppress_focus_list = True  # no reabrir la lista al elegir
        self.champ_entry.focus_set()

    def _search_focus_out(self, _event):
        if self.root.focus_get() is not self.suggest_lb:
            self.suggest_lb.place_forget()

    def _set_search_icon(self, key):
        self._search_icon_key = key  # a quién pertenece el ícono mostrado
        if key is None:
            img = self._logo_image()
            if img:
                self.search_icon_label.configure(image=img)
            return
        img = self._icon_fit("champ", key, 32)
        if img:
            self.search_icon_label.configure(image=img)
        else:
            logo = self._logo_image()
            if logo:
                self.search_icon_label.configure(image=logo)
            threading.Thread(target=self._download_search_icon,
                             args=(key,), daemon=True).start()

    def _download_search_icon(self, key):
        url = self.static.icon_url(key)
        if not url:
            return
        path = os.path.join(static_data.cache_dir(), "icons",
                            f"champ_{key}.png")
        if os.path.exists(path):
            self.q.put(("search_icon", key))
            return
        try:
            req = urllib.request.Request(url,
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                data = r.read()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            self.q.put(("search_icon", key))
        except Exception:
            pass

    def _on_manual(self):
        if not self.static:
            self.q.put(("log", "Los datos aún se están cargando…", C_ERR))
            return
        name = self.champ_var.get().strip()
        key = self._selected_champ_key
        # si el texto ya no coincide con la selección previa, usar el texto
        if key is not None and norm(name) != norm(self.static.name(key)):
            key = None
        if key is None and name:
            key = self._champ_lookup.get(norm(name))
            if key is None:
                hits = [v for k, v in self._champ_lookup.items()
                        if k.startswith(norm(name))]
                if len(hits) == 1:
                    key = hits[0]
        if key is None:
            self.q.put(("log", "No reconozco ese campeón "
                               "(elígelo de la lista de sugerencias).", C_ERR))
            return
        lane = MANUAL_LANES.get(self.lane_var.get())
        # feedback inmediato: sin esto, 1-3 s de descarga parecen "no hace nada"
        self.search_button.configure(state="disabled")
        self.q.put(("log", f"Descargando build de "
                           f"{self.static.name(key)}…", C_MUTED))
        threading.Thread(target=self._manual_worker, args=(key, lane),
                         daemon=True).start()

    def _manual_worker(self, key: int, lane: str | None):
        try:
            build = self._get_build(key, lane)
            if build:
                enemies = (self.session or {}).get("enemies") or []
                decision = shard_decision(self.static, enemies) \
                    if enemies else None
                self._ensure_icons(build, key, enemies)
                self.q.put(("build", build,
                            {"champ_key": key, "lane": lane,
                             "enemies": enemies, "decision": decision,
                             "manual": True}))
                self.q.put(("log", f"Build de {self.static.name(key)} "
                                   f"cargada.", C_OK))
        except Exception:
            msg = traceback.format_exc(limit=2).replace("\n", " ")[:200]
            self.q.put(("log", f"Error buscando la build: {msg}", C_ERR))
        finally:
            self.q.put(("search_done", None))

    def _on_apply(self, kind: str):
        if not self._current:
            return
        threading.Thread(target=self._apply_button_worker, args=(kind,),
                         daemon=True).start()

    def _apply_button_worker(self, kind: str):
        try:
            build, meta = self._current
            decision = meta.get("decision")
            ok, msg, applied = self._apply_page(
                build, kind, decision, meta["champ_key"],
                LANE_LABELS.get(meta.get("lane"), "General"))
            if ok:
                self.manual_pick = True   # no pisar la elección manual
                self.applied = applied
            self.q.put(("apply", {"ok": ok, "msg": msg, "kind": kind}))
        except Exception:
            msg = traceback.format_exc(limit=2).replace("\n", " ")[:200]
            self.q.put(("apply", {"ok": False, "msg": f"error: {msg}",
                                  "kind": kind}))

    def _on_itemset(self):
        if not self._current:
            return
        self.log_var.set("Importando build a la tienda…")
        threading.Thread(target=self._itemset_worker, daemon=True).start()

    def _itemset_worker(self):
        if not self._current:
            return
        build, meta = self._current
        msg = self._import_itemset(build, meta["champ_key"], meta.get("lane"))
        self.q.put(("log", msg, C_OK if "importada" in msg else C_ERR))

    def _on_close(self):
        self.stop.set()
        self.root.destroy()

    # ------------------------------------------------------------- bomba UI

    def _pump(self):
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break  # cola vacía: fin de esta pasada
            try:
                self._handle(msg)
            except Exception:
                # un error de render nunca debe matar la bomba de la UI
                # (queue.Empty se maneza arriba, no llega aquí)
                tb = traceback.format_exc(limit=2).replace("\n", " ")[:200]
                self.log_var.set(f"Error interno (UI): {tb}")
        self.root.after(150, self._pump)

    def _handle(self, msg):
        kind = msg[0]

        if kind == "static":
            _, sd, err = msg
            if sd:
                self.static = sd
                self._champ_lookup = {
                    norm(c["name"]): k for k, c in sd.champions.items()}
                self._champ_name_pairs = sorted(
                    (c["name"], k) for k, c in sd.champions.items())
                self._norm_names = {n: norm(n) for n, _ in
                                    self._champ_name_pairs}
                self.log_var.set(
                    f"Datos cargados ({sd.locale}, versión {sd.version}).")
            else:
                self.log_var.set(f"Error cargando datos: ¿hay internet? "
                                 f"({err})")

        elif kind == "lcu":
            _, ok, info = msg
            if ok:
                who = f" — {info}" if info else ""
                self.client_var.set(f"● Cliente de LoL conectado{who}")
                self.client_label.configure(fg=C_OK)
            else:
                self.client_var.set("○ Esperando el cliente de LoL…")
                self.client_label.configure(fg=C_MUTED)

        elif kind == "session":
            info = msg[1]
            if info is None:
                self.session = None
                self.sess_var.set("Fuera de champ select — la app reacciona "
                                  "sola al entrar a selección.")
            else:
                self.session = info
                if self.static:
                    cname = self.static.name(info["champ"]) if info["champ"] else "—"
                    lane_l = LANE_LABELS.get(info.get("lane"),
                                             "ARAM" if info.get("aram")
                                             else "General")
                    en = " · ".join(
                        f"{self.static.name(k)} "
                        f"({self.static.damage_type(k)})"
                        for k in info["enemies"]) or "aún no visible"
                    self.sess_var.set(
                        f"Champ select · tu pick: {cname} ({lane_l}) · "
                        f"Enemigos: {en}")

        elif kind == "build":
            _, build, meta = msg
            self._current = (build, meta)
            self._render_build(build, meta)

        elif kind == "apply":
            d = msg[1]
            label = self._apply_status.get(d["kind"])
            card = self._apply_cards.get(d["kind"])
            if card:  # borde verde si se aplicó, rojo si falló
                card.configure(
                    highlightbackground=C_OK if d["ok"] else C_ERR)
            text = ("✔ " if d["ok"] else "✖ ") + d["msg"]
            if label:
                label.configure(text=text[:160],
                                fg=C_OK if d["ok"] else C_ERR)
            self.log_var.set(text)

        elif kind == "log":
            _, text, color = msg
            self.log_var.set(text)

        elif kind == "search_done":
            if self.search_button:
                try:
                    self.search_button.configure(state="normal")
                except Exception:
                    pass

        elif kind == "search_icon":
            key = msg[1]
            if key == getattr(self, "_search_icon_key", None):
                self._set_search_icon(key)

    # ------------------------------------------------------------ render

    def _render_build(self, build, meta):
        for w in self.body.winfo_children():
            w.destroy()
        self._apply_status.clear()
        self._apply_cards.clear()
        self.canvas.yview_moveto(0)  # cada build nueva arranca arriba
        if len(self._imgs) > 400:  # memoria acotada: suelta íconos viejos
            self._imgs.clear()
        sd = self.static
        if not sd:
            self._render_placeholder("Cargando datos…")
            return
        ck = meta["champ_key"]
        if ck == self._selected_champ_key:
            self._set_search_icon(ck)  # ya descargado por _ensure_icons
        lane = meta.get("lane")
        enemies = meta.get("enemies") or []
        decision = meta.get("decision")
        lane_label = LANE_LABELS.get(lane, "General")

        # ---- encabezado del campeón
        head = tk.Frame(self.body, bg=C_BG)
        head.pack(fill="x", padx=20, pady=(16, 6))
        stats = tk.Frame(head, bg=C_BG)
        stats.pack(side="right")           # primero: reserva su franja
        icon = self._icon_img("champ", ck)
        if icon:
            tk.Label(head, image=icon, bg=C_BG, highlightthickness=1,
                     highlightbackground=C_BD).pack(side="left",
                                                    padx=(0, 12))
        right = tk.Frame(head, bg=C_BG)
        right.pack(side="left", fill="x", expand=True)
        tk.Label(right, text=sd.name(ck), bg=C_BG, fg=C_TEXT,
                 font=("Segoe UI", 20, "bold"), anchor="w").pack(fill="x")
        tk.Label(right, text=lane_label, bg=C_BG, fg=C_GOLD_B,
                 font=("Segoe UI", 12), anchor="w").pack(fill="x")
        for text, color in (
                (f"Tier {build.get('tier') or '—'}", tier_color(build.get("tier"))),
                (f"WR {fmt_pct(build.get('wr'))}", C_TEXT),
                (f"Pick {fmt_pct(build.get('pr'))}", C_TEXT),
                (f"{fmt_n(build.get('n'))} partidas", C_MUTED)):
            f = tk.Frame(stats, bg=C_CHIP, highlightthickness=1,
                         highlightbackground=C_BD)
            tk.Label(f, text=text, bg=C_CHIP, fg=color,
                     font=("Segoe UI", 10, "bold"), padx=10,
                     pady=4).pack()
            f.pack(side="left", padx=4, pady=(10, 0))

        tk.Frame(self.body, bg=C_BD, height=1).pack(fill="x", padx=20,
                                                     pady=(2, 6))

        # ---- runas: dos tarjetas lado a lado (grid con weights: el ancho
        # se reparte SIEMPRE a medias, sin depender de pack-expand)
        wrap = tk.Frame(self.body, bg=C_BG)
        wrap.pack(fill="x", padx=20, pady=4)
        wrap.columnconfigure(0, weight=1)
        wrap.columnconfigure(1, weight=1)
        w1 = tk.Frame(wrap, bg=C_BG)
        w1.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        w2 = tk.Frame(wrap, bg=C_BG)
        w2.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        p, w_ = build["runes"]["pick"], build["runes"]["win"]
        same = (p["pri"] + p["sec"] == w_["pri"] + w_["sec"])
        self._rune_card(w1, build, "pick", "Runas recomendadas", decision)
        title2 = "Alternativa · mayor winrate" + (" (idéntica)" if same else "")
        self._rune_card(w2, build, "win", title2, decision)

        self._build_card(build)
        if enemies:
            self._enemy_card(enemies, decision)

    def _vert_chip(self, parent, img, text, fg=C_TEXT, wrap=110):
        """Chip vertical (ícono arriba, nombre debajo): nunca desborda."""
        f = tk.Frame(parent, bg=C_CHIP, highlightthickness=1,
                     highlightbackground=C_BD)
        if img is not None:
            tk.Label(f, image=img, bg=C_CHIP).pack(pady=(5, 1))
        tk.Label(f, text=text, bg=C_CHIP, fg=fg, wraplength=wrap,
                 justify="center", font=("Segoe UI", 9)).pack(padx=8,
                                                              pady=(0, 5))
        return f

    def _rune_card(self, parent, build, kind, title, decision):
        sd = self.static
        page = build["runes"][kind]
        content = self._card(parent, title)
        self._apply_cards[kind] = content.master.master  # box para el borde
        rname = lambda i: sd.rune_names.get(i, f"runa {i}")

        if page["pri"]:
            kid = page["pri"][0]
            krow = tk.Frame(content, bg=C_CARD)
            krow.pack(anchor="w", fill="x", pady=(0, 6))
            kimg = self._icon_fit("rune", kid, 64)
            if kimg:
                tk.Label(krow, image=kimg, bg=C_CARD).pack(side="left",
                                                           padx=(0, 8))
            tk.Label(krow, text=rname(kid), bg=C_CARD, fg=C_GOLD_B,
                     font=("Segoe UI", 13, "bold")).pack(side="left")
            tid = sd.rune_tree.get(kid)
            if tid:
                tr = tk.Frame(krow, bg=C_CARD)
                tr.pack(side="left", padx=(10, 0))
                timg = self._icon_fit("tree", tid, 32)
                if timg:
                    tk.Label(tr, image=timg, bg=C_CARD).pack(side="left",
                                                            padx=(0, 4))
                tk.Label(tr, text=sd.tree_names.get(tid, ""), bg=C_CARD,
                         fg=C_MUTED).pack(side="left")

            for i in page["pri"][1:]:
                row = tk.Frame(content, bg=C_CARD)
                row.pack(anchor="w", pady=2)
                img = self._icon_fit("rune", i, 32)
                if img:
                    tk.Label(row, image=img, bg=C_CARD).pack(side="left",
                                                            padx=(0, 6))
                tk.Label(row, text=rname(i), bg=C_CARD,
                         fg=C_TEXT).pack(side="left")

        if page["sec"]:
            tid = sd.rune_tree.get(page["sec"][0])
            row = tk.Frame(content, bg=C_CARD)
            row.pack(anchor="w", pady=(4, 0))
            if tid:
                timg = self._icon_fit("tree", tid, 32)
                if timg:
                    tk.Label(row, image=timg, bg=C_CARD).pack(side="left",
                                                              padx=(0, 6))
                tk.Label(row, text=sd.tree_names.get(tid, ""), bg=C_CARD,
                         fg=C_MUTED).pack(side="left", padx=(0, 8))
            flow = tk.Frame(row, bg=C_CARD)
            flow.pack(side="left")
            for idx, i in enumerate(page["sec"]):
                self._vert_chip(flow, self._icon_fit("rune", i, 32),
                                rname(i)).grid(row=0, column=idx, padx=(0, 6))

        if page["mod"]:
            row = tk.Frame(content, bg=C_CARD)
            row.pack(anchor="w", pady=(6, 0))
            tk.Label(row, text="Fragmentos:", bg=C_CARD, fg=C_MUTED,
                     font=("Segoe UI", 10)).pack(side="left", padx=(0, 8))
            flow = tk.Frame(row, bg=C_CARD)
            flow.pack(side="left")
            for idx, i in enumerate(page["mod"]):
                self._vert_chip(flow, self._icon_fit("shard", i, 32),
                                sd.shard_names.get(i, str(i)),
                                fg=C_MUTED, wrap=95
                                ).grid(row=0, column=idx, padx=(0, 5))


        tk.Label(content,
                 text=f"WR {fmt_pct(page['wr'])} · {fmt_n(page['n'])} partidas",
                 bg=C_CARD, fg=C_WARN,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(8, 0))
        if kind == "pick" and decision:
            tk.Label(content,
                     text=f"⚙ Ajuste por comp enemiga: "
                          f"{sd.shard_names.get(decision)}",
                     bg=C_CARD, fg=C_AP,
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        self._gold_button(content, "Aplicar runas",
                          lambda: self._on_apply(kind)).pack(fill="x",
                                                             pady=(10, 0))
        lab = tk.Label(content, text="", bg=C_CARD, fg=C_OK, anchor="w",
                       wraplength=360, justify="left",
                       font=("Segoe UI", 9))
        lab.pack(anchor="w", pady=(4, 0))
        self._apply_status[kind] = lab

    def _skill_row(self, parent, prio: str, order: str):
        """Prioridad Q>E>W y niveles 1-6, con cada letra de su color."""
        row = tk.Frame(parent, bg=C_CARD)
        row.pack(fill="x", pady=3)
        tk.Label(row, text="Skills", bg=C_CARD, fg=C_MUTED, width=11,
                 anchor="nw", font=("Segoe UI", 10, "bold")).pack(side="left")

        def add(text, color, bold=True):
            tk.Label(row, text=text, bg=C_CARD, fg=color,
                     font=("Segoe UI", 11, "bold" if bold else "normal")
                     ).pack(side="left")

        for idx, ch in enumerate(prio.upper()):
            if idx:
                add(" > ", C_MUTED, bold=False)
            add(ch, SKILL_COLORS.get(ch, C_TEXT))
        if order:
            add("    ·    niveles 1-6:  ", C_MUTED, bold=False)
            m = {"1": "Q", "2": "W", "3": "E", "4": "R"}
            for ch in str(order)[:6]:
                k = m.get(ch, "?")
                add(k + " ", SKILL_COLORS.get(k, C_TEXT), bold=False)
        return row

    def _build_card(self, build):
        sd = self.static
        pick = build["items"]["pick"]
        content = self._card(self.body, "Build recomendada", accent=C_BD)
        iname = lambda i: sd.item_names.get(i, f"objeto {i}")

        def item_chip(parent, i, extra=None, color=C_TEXT):
            f = tk.Frame(parent, bg=C_CHIP, highlightthickness=1,
                         highlightbackground=C_BD)
            img = self._icon_img("item", i)
            if img:
                tk.Label(f, image=img, bg=C_CHIP).pack(side="left", padx=(6, 4),
                                                      pady=4)
            tk.Label(f, text=iname(i) + (f"  {extra}" if extra else ""),
                     bg=C_CHIP, fg=color,
                     font=("Segoe UI", 10)).pack(side="left", padx=(0, 10),
                                                 pady=4)
            return f

        def note_chip(parent, text, color=C_WARN):
            f = tk.Frame(parent, bg=C_CHIP, highlightthickness=1,
                         highlightbackground=C_BD)
            tk.Label(f, text=text, bg=C_CHIP, fg=color,
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=10,
                                                         pady=7)
            return f

        def category(label, make_chips):
            row = tk.Frame(content, bg=C_CARD)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=label, bg=C_CARD, fg=C_MUTED, width=11,
                     anchor="nw",
                     font=("Segoe UI", 10, "bold")).pack(side="left")
            flow = tk.Frame(row, bg=C_CARD)
            flow.pack(side="left", fill="x", expand=True)
            for idx, ch in enumerate(make_chips(flow)):
                ch.grid(row=idx // 3, column=idx % 3, padx=(0, 6), pady=3,
                        sticky="w")

        start = pick["start"]
        if start.get("set"):
            counts = start.get("count") or [1] * len(start["set"])
            category("Inicio", lambda flow: [
                item_chip(flow, i, f"×{c}" if c and c != 1 else None)
                for i, c in zip(start["set"], counts)])
        core = pick["core"]
        if core.get("set"):
            def make_core(flow):
                chips = [item_chip(flow, i) for i in core["set"]]
                chips.append(note_chip(
                    flow, f"WR {fmt_pct(core.get('wr'))} · "
                          f"{fmt_n(core.get('n'))} partidas"))
                return chips
            category("Core", make_core)

        boots_chips = []
        for row_ in build.get("boots") or []:
            try:
                i, wr = int(row_[0]), row_[1]
            except Exception:
                continue
            if sd.item_names.get(i):
                boots_chips.append((i, wr))
        if boots_chips:
            category("Botas", lambda flow: [
                item_chip(flow, i, f"({fmt_pct(wr)})", C_MUTED)
                for i, wr in boots_chips[:3]])

        for label, key in (("4º objeto", "item4"), ("5º objeto", "item5"),
                           ("6º objeto", "item6")):
            opts = [e for e in pick.get(key) or []
                    if e.get("id") and sd.item_names.get(e.get("id"))]
            if opts:
                category(label, lambda flow, o=opts: [
                    item_chip(flow, e["id"], f"({fmt_pct(e.get('wr'))})",
                              C_MUTED) for e in o])

        alts = []
        for row in build.get("start_alt") or []:
            try:
                ids = [int(x) for x in str(row[0]).split("_")]
                alts.append((ids, row[1]))
            except Exception:
                continue
        if alts:
            def make_alts(flow):
                chips = []
                for ids, wr in alts[:2]:
                    f = tk.Frame(flow, bg=C_CHIP, highlightthickness=1,
                                 highlightbackground=C_BD)
                    img = self._icon_img("item", ids[0])
                    if img:
                        tk.Label(f, image=img, bg=C_CHIP).pack(side="left",
                                                              padx=(6, 4),
                                                              pady=4)
                    tk.Label(f, text=" + ".join(iname(i) for i in ids) +
                             f"  ({fmt_pct(wr)})", bg=C_CHIP, fg=C_MUTED,
                             font=("Segoe UI", 10)).pack(side="left",
                                                          padx=(0, 10), pady=4)
                    chips.append(f)
                return chips
            category("Alt. inicio", make_alts)

        if build.get("sums", {}).get("ids"):
            def make_spells(flow):
                chips = []
                for s in build["sums"]["ids"]:
                    f = tk.Frame(flow, bg=C_CHIP, highlightthickness=1,
                                 highlightbackground=C_BD)
                    img = self._icon_img("spell", s)
                    if img:
                        tk.Label(f, image=img, bg=C_CHIP).pack(side="left",
                                                              padx=(6, 4),
                                                              pady=4)
                    tk.Label(f, text=sd.sum_names.get(s, str(s)), bg=C_CHIP,
                             fg=C_TEXT).pack(side="left", padx=(0, 10), pady=4)
                    chips.append(f)
                return chips
            category("Hechizos", make_spells)

        prio = build.get("skillpriority") or {}
        order = build.get("skillorder") or {}
        if prio.get("id"):
            self._skill_row(content, str(prio["id"]),
                            str(order.get("id", "")))

        self._gold_button(content, "Importar build a la tienda de objetos",
                          self._on_itemset).pack(anchor="w", pady=(12, 0))
        tk.Label(content, text="La build aparece en la pestaña de objetos "
                               "dentro de la partida.",
                 bg=C_CARD, fg=C_MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

    def _enemy_card(self, enemies, decision):
        sd = self.static
        content = self._card(self.body, "Composición enemiga", accent=C_AD)
        row = tk.Frame(content, bg=C_CARD)
        row.pack(fill="x", pady=(0, 4))
        for k in enemies:
            t = sd.damage_type(k)
            color = C_AP if t == "AP" else C_AD if t == "AD" else C_MUTED
            f = tk.Frame(row, bg=C_CHIP, highlightthickness=1,
                         highlightbackground=C_BD)
            img = self._icon_fit("champ", k, 40)
            if img:
                tk.Label(f, image=img, bg=C_CHIP).pack(side="left", padx=(6, 4),
                                                      pady=4)
            tk.Label(f, text=f"{sd.name(k)} ({t})", bg=C_CHIP, fg=color,
                     font=("Segoe UI", 10, "bold")).pack(side="left",
                                                         padx=(0, 8), pady=4)
            f.grid(row=idx // 3, column=idx % 3, padx=(0, 6), pady=3,
                   sticky="w")
        if decision:
            tk.Label(content,
                     text=f"Sugerencia de fragmentos: "
                          f"{sd.shard_names.get(decision)} "
                          "(predomina ese daño)",
                     bg=C_CARD, fg=C_OK, anchor="w",
                     font=("Segoe UI", 10)).pack(anchor="w")
        else:
            tk.Label(content,
                     text="Sin ajuste de fragmentos (daño mixto o enemigos "
                          "aún no visibles)",
                     bg=C_CARD, fg=C_MUTED, anchor="w",
                     font=("Segoe UI", 10)).pack(anchor="w")

    # -------------------------------------------------- autotest (BA_SMOKE)

    def _try_smoke(self, root):
        """Solo para pruebas: renderiza Aatrox top sin cliente de LoL."""
        if self.static:
            key = next((k for k, v in self.static.champions.items()
                        if v["name"] == "Aatrox"), None)
            if key:
                threading.Thread(target=self._manual_worker,
                                 args=(key, "top"), daemon=True).start()
                # deja el buscador con sugerencias visibles para la captura
                self._selected_champ_key = key
                self.champ_var.set("aatr")
                self._set_search_icon(key)
                self.root.after(2500, self._show_suggestions)
                return
        root.after(500, lambda: self._try_smoke(root))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    root = tk.Tk()
    app = App(root)
    smoke = os.environ.get("BA_SMOKE")
    if smoke == "full":
        root.after(2000, lambda: app._try_smoke(root))
        root.after(20000, root.destroy)
    elif smoke:
        root.after(9000, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
