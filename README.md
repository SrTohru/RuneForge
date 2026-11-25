# ⚒ Runeforge

**Runeforge** es una app local (uso personal) que hace dos cosas, lo más
simple posible:

1. **Runas automáticas**: detecta tu campeón en champ select y aplica la
   página de runas recomendada a tu cliente de LoL, ajustando el
   **fragmento defensivo según el daño (AD/AP) del equipo enemigo**.
2. **Builds recomendadas**: muestra items de inicio, core, botas,
   4º/5º/6º objeto, hechizos y orden de habilidades — con la alternativa
   de mayor winrate — y opcionalmente **importa la build a la tienda** de
   objetos del juego (item set).

Como Blitz.gg o DPM.lol, pero mínimo, en español y sin telemetría.

## Inicio rápido (instalación en Windows)

1. Descarga el ZIP de este repositorio y descomprímelo donde quieras.
2. **Clic derecho a `install.ps1` → "Ejecutar con PowerShell"**.
   - Localiza Python 3.10+ (y si no lo tienes, te ofrece instalarlo con winget).
   - Crea el acceso directo **Runeforge** en tu Escritorio y Menú Inicio,
     con ícono y **sin consola** (usa `pythonw.exe`).
3. Abre **Runeforge** desde el acceso directo y juega.
4. Para anclarlo a la barra de tareas: clic derecho al acceso → *Anclar a la barra de tareas*.

El `run.bat` es opcional: solo para depurar con consola visible.

Requisitos: Windows, cliente de League of Legends y Python 3.10+.

## Cómo se usa

1. Abre el cliente de LoL y Runeforge (el orden da igual).
2. Entra a champ select: al elegir tu campeón, la app descarga la build,
   **aplica las runas solas** y las muestra con íconos reales del juego.
3. También puedes buscar cualquier campeón manualmente y aplicar
   cualquier página con los botones dorados "Aplicar runas".

| Control | Qué hace |
|---|---|
| Aplicar runas automáticamente | Al elegir campeón, aplica la página más usada |
| Importar build a la tienda | Además escribe la build como item set (visible en la tienda in-game) |
| Elo | Filtro de datos de Lolalytics (all = todos los elos) |
| Ver build | Búsqueda manual de cualquier campeón/lane |

## Diseño

- Estilo **Hextech** (el del cliente de LoL): azul profundo + dorado,
  tarjetas con borde, chips y botones dorados.
- **Íconos reales del juego**: retratos de campeones, runas, árboles,
  fragmentos, objetos y hechizos (Data Dragon/CommunityDragon), con el
  tier del campeón coloreado y chips de estadísticas.
- Las miniaturas se descargan **una sola vez** (~45 de 2-4 KB por
  campeón) y quedan en caché para siempre.

## Rendimiento (medido, no prometido)

Medición real de la app corriendo en un PC normal (ventana abierta, cliente de LoL cerrado):

| Métrica | Esta app | Apps tipo Blitz/DPM (Electron) |
|---|---|---|
| RAM | **~46 MB** | 300–700 MB (Chromium multiproceso) |
| CPU en reposo | **<1–3%** (casi todo es el arranque) | 2–8% constante + overlay |
| Puertos a la escucha | **0** | Servidores locales / overlay |
| GPU / FPS | **0 — no toca el juego** | Overlay con hooks de render |
| Dependencias | Python stdlib puro (0 paquetes) | Electron + decenas de módulos |

Técnicas usadas:

- **Detección barata del cliente**: PowerShell (~300 ms) solo si no hay
  `lockfile` en ninguna ruta conocida; normalmente basta leer el
  lockfile (coste ~0). Antes de nada, `tasklist` (~50 ms) descarta si el
  cliente está cerrado.
- **Una única conexión HTTPS persistente** (keep-alive) al cliente.
- **Polling adaptativo**: 2 s en champ select, 4 s en lobby/partida,
  6 s mientras el cliente está cerrado.
- **Un fetch por campeón** (caché en memoria + disco, TTL 3 h); los
  íconos se descargan una vez y se reutilizan de disco.
- **Primero las runas, después lo bonito**: al detectar tu pick, aplica
  las runas antes de descargar íconos.
- Sin overlay, sin inyección, sin capturas de pantalla, sin GPU →
  **no afecta los FPS mientras juegas**.

## Seguridad y privacidad

- **Cero puertos a la escucha** (verificado con netstat): la app solo
  hace conexiones salientes; nada de tu PC queda expuesto a la WiFi/LAN.
- El **token del cliente de LoL** (lockfile) solo vive en RAM, se usa
  únicamente hacia `127.0.0.1` y nunca se escribe a disco.
