"""
Conexión con el cliente local de League of Legends (LCU API).

Es la misma API local que usan Blitz.gg, OP.GG, etc. No está soportada
oficialmente por Riot: puede cambiar algún día de parche sin aviso.
Uso personal; no usar en la región KR (política de Riot para plugins LCU).
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import re
import ssl
import subprocess
import threading

NAME_PREFIX = "BA:"  # prefijo de las páginas de runas / item sets que crea la app

PS_QUERY = ("Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\" "
            "| Select-Object -First 1 -ExpandProperty CommandLine")


class LcuError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


def _fmt_resp(resp) -> str:
    if isinstance(resp, dict):
        parts = [str(resp.get(k)) for k in ("errorCode", "message") if resp.get(k)]
        return " · ".join(parts) or json.dumps(resp)[:200]
    return str(resp)[:200]


class LCU:
    """Cliente mínimo de la LCU API (HTTPS local con cert autofirmado)."""

    def __init__(self):
        self.port = None
        self.token = None
        self.install_dir = None
        self._conn = None  # conexión persistente (keep-alive) al cliente
        self._lock = threading.Lock()
        # Sin verificar certificado: SOLO es aceptable porque el host está
        # clavado a 127.0.0.1 (certificado autofirmado de Riot). Nunca se
        # usa esta política con hosts externos.
        self._ctx = ssl._create_unverified_context()

    # ---------------- conexión ----------------

    def connected(self) -> bool:
        return bool(self.port)

    def _ux_running(self) -> bool:
        """Comprobación barata (~50 ms) de si el cliente está abierto."""
        try:
            r = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq LeagueClientUx.exe",
                 "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5)
            return "LeagueClientUx.exe" in (r.stdout or "")
        except Exception:
            return True  # ante la duda, probamos el método lento

    def try_connect(self, saved_install_dir: str | None = None) -> bool:
        self._close_conn()
        # 1) lockfile: lectura local de un archivo (coste ~0). Con la ruta
        #    de instalación ya guardada, PowerShell ya no se ejecuta nunca.
        if not self._from_lockfile(saved_install_dir):
            # 2) ¿está siquiera abierto el cliente? (tasklist, ~50 ms)
            if not self._ux_running():
                return False
            # 3) argumentos del proceso (PowerShell, ~300 ms, solo si no
            #    hay lockfile en ninguna ruta conocida)
            if not self._from_process():
                return False
        if self.connected() and self._test_lcu():
            return True
        # El lockfile puede estar obsoleto (crash previo, juego movido de
        # sitio...): reintentar con los argumentos reales del proceso.
        if self._from_process():
            return self._test_lcu()
        return False

    def _test_lcu(self) -> bool:
        """Test de conectividad. Usa /lol-summoner (disponible en todas las
        versiones del cliente, incluso antes de iniciar sesión); el clásico
        /lol-gameflow/v1/phase puede no existir en clientes nuevos."""
        try:
            st, _ = self.request("GET", "/lol-summoner/v1/current-summoner")
            if st != 200:
                self.port = None
                return False
            return True
        except LcuError:
            self.port = None
            return False

    def _from_process(self) -> bool:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", PS_QUERY],
                               capture_output=True, text=True, timeout=10)
            cl = (r.stdout or "") + (r.stderr or "")
        except Exception:
            return False
        m = re.search(r"--app-port=(\d+)", cl)
        t = re.search(r"--remoting-auth-token=([\w-]+)", cl)
        if not (m and t):
            return False
        self.port, self.token = int(m.group(1)), t.group(1)
        d = re.search(r'--install-directory="([^"]+)"', cl) or \
            re.search(r"--install-directory=(\S+)", cl)
        if d:
            self.install_dir = d.group(1).strip()
        return True

    def _from_lockfile(self, saved_install_dir: str | None) -> bool:
        candidates = []
        if saved_install_dir:
            candidates.append(os.path.join(saved_install_dir, "lockfile"))
        candidates += [
            r"C:\Riot Games\League of Legends\lockfile",
            r"D:\Riot Games\League of Legends\lockfile",
            r"E:\Riot Games\League of Legends\lockfile",
        ]
        for path in candidates:
            try:
                with open(path, encoding="utf-8") as f:
                    parts = f.read().strip().split(":")
                if len(parts) >= 4 and parts[0].startswith("LeagueClient"):
                    self.port = int(parts[2])
                    self.token = parts[3]
                    self.install_dir = os.path.dirname(path)
                    return True
            except Exception:
                continue
        return False

    # ---------------- HTTP ----------------

    def request(self, method: str, path: str, body=None):
        """(status, json) — json puede ser dict/list/str/None.

        Reutiliza una única conexión HTTPS al cliente (keep-alive) en vez
        de abrir y cerrar una por cada petición; si la conexión caducó,
        reintenta una vez con una nueva.
        """
        with self._lock:
            if not self.port:
                raise LcuError("sin conexión con el cliente")
            auth = base64.b64encode(("riot:" + self.token).encode()).decode()
            headers = {"Authorization": "Basic " + auth,
                       "Accept": "application/json",
                       "Content-Type": "application/json"}
            payload = json.dumps(body) if body is not None else None
            for attempt in range(2):
                try:
                    if self._conn is None:
                        self._conn = http.client.HTTPSConnection(
                            "127.0.0.1", self.port, context=self._ctx, timeout=6)
                    self._conn.request(method, path, body=payload,
                                        headers=headers)
                    r = self._conn.getresponse()
                    raw = r.read().decode("utf-8", "replace")
                    status = r.status
                    break
                except (OSError, http.client.HTTPException):
                    self._close_conn()
                    if attempt == 1:
                        raise LcuError(
                            "error de red con el cliente (¿se cerró?)")
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = raw
        return status, data

    def _close_conn(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    # ---------------- consultas ----------------

    def phase(self) -> str | None:
        st, d = self.request("GET", "/lol-gameflow/v1/phase")
        return d if st == 200 and isinstance(d, str) else None

    def champ_select(self) -> dict | None:
        st, d = self.request("GET", "/lol-champ-select/v1/session")
        return d if st == 200 and isinstance(d, dict) else None

    def gameflow(self) -> dict:
        try:
            st, d = self.request("GET", "/lol-gameflow/v1/session")
            return d if st == 200 and isinstance(d, dict) else {}
        except LcuError:
            return {}

    def summoner_id(self) -> int | None:
        st, d = self.request("GET", "/lol-summoner/v1/current-summoner")
        if st == 200 and isinstance(d, dict):
            return d.get("summonerId")
        return None

    def display_name(self) -> str:
        try:
            st, d = self.request("GET", "/lol-summoner/v1/current-summoner")
            if st == 200 and isinstance(d, dict):
                # clientes nuevos: displayName vacío, el nombre va en gameName
                return d.get("displayName") or d.get("gameName") or ""
        except LcuError:
            pass
        return ""

    # ---------------- páginas de runas ----------------

    def apply_rune_page(self, name: str, primary_style: int, sub_style: int,
                        perk_ids: list, fallback_perk_ids: list | None = None):
        """Aplica la página SIN destruir el estado actual si algo falla.

        Orden seguro (importante al final del draft, cuando el cliente
        bloquea la edición de perks):
        1) si ya existe una página 'BA:' → se actualiza EN ELLA (PUT)
        2) si no → se crea (POST); sin hueco → se sobrescribe la actual
        3) solo DESPUÉS de un cambio exitoso se borran 'BA:' sobrantes

        Así, si el cliente rechaza la escritura (p. ej. al lanzarse la
        partida), tu página anterior queda intacta en vez de quedarte
        a medias. Devuelve {"mode": "actualizada"|"creada"|"sobrescrita"}
        o lanza LcuError.
        """
        st, pages = self.request("GET", "/lol-perks/v1/pages")
        if st != 200 or not isinstance(pages, list):
            raise LcuError("no pude leer tus páginas de runas", st)

        # las páginas temporales del champ select no cuentan como hueco ni
        # se tocan (el cliente las gestiona solo)
        real = [p for p in pages if not p.get("isTemporary")]
        ours = [p for p in real
                if p.get("isEditable", True)
                and str(p.get("name", "")).startswith(NAME_PREFIX)]
        others = [p for p in real
                  if p not in ours and p.get("isEditable", True)]

        body = {"name": name, "primaryStyleId": primary_style,
                "subStyleId": sub_style, "selectedPerkIds": list(perk_ids),
                "current": True}

        def try_write(method, path):
            st2, resp = self.request(method, path, body)
            if st2 == 400 and fallback_perk_ids and \
                    list(fallback_perk_ids) != list(perk_ids):
                body["selectedPerkIds"] = list(fallback_perk_ids)
                st2, resp = self.request(method, path, body)
            return st2, resp

        # 1) reutilizar nuestra propia página 'BA:' (sin borrar nada antes)
        if ours:
            st2, resp = try_write("PUT", f"/lol-perks/v1/pages/{ours[0]['id']}")
            if st2 not in (200, 201, 204):
                # fallo no destructivo: la página anterior sigue intacta
                raise LcuError(f"el cliente rechazó la página "
                               f"(¿se lanzó la partida?): {_fmt_resp(resp)}",
                               st2)
            self._ensure_current(ours[0])
            self._cleanup_extra_ours(ours[1:])
            return {"mode": "actualizada"}

        # 2) sin página propia: crear si hay hueco
        st, inv = self.request("GET", "/lol-perks/v1/inventory")
        owned = int(inv.get("ownedPageCount", 2)) if isinstance(inv, dict) else 2
        if len(others) < owned:
            st2, resp = try_write("POST", "/lol-perks/v1/pages")
            if st2 in (200, 201):
                self._ensure_current(resp)
                return {"mode": "creada"}
            raise LcuError(f"el cliente rechazó la página "
                           f"(¿se lanzó la partida?): {_fmt_resp(resp)}", st2)

        # 3) sin hueco: sobrescribir la página actual (editable, como Blitz)
        st, cur = self.request("GET", "/lol-perks/v1/currentpage")
        if st == 200 and isinstance(cur, dict) and cur.get("isEditable"):
            st2, resp = try_write("PUT", f"/lol-perks/v1/pages/{cur.get('id')}")
            if st2 in (200, 201, 204):
                self._ensure_current(cur)
                return {"mode": "sobrescrita"}
            raise LcuError(f"no pude sobrescribir la página actual: "
                           f"{_fmt_resp(resp)}", st2)
        raise LcuError("no hay hueco para una página nueva: "
                       "borra una página de runas en el cliente "
                       f"(o renombra una a '{NAME_PREFIX} ...') para que "
                       "la app la recicle)")

    def _cleanup_extra_ours(self, extra_pages):
        """Borra páginas 'BA:' sobrantes SOLO tras un cambio exitoso."""
        for p in extra_pages:
            try:
                self.request("DELETE", f"/lol-perks/v1/pages/{p.get('id')}")
            except LcuError:
                pass

    def _ensure_current(self, page):
        if isinstance(page, dict) and page.get("current"):
            return
        pid = page.get("id") if isinstance(page, dict) else None
        if pid:
            try:
                self.request("PUT", "/lol-perks/v1/currentpage", pid)
            except LcuError:
                pass

    # ---------------- item sets (build en la tienda) ----------------

    def write_item_set(self, summoner_id: int, item_set: dict):
        """Añade/reemplaza nuestro item set sin tocar los demás."""
        for path in (f"/lol-item-sets/v1/item-sets/{summoner_id}/sets",
                     f"/lol-item-sets/v1/item-sets/{summoner_id}/item-sets"):
            st, cur = self.request("GET", path)
            if st != 200:
                continue
            if isinstance(cur, dict):
                sets = list(cur.get("itemSets") or [])
            elif isinstance(cur, list):
                sets = list(cur)
            else:
                continue
            sets = [s for s in sets
                    if not str(s.get("title", "")).startswith(NAME_PREFIX)]
            sets.append(item_set)
            st2, resp = self.request("PUT", path, {"itemSets": sets})
            if st2 in (200, 201, 204):
                return True
        raise LcuError("el cliente rechazó la importación de la build (item-sets)")