- Conexiones externas (Lolalytics / DataDragon / CommunityDragon) por
  HTTPS **con verificación de certificados**, solo GETs, sin credenciales.
- El TLS "sin verificar" existe únicamente para el `127.0.0.1` del
  cliente (certificado autofirmado de Riot): loopback no se puede
  suplantar desde la red.
- Sin cuentas, sin telemetría, sin anuncios. Todo es stdlib de Python.
- Escribe solo: `settings.json` y caché de datos públicos en
  `%LOCALAPPDATA%\lol-build-assistant\cache`.

## Cómo funciona

- **LCU API**: el cliente de LoL expone una API HTTPS local (puerto y
  token desde `LeagueClientUx.exe` o su `lockfile`). La app usa
  endpoints de runas (`/lol-perks/v1/pages`), champ select
  (`/lol-champ-select/v1/session`) e item sets. Es el mismo mecanismo
  que usan Blitz/OP.GG/U.GG. Riot lo permite, aunque la API es "no
  soportada": algún parche podría romperla sin aviso.
- **Detección de champ select**: sondea `/lol-champ-select/v1/session`
  directamente (404 = no estás en selección). No depende de
  `/lol-gameflow/v1/phase`, que desapareció en los clientes de 2026.
- Compatibilidad descubierta validando contra el cliente real: el LCU
  devuelve **HTTP 201** al actualizar páginas (no 200), el nombre del
  invocador va en `gameName` (`displayName` va vacío) y la conexión se
  comprueba con `/lol-summoner` (disponible incluso antes de login).
- **Datos**: JSON público de Lolalytics (`a1.lolalytics.com/mega/`,
  `ep=build-full`, ventana de 30 días) + nombres/íconos oficiales de
  Data Dragon (es_ES). Sin claves de API.
- **Ajuste por composición**: clasifica a los campeones enemigos como
  AD/AP (heurística con etiquetas + lista curada); si predominan ≥3 de
  un tipo cambia el fragmento defensivo a Armadura (5002) o Resistencia
  mágica (5003). Solo toca esa fila; el resto es lo más usado en tu elo.
  En blind pick no se ven enemigos: aplica la página tal cual.

## Notas y limitaciones

- Crea páginas de runas con nombre `BA: <Campeón> · <Lane>`; las
  anteriores de la app se reciclan solas. Si todas tus páginas están
  ocupadas y ninguna es de la app, sobrescribe tu página actual (como
  hace Blitz).
- ARAM: usa los datos generales del campeón (sin lane) y sí aplica runas.
- **No usar en la región KR** (política de Riot para plugins del cliente).
- Si distribuyes la app públicamente, regístrala gratis en el Riot
  Developer Portal; para uso personal no hace falta.
- Si Lolalytics cambia su formato, la app mostrará el error en el pie de
  pantalla. Borrar `%LOCALAPPDATA%\lol-build-assistant\cache` fuerza
  re-descarga de datos.

## Archivos

| Archivo | Rol |
|---|---|
| `main.py` | GUI (tkinter, tema Hextech) + orquestador + worker de champ select |
| `lcu.py` | Conexión a la API local del cliente (runas, champ select, item sets) |
| `lolalytics.py` | Descarga/caché/parsing de builds desde Lolalytics |
| `static_data.py` | Datos e íconos estáticos (Data Dragon/CDragon) con caché |
| `make_ico.py` | Utilidad: convierte `app_icon.png` en `app.ico` (sin dependencias) |
| `selftest.py` | Autotest de datos/lógica sin cliente |
| `test_render.py` | Autotest del render de la interfaz |
| `validate_lcu.py` | Validación en vivo contra el cliente (conecta, lee, escribe y restaura) |
| `probe_lcu.py` | Mapa de endpoints de la LCU (útil si un parche rompe algo) |
| `app.ico` / `app_icon.png` | Ícono de la app (runa Conquistador) |
| `settings.json` | Preferencias (elo, auto-runas, etc.) |

## Solución de problemas

- **Un parche del juego rompió la app** (runas ya no se aplican o no
  conecta): ejecuta `python probe_lcu.py` y revisa qué endpoints siguen
  respondiendo; luego `python validate_lcu.py` para probar la ruta de
  escritura completa.
- **No hay hueco de páginas**: con tus slots llenos (como con 3/3), la app
  sobrescribe tu página *actual* al aplicar runas — igual que Blitz.
  Renombra una página a `BA: algo` para que la app la recicle en lugar de
  sobrescribir la actual.
- **Todo falla tras un parche**: borra `%LOCALAPPDATA%\lol-build-assistant\cache`.
