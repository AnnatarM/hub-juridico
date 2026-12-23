"""Piezas compartidas de la interfaz Streamlit."""

from __future__ import annotations

import html
import json
import math
import os
import time

import streamlit as st
from streamlit.errors import StreamlitDuplicateElementKey

from hub import version
from hub.datos import carga
from hub.datos.notion import explicar_error

_ALT_SCRIPT = "Script del HUB"


def _script(codigo: str) -> None:
    """Corre HTML con <script> en un iframe invisible (st.iframe reemplaza a components.v1.html).

    st.iframe no acepta height=0 (y con "content" mide la altura y da errores en la consola): va
    con 1 px y un título fijo, y el CSS de estilos() lo deja en 0 px, igual que antes.
    """
    st.iframe(codigo, height=1, alt=_ALT_SCRIPT)


def _secreto(clave: str) -> str:
    """Valor de una variable de entorno o, si no está, de .streamlit/secrets.toml."""
    if os.environ.get(clave, "").strip():
        return os.environ[clave].strip()
    try:
        # str(): en secrets.toml un valor sin comillas (CARGA_SEMANAL = true) llega como bool, no como texto.
        valor = st.secrets.get(clave)
        return "" if valor is None else str(valor).strip()
    except Exception:  # no existe secrets.toml
        return ""


def token_notion() -> str | None:
    """Token de la integración interna para el entorno activo.

    Primero NOTION_TOKEN_PRUEBAS / NOTION_TOKEN_PRODUCCION (según NOTION_ENTORNO), así en
    local caben los dos y solo se cambia NOTION_ENTORNO; si no está, NOTION_TOKEN.
    """
    from hub.datos.notion import claves_token

    for clave in claves_token(entorno_notion()):
        if valor := _secreto(clave):
            return valor
    return None


def entorno_notion() -> str:
    """'pruebas' o 'produccion' (por defecto). Variable NOTION_ENTORNO o secrets.toml."""
    return _secreto("NOTION_ENTORNO").lower() or "produccion"


_TTL_DATOS = 3600  # segundos; debe coincidir con el ttl de _datos_cacheados
_ultima_lectura: dict[str, float | None] = {"t": None}  # cuándo se leyó por última vez (en este proceso)


@st.cache_resource(ttl=_TTL_DATOS, show_spinner=False)  # la pantalla de carga es propia: pantalla_carga()
def _datos_cacheados(forzar: bool, version: int = carga.VERSION_CACHE) -> carga.Datos:
    """`version` solo es llave de la caché: al subir VERSION_CACHE (cambia la forma de los datos), la
    copia en memoria vieja ya no se usa. Sin esto, tras un `git pull` la app seguía con la tabla vieja."""
    d = carga.cargar(token_notion(), entorno=entorno_notion(), forzar=forzar)
    _ultima_lectura["t"] = time.time()
    return d


def pantalla_carga(titulo: str = "Preparando el Hub", pasos: tuple = ("Cobranza vigente", "Cobranza jurídica"),
                   sub: str = "Leyendo Notion. La primera vez del día tarda unos segundos."):
    """Pantalla de carga de marca mientras se lee Notion. Devuelve el contenedor para quitarla."""
    ph = st.empty()
    try:
        caja = ph.container(key="carga")
    except StreamlitDuplicateElementKey:
        # Ya se dibujó en esta vuelta: en el último minuto antes de que caduque la copia de Notion,
        # cada llamada a datos() (página, fuente, kpis…) quería dibujarla otra vez y la página se caía.
        return ph
    with caja:
        st.image("assets/logo-blanco.png" if tema() == "dark" else "assets/logo.png", width=113)
        st.html(
            '<div role="status" aria-live="polite" class="carga-texto">'
            f'<p class="carga-titulo">{html.escape(titulo)}</p>'
            '<div class="carga-barra" aria-hidden="true"><i></i></div>'
            '<p class="carga-pasos">' + "".join(f"<span>{html.escape(p)}</span>" for p in pasos) + "</p>"
            f'<p class="carga-sub">{html.escape(sub)}</p>'
            "</div>"
        )
    return ph


_ESPERA_RECARGA = 300  # segundos entre dos "Actualizar", sea quien sea: cada uno relee todo Notion
_ultima_forzada = {"t": 0.0}  # en memoria del proceso (Cloud Run corre una sola instancia)


def espera_recarga(ahora: float | None = None) -> int:
    """0 si ya se puede forzar la lectura de Notion (y la anota); si no, minutos que faltan."""
    ahora = time.time() if ahora is None else ahora
    falta = _ultima_forzada["t"] + _ESPERA_RECARGA - ahora
    if falta > 0:
        return math.ceil(falta / 60)
    _ultima_forzada["t"] = ahora
    return 0


def datos() -> carga.Datos:
    forzar = st.session_state.pop("forzar_recarga", False)
    if forzar and (minutos := espera_recarga()):
        forzar = False
        st.toast(f"Notion se volvió a leer hace poco. Podrás actualizar de nuevo en {minutos} min.",
                 icon=":material/schedule:")
    if forzar:
        _datos_cacheados.clear()
    # Solo se dibuja la pantalla de carga si de verdad toca leer (sin caché vigente): así no parpadea.
    t = _ultima_lectura["t"]
    en_frio = forzar or t is None or time.time() - t > _TTL_DATOS - 60
    carga_ph = pantalla_carga() if en_frio else None
    try:
        return _datos_cacheados(forzar)
    except Exception as e:  # noqa: BLE001  (los errores no se guardan en caché)
        st.error(f"**No se pudo leer Notion.** {explicar_error(e)}")
        if not os.environ.get("K_SERVICE"):  # solo en la computadora; Cloud Run define K_SERVICE
            st.caption(
                "Para revisar la conexión paso a paso: "
                "`.venv\\Scripts\\python scripts\\probar_conexion.py`"
            )
        if st.button("Reintentar"):
            st.rerun()
        st.stop()
    finally:  # con datos o con error, la pantalla de carga se quita
        if carga_ph is not None:
            carga_ph.empty()


_PAGINAS_URL = ("",)  # rutas de las vistas (app.py)


def tema() -> str:
    """'light' o 'dark': el tema que el navegador tiene puesto ahora."""
    return st.context.theme.type or "light"


def cambiar_tema() -> None:
    """Pasa al otro tema y recarga la página.

    Streamlit guarda el tema elegido en el navegador (localStorage), una entrada por
    ruta, y solo lo lee al cargar. Se escribe para todas las vistas y se recarga.
    """
    nuevo = "Light" if tema() == "dark" else "Dark"
    rutas = [f"/{p}" for p in _PAGINAS_URL]
    _script(
        f"""<script>
        const w = window.parent;
        for (const r of {rutas!r}) w.localStorage.setItem(`stActiveTheme-${{r}}-v2`, '"{nuevo}"');
        w.location.reload();
        </script>""")


_MIN_INACTIVIDAD = 20  # minutos sin mouse/teclado antes de cerrar la conexión (variable HUB_INACTIVIDAD_MIN)

_PAUSA_JS = """
(function () {
  if (window.__hubInactividad) return;
  window.__hubInactividad = true;
  var ms = __MS__, ultimo = Date.now();
  var marca = function () { ultimo = Date.now(); };
  ['mousemove', 'keydown', 'click', 'scroll', 'touchstart'].forEach(function (e) {
    window.addEventListener(e, marca, { passive: true, capture: true });
  });
  setInterval(function () {
    if (Date.now() - ultimo < ms) return;
    // Salir de la página cierra el websocket: Cloud Run deja de facturar la instancia.
    location.href = '/app/static/pausa.html';  // static/pausa.html (enableStaticServing en config.toml)
  }, 5000);
})();
"""


def cerrar_por_inactividad() -> None:
    """Cierra la conexión de una pestaña sin uso (Cloud Run factura mientras haya una abierta).

    Streamlit mantiene un websocket por pestaña y se reconecta solo si Cloud Run lo corta,
    así que el timeout del servicio no sirve: hay que salir de la página desde el navegador.
    El script se inyecta en la ventana principal (una sola vez) para que sobreviva a los reruns.
    """
    try:
        minutos = float(os.environ.get("HUB_INACTIVIDAD_MIN") or _MIN_INACTIVIDAD)
    except ValueError:
        minutos = _MIN_INACTIVIDAD
    js = _PAUSA_JS.replace("__MS__", str(int(minutos * 60_000)))
    _script(
        f"""<script>
        const d = window.parent.document;
        if (!window.parent.__hubInactividad) {{
          const s = d.createElement('script');
          s.textContent = {json.dumps(js)};
          d.head.appendChild(s);
        }}
        </script>""")


# Valores del tema oscuro para las piezas propias (barra, tarjetas, botones).
_CSS_OSCURO = """<style>
        :root {
            --tinta: #F3F4F6; --texto: #C3C8D0; --apagado: #9CA3AF;
            --pagina: #161717; --fondo: #161717; --fondo-2: #2A3445; --linea: #3A4558; --superficie: #1C2536;
            --anillo: rgba(255,255,255,.22); --foco: #8EA2FF;  /* foco 7.4:1 sobre el fondo */
            --sombra-tarjeta: #3A4558 0 0 0 1px, rgba(0,0,0,.25) 0 4px 8px 0,
                              rgba(0,0,0,.2) 0 16px 16px 0;
            --pista-fondo: rgba(255,255,255,.07);
            --pista-brillo: inset 0 1px 1px rgba(255,255,255,.16), inset 0 -4px 10px rgba(0,0,0,.28),
                            0 0 0 1px rgba(255,255,255,.08);
            --barra-fondo: rgba(28,37,54,.78); --barra-borde: rgba(255,255,255,.14);
            --barra-sombra: rgba(0,0,0,.35) 0 8px 24px 0, rgba(0,0,0,.25) 0 2px 6px 0;
        }
        @supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
            :root { --barra-fondo: var(--superficie); --pista-fondo: var(--fondo-2); } }
        @media (prefers-reduced-transparency: reduce) { :root { --barra-fondo: var(--superficie); --pista-fondo: var(--fondo-2); } }
        ::selection { background: #2142E7; color: #FFFFFF; }
        </style>"""


def estilos() -> None:
    """Ajustes que el tema de Streamlit no cubre (se llama una vez en app.py)."""
    st.html(
        """<style>
        /* Estilo del DESIGN.md "Arcade": lienzo blanco/gris, un solo azul para acción,
           vista activa y foco; elevación con sombras difusas de varias capas.
           Mismos valores que .streamlit/config.toml (tema claro; el oscuro en _CSS_OSCURO). */
        :root {
            --azul: #2142E7; --azul-osc: #182FA5;
            --tinta: #111827; --texto: #4B5563; --apagado: #70747D;
            --pagina: #FFFFFF; --fondo: #F9FAFB; --fondo-2: #F3F4F6; --linea: #E5E7EB; --superficie: #FFFFFF;
            --anillo: rgba(17,24,39,.16); --foco: #2142E7;
            /* Barra flotante de vidrio (desviación del md, que la pide plana y sin sombra). */
            --barra-fondo: rgba(255,255,255,.80); --barra-borde: rgba(17,24,39,.10);
            --barra-sombra: rgba(17,24,39,.10) 0 8px 8px 0, rgba(17,24,39,.06) 0 4px 4px 0,
                            rgba(17,24,39,.06) 0 2px 2px 0;
            /* Pista de las vistas, también de vidrio: tinte tenue, brillo arriba y sombra interior abajo. */
            --pista-fondo: rgba(17,24,39,.05);
            --pista-brillo: inset 0 1px 1px rgba(255,255,255,.75), inset 0 -4px 10px rgba(17,24,39,.07),
                            0 0 0 1px rgba(17,24,39,.07);
            --sombra-boton: rgba(17,24,39,.04) 0 2px 2px -1px, rgba(17,24,39,.04) 0 4px 4px -2px,
                            rgba(17,24,39,.04) 0 8px 8px 0, rgba(17,24,39,.04) 0 16px 16px 0;
            --sombra-tarjeta: rgba(17,24,39,.12) 0 0 0 1px, rgba(17,24,39,.03) 0 2px 2px -2px,
                              rgba(17,24,39,.03) 0 4px 4px 0, rgba(17,24,39,.03) 0 8px 8px 0,
                              rgba(17,24,39,.03) 0 16px 16px 0;
        }
        html, body, [data-testid="stApp"] { font-feature-settings: 'cv11', 'ss01'; }

        /* La barra superior propia reemplaza al encabezado de Streamlit (se oculta). */
        :root { --lado: 2rem; }
        @media (max-width: 768px) { :root { --lado: 1rem; } }
        [data-testid="stMainBlockContainer"] { padding-top: 0 !important;
            padding-left: var(--lado) !important; padding-right: var(--lado) !important; }
        header[data-testid="stHeader"] { display: none; }

        /* Barra superior FLOTANTE de vidrio: separada del borde (12px), esquinas de 20px, borde fino,
           sombra de varias capas y fondo translúcido con desenfoque; fija al hacer scroll, con el
           contenido pasando por debajo. Alineada con el ancho del contenido. 64px de alto.
           Desviación deliberada del md ("sin sombra ni desenfoque"), pedida por Ángel. */
        /* Lo fijo va en el envoltorio de Streamlit (si va en la barra, el envoltorio la encierra).
           El envoltorio no recibe clics (solo la barra): así no tapa lo que pasa por debajo. */
        [data-testid="stLayoutWrapper"]:has(> .st-key-barra) { position: sticky; top: 0; z-index: 999990;
            pointer-events: none; }  /* el hueco de 16px con la franja lo da el gap de Streamlit */
        .st-key-barra { pointer-events: auto; background: var(--barra-fondo);
                        -webkit-backdrop-filter: blur(16px) saturate(140%); backdrop-filter: blur(16px) saturate(140%);
                        border: 1px solid var(--barra-borde); border-radius: 20px; box-shadow: var(--barra-sombra);
                        margin: 12px 0 0; width: 100% !important; max-width: none;
                        min-height: 64px !important; flex-wrap: nowrap; padding: 0 12px; }
        /* Sin vidrio (navegador viejo o "reducir transparencia"): fondo sólido. */
        @supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
            :root { --barra-fondo: var(--superficie); --pista-fondo: var(--fondo-2); } }
        @media (prefers-reduced-transparency: reduce) { :root { --barra-fondo: var(--superficie); --pista-fondo: var(--fondo-2); }
            .st-key-barra { backdrop-filter: none; -webkit-backdrop-filter: none; } }
        /* La barra se compacta por pasos según el ancho, para que nada se salga por la derecha:
           1) primer nombre en vez del completo, 2) solo ícono de perfil y "Actualizar" solo ícono,
           3) sin "Ayuda", 4) vistas solo con ícono (el texto queda para lectores de pantalla), 5) angosta: dos filas. */
        /* El primer nombre solo se ve entre 1361 y 1600 px. */
        @media (min-width: 1601px), (max-width: 1360px) {
            [data-testid="stLayoutWrapper"]:has(> .st-key-perfil-corto) { display: none; } }
        @media (max-width: 1600px) {
            .st-key-barra { gap: 1rem !important; }
            [data-testid="stLayoutWrapper"]:has(> .st-key-perfil-nombre) { display: none; } }
        @media (max-width: 1360px) {
            .st-key-perfil { padding: 0; }
            .st-key-barra [data-testid="stBaseButton-primary"] { width: 40px; min-width: 40px; height: 40px; padding: 0;
                justify-content: center; }
            .st-key-barra [data-testid="stBaseButton-primary"] p { position: absolute; width: 1px; height: 1px;
                overflow: hidden; clip: rect(0 0 0 0); } }
        @media (max-width: 1260px) {
            .st-key-cuenta { padding-left: 8px; }
            .st-key-nav [data-testid="stPageLink-NavLink"] { padding: 0 12px; }
            .st-key-ayuda { display: none; } }
        /* A 1024 px las vistas todavía caben con texto. */
        @media (max-width: 999px) {
            .st-key-nav [data-testid="stPageLink-NavLink"] p { position: absolute; width: 1px; height: 1px;
                overflow: hidden; clip: rect(0 0 0 0); } }
        @media (max-width: 900px) {
            .st-key-barra { gap: .5rem !important; }
            .st-key-hero .st-key-centro h1 { font-size: 2rem !important; line-height: 1.2 !important; padding-bottom: .25rem !important; }
            .st-key-resumen [data-testid="stMetricValue"] { font-size: 1.25rem !important; } }
        /* Angosta (tableta vertical, teléfono): no cabe en una fila. Arriba logo, Actualizar y cuenta; las vistas bajan a una
           segunda fila a todo lo ancho. Sin perfil. */
        @media (max-width: 840px) {
            .st-key-barra { flex-wrap: wrap; padding: 8px; row-gap: 8px !important; }
            .st-key-barra [data-testid="stElementContainer"] img { height: 20px !important; }
            .st-key-barra [data-testid="stElementContainer"]:has(img) { flex: 0 0 94px !important; width: 94px !important; }
            [data-testid="stLayoutWrapper"]:has(> .st-key-perfil) { display: none !important; }
            .st-key-cuenta { padding-left: 4px; }
            [data-testid="stLayoutWrapper"]:has(> .st-key-nav) { order: 10; flex: 1 0 100% !important; width: 100% !important; }
            .st-key-nav { width: 100% !important; justify-content: space-between; } }
        /* Lo que se desplaza a la vista (detalle del cliente, foco con Tab) no debe quedar bajo la barra. */
        [data-testid="stMain"] { scroll-padding-top: 96px; }
        /* Iframes de _script(): solo corren código; alto 0 como el antiguo components.html(height=0). */
        iframe[title="Script del HUB"],
        [data-testid="stElementContainer"]:has(> iframe[title="Script del HUB"]) { height: 0 !important; flex-basis: 0 !important; }
        .st-key-detalle { scroll-margin-top: 96px; }
        .st-key-barra [data-testid="stElementToolbar"] { display: none; }
        .st-key-barra [data-testid="stElementContainer"]:has(iframe) { display: none; }  /* scripts: sin hueco */
        .st-key-barra img { height: 24px !important; width: auto !important; margin-left: 4px; }
        /* Vistas directo en la barra: pista gris con una píldora oscura que se desliza hasta la
           vista elegida. La píldora es del ancho de toda la pista y solo se ve el tramo del
           recorte (clip-path), así el movimiento no recalcula el layout. La posición la pone el
           script de barra_superior() en --ind-left / --ind-right (y marca data-mov); sin eso, la
           vista activa solo lleva un relleno tenue. 220 ms con ease-out fuerte, sin rebote. */
        .st-key-nav { position: relative; background: var(--pista-fondo); box-shadow: var(--pista-brillo);
                      -webkit-backdrop-filter: blur(12px) saturate(150%); backdrop-filter: blur(12px) saturate(150%);
                      border-radius: 999px;
                      padding: 4px; gap: 0 !important; --ease-out: cubic-bezier(0.23, 1, 0.32, 1); }
        .st-key-nav::before { content: ""; position: absolute; inset: 0; background: var(--tinta);
            clip-path: inset(4px var(--ind-right, 0px) 4px var(--ind-left, 0px) round 20px);
            transition: clip-path 220ms var(--ease-out); }
        .st-key-nav[data-mov="fijo"]::before { transition: none; }
        .st-key-nav:not([data-mov])::before { display: none; }
        /* Que cada vista ocupe lo que mide su texto (si no, "Soporte técnico" se corta con …). */
        .st-key-nav [data-testid="stLayoutWrapper"], .st-key-nav [data-testid="stVerticalBlock"],
        .st-key-nav [data-testid="stElementContainer"] { flex: none !important; width: auto !important; }
        .st-key-nav [data-testid="stPageLink-NavLink"] p { white-space: nowrap; overflow: visible; text-overflow: clip; }
        .st-key-nav [data-testid="stPageLink-NavLink"] { position: relative; z-index: 1; height: 40px;
            padding: 0 16px; border-radius: 999px; gap: 8px; }
        .st-key-nav [data-testid="stPageLink-NavLink"] * { color: var(--texto) !important; font-weight: 500;
            font-size: .9375rem; transition: color 150ms ease; }
        .st-key-nav [data-testid="stPageLink-NavLink"]:hover { background: transparent; }
        /* El hover solo con mouse: en pantallas táctiles se queda "pegado" después de tocar. */
        @media (hover: hover) and (pointer: fine) {
            .st-key-nav [data-testid="stPageLink-NavLink"]:hover * { color: var(--tinta) !important; } }
        /* Texto blanco sobre la píldora, también con el mouse encima (por eso la regla es más específica). */
        .st-key-nav[data-mov]:not([data-sel]) [class*="st-key-activa-"] [data-testid="stPageLink-NavLink"] *,
        .st-key-nav[data-mov]:not([data-sel]) [class*="st-key-activa-"] [data-testid="stPageLink-NavLink"]:hover * {
            color: var(--superficie) !important; font-weight: 600; }
        /* Al hacer clic la píldora se mueve de inmediato (data-sel marca la vista pulsada) sin
           esperar a que cargue la vista nueva; el texto sigue a la píldora. */
        .st-key-nav[data-sel] [data-testid="stPageLink-NavLink"][data-sel] *,
        .st-key-nav[data-sel] [data-testid="stPageLink-NavLink"][data-sel]:hover * {
            color: var(--superficie) !important; font-weight: 600; }
        /* Mientras el script no ha puesto la píldora (o si falla): la activa en negritas y con relleno tenue. */
        .st-key-nav:not([data-mov]) [class*="st-key-activa-"] [data-testid="stPageLink-NavLink"] {
            background: color-mix(in srgb, var(--tinta) 10%, transparent); }
        .st-key-nav:not([data-mov]) [class*="st-key-activa-"] [data-testid="stPageLink-NavLink"] * { font-weight: 600; }
        @media (prefers-reduced-motion: reduce) { .st-key-nav::before { transition-duration: .01s !important; } }

        /* Pantalla de carga (pantalla_carga): logo, barra que se desliza y los 3 pasos que se
           iluminan por turno. Solo opacity/transform (no animan el layout). */
        /* Capa fija del tamaño de la ventana: centra el mensaje en horizontal y vertical sin
           depender de alturas; bajo la barra superior y sin tapar clics. */
        /* Fondo del tema: al volver a leer Notion tapa lo que ya estaba en pantalla (gris de "viejo"). */
        .st-key-carga { position: fixed; inset: 0; z-index: 5; pointer-events: none;
                        background: var(--pagina);
                        display: flex; flex-direction: column; align-items: center; justify-content: center;
                        text-align: center; gap: 1.5rem !important; }
        .st-key-carga img { margin: 0 auto; }
        .carga-texto { display: flex; flex-direction: column; align-items: center; gap: .9rem; }
        .carga-texto p { margin: 0; }
        .carga-titulo { font-size: 1.375rem; font-weight: 600; letter-spacing: -.01em; color: var(--tinta); }
        .carga-sub { font-size: .875rem; color: var(--apagado); max-width: 32ch; line-height: 1.5; }
        .carga-barra { width: min(280px, 70vw); height: 4px; border-radius: 999px;
                       background: var(--fondo-2); overflow: hidden; }
        .carga-barra i { display: block; width: 40%; height: 100%; border-radius: inherit;
                         background: var(--foco); animation: carga-desliza 1.4s cubic-bezier(.4,0,.2,1) infinite; }
        .carga-pasos { display: flex; gap: 1.25rem; font-size: .9375rem; font-weight: 500; color: var(--texto); }
        .carga-pasos span { opacity: .4; animation: carga-paso 3.6s ease-in-out infinite; }
        .carga-pasos span:nth-child(2) { animation-delay: 1.2s; }
        .carga-pasos span:nth-child(3) { animation-delay: 2.4s; }
        @keyframes carga-desliza { from { transform: translateX(-100%); } to { transform: translateX(250%); } }
        @keyframes carga-paso { 0%, 28% { opacity: 1; } 38%, 100% { opacity: .4; } }
        @media (prefers-reduced-motion: reduce) {
            .carga-barra i { animation: none; width: 100%; opacity: .55; }
            .carga-pasos span { animation: none; opacity: .85; } }

        /* Franja azul sólido detrás del título de cada vista (el único lugar con color en
           grande); todo el texto encima va en blanco (contraste 6.9:1). */
        .st-key-hero { margin: 0 calc(-1 * var(--lado)) 1.5rem;
                       width: calc(100% + 2 * var(--lado)) !important; max-width: none;
                       padding: 2rem var(--lado) 1.75rem; background: var(--azul); }
        .st-key-hero h1 { color: #FFFFFF !important; }
        .st-key-hero [data-testid="stCaptionContainer"],
        .st-key-hero [data-testid="stCaptionContainer"] * { color: rgba(255,255,255,.92) !important; }
        /* "Actualizado …": pegado a la derecha, más chico y más tenue (aún 5.1:1 sobre el azul). */
        .st-key-hero-der { justify-content: flex-end; }
        .st-key-hero-der [data-testid="stCaptionContainer"] { text-align: right; width: 100%; }
        .st-key-hero-der [data-testid="stCaptionContainer"],
        .st-key-hero-der [data-testid="stCaptionContainer"] * { font-size: .75rem !important;
            color: rgba(255,255,255,.78) !important; font-variant-numeric: tabular-nums; }
        .st-key-hero ::selection { background: #FFFFFF; color: var(--azul); }

        /* Inicio: titular, selector y campo de búsqueda centrados sobre la franja azul, que ocupa
           buena parte de la pantalla (alto de la ventana menos la barra y los datos de abajo). */
        .st-key-hero:has(.st-key-centro) { display: flex; flex-direction: column; justify-content: center;
            min-height: max(340px, calc(100vh - 450px)); }
        .st-key-centro { max-width: 960px; width: 100%; margin: 0 auto; padding: 1rem 0 1.25rem; gap: .75rem; }
        .st-key-centro h1 { font-size: 2.875rem !important; line-height: 1.15 !important; text-align: center; margin: 0; padding-bottom: .25rem !important; }
        .st-key-centro [data-testid="stCaptionContainer"] { text-align: center; margin: 0 0 .75rem; font-size: 1rem; }
        .st-key-centro [data-testid="stElementContainer"]:has([data-testid="stButtonGroup"]) { display: flex; justify-content: center; width: 100%; align-self: stretch; }
        .st-key-inicio-form { max-width: 720px; width: 100%; margin: .5rem auto 0; background: var(--superficie);
            border-radius: 16px !important; padding: 6px 10px !important; box-shadow: var(--sombra-tarjeta); border: none !important; text-align: left; }
        .st-key-inicio-form [data-baseweb="select"] > div { border: none !important; background: transparent !important;
            box-shadow: none !important; min-height: 52px; font-size: 1.125rem; }
        .st-key-inicio-form [data-baseweb="select"] svg { display: none; }  /* sin flecha: es un buscador, no una lista */

        /* Títulos: Inter 700 con tracking negativo; secciones en 600. */
        h1 { font-size: 2.25rem !important; font-weight: 700 !important; letter-spacing: -0.02em;
             line-height: 1.2 !important; color: var(--tinta) !important; padding-bottom: .25rem !important; }
        h3 { font-size: 1.25rem !important; font-weight: 600 !important; letter-spacing: -0.007em;
             color: var(--tinta) !important; }

        /* Textos secundarios y etiquetas. */
        [data-testid="stCaptionContainer"] { opacity: 1 !important; color: var(--texto); }
        [data-testid="stWidgetLabel"] p { font-size: .875rem !important; font-weight: 500;
                                          color: var(--tinta) !important; }

        /* Campos: radio 16px. */
        [data-baseweb="select"] > div, [data-baseweb="input"], [data-baseweb="base-input"] {
            border-radius: 16px !important; }

        /* Resumen: una sola línea (número y nombre juntos), sin tarjeta, para que la tabla quede más arriba. */
        .st-key-resumen { padding: .25rem 2rem .25rem 0; min-height: 2.25rem; justify-content: center; }
        .st-key-resumen [data-testid="stHorizontalBlock"] { gap: 2rem; justify-content: flex-start; flex-wrap: wrap; }
        .st-key-resumen [data-testid="stColumn"] { flex: 0 0 auto !important; width: auto !important; min-width: 0 !important; }
        .st-key-resumen [data-testid="stMetric"] > div { display: flex; flex-direction: row-reverse; align-items: baseline;
                                                         justify-content: flex-end; gap: .5rem; }
        [data-testid="stMetric"] { border: none !important; padding: 0 !important; background: none; }
        [data-testid="stMetricLabel"] p { font-size: .875rem !important; font-weight: 500; color: var(--texto); }
        [data-testid="stMetricLabel"] * { white-space: normal !important; overflow: visible !important; }
        [data-testid="stMetricValue"] { font-size: 1.375rem !important; font-weight: 700;
                                        letter-spacing: -0.015em;
                                        font-variant-numeric: tabular-nums; color: var(--tinta); }
        /* Filtros activos: un chip por filtro, con el valor completo (sin recortar). */
        .chips-filtro { display: flex; flex-wrap: wrap; gap: .375rem; align-items: center; }
        .chip-filtro { display: inline-flex; gap: .375rem; padding: .1875rem .625rem; border-radius: 999px;
                       background: var(--fondo-2); border: 1px solid var(--linea);
                       font-size: .8125rem; color: var(--tinta); }
        .chip-filtro b { font-weight: 600; color: var(--texto); }
        [class*="_activos"] [data-testid="stElementContainer"] { width: auto !important; flex: 0 1 auto !important; }
        /* Ventana de "Más filtros": ancha para dos filtros por fila. */
        [data-testid="stPopoverBody"] { min-width: min(30rem, 92vw); }

        /* Tablas y paneles: tarjeta blanca, radio 16px, anillo fino + sombra difusa. */
        [data-testid="stDataFrame"] { border: none; box-shadow: var(--sombra-tarjeta);
                                      border-radius: 16px; overflow: hidden; }
        .st-key-detalle { border: none !important; box-shadow: var(--sombra-tarjeta);
                          border-radius: 16px !important; padding: 2rem !important; background: var(--superficie); }
        [data-testid="stExpander"] details { border-color: var(--linea) !important; border-radius: 16px !important; }
        /* Panel lateral del cliente (a la derecha de la tabla). Se queda a la vista al
           bajar la página y, si es más alto que la pantalla, se desplaza por dentro. */
        .st-key-panel-cliente { border: none !important; box-shadow: var(--sombra-tarjeta); border-radius: 16px !important;
                                padding: 1.25rem 1.5rem !important; background: var(--superficie);
                                position: sticky; top: 5.5rem; max-height: calc(100vh - 7rem); overflow-y: auto; }
        [data-testid="stColumn"]:has(.st-key-panel-cliente) { align-self: flex-start; position: sticky; top: 5.5rem; }
        /* Pestañas de clientes del panel: nombre + ✕; la activa subrayada en azul. */
        .st-key-pestanas { border-bottom: 1px solid var(--linea); margin-bottom: .5rem; row-gap: 0 !important; }
        [class*="st-key-pestana_"] { border-bottom: 2px solid transparent; margin-bottom: -1px; width: auto !important;
                                     flex-wrap: nowrap !important; flex: 0 0 auto !important; }
        [class*="st-key-pestana_"] > div { width: auto !important; flex: 0 0 auto !important; }
        .st-key-pestanas > * { flex: 0 0 auto !important; width: auto !important; min-width: 0 !important; }
        [class*="st-key-pestana_on_"] { border-bottom-color: var(--foco); }
        [class*="st-key-pestana_"] button { box-shadow: none !important; padding: .35rem .25rem !important;
                                            min-height: 0 !important; font-size: .85rem; color: var(--texto); }
        [class*="st-key-pestana_on_"] button { color: var(--foco); }
        [class*="st-key-pestana_"] [class*="st-key-quitar_"] button { padding: .35rem 0 .35rem .1rem !important; opacity: .6; }
        [class*="st-key-pestana_"] [class*="st-key-quitar_"] button:hover { opacity: 1; }
        /* Sin cliente elegido, la columna del panel se esconde y la tabla usa todo el ancho. */
        [data-testid="stColumn"]:has(.st-key-panel-vacio) { display: none; }
        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-panel-vacio) > [data-testid="stColumn"] {
            flex: 1 1 100% !important; width: 100% !important; max-width: 100% !important; }

        /* Botones: radio 12px, peso 600, sombra de varias capas con anillo
           (azul oscuro en el principal, gris en los demás). */
        [data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-primary"],
        [data-testid="stLinkButton"] a { border-radius: 12px !important; font-weight: 600; border: none !important; }
        [data-testid="stBaseButton-secondary"], [data-testid="stLinkButton"] a[kind="secondary"] {
            box-shadow: var(--sombra-boton), var(--anillo) 0 0 0 1px; color: var(--tinta); }
        [data-testid="stBaseButton-primary"], [data-testid="stLinkButton"] a[kind="primary"] {
            box-shadow: var(--sombra-boton), var(--azul-osc) 0 0 0 1px; }
        [data-testid="stBaseButton-primary"]:hover, [data-testid="stLinkButton"] a[kind="primary"]:hover {
            background: var(--azul-osc) !important; }
        /* Foco del teclado: contorno de 2px en --foco (azul de marca; en oscuro, azul claro). */
        [data-testid^="stBaseButton"]:focus-visible, [data-testid="stLinkButton"] a:focus-visible,
        [data-testid="stPageLink-NavLink"]:focus-visible,
        [data-testid="stButtonGroup"] button:focus-visible {
            outline: 2px solid var(--foco) !important; outline-offset: 2px; box-shadow: none; }
        [data-baseweb="input"]:focus-within, [data-baseweb="select"] > div:focus-within {
            border-color: var(--foco) !important; box-shadow: 0 0 0 1px var(--foco) !important; }

        /* Selector segmentado (Agrupar por): pista gris; la opción activa es una pestaña
           blanca que se levanta con sombra, no un relleno de color. */
        [data-testid="stButtonGroup"] > div { background: var(--fondo-2); border-radius: 12px;
                                              padding: 4px; gap: 2px; width: fit-content; }
        [data-testid="stButtonGroup"] button { border: none !important; background: transparent !important;
            border-radius: 9px !important; color: var(--texto) !important; font-weight: 500;
            box-shadow: none !important; }
        [data-testid="stButtonGroup"] button:hover { color: var(--tinta) !important; }
        /* aria-checked: una opción (Agrupar por); aria-pressed: varias (pills del mapa, Semáforo). */
        [data-testid="stButtonGroup"] button[aria-checked="true"],
        [data-testid="stButtonGroup"] button[aria-pressed="true"] { background: var(--superficie) !important;
            color: var(--tinta) !important; font-weight: 600;
            box-shadow: rgba(17,24,39,.1) 0 0 0 1px, rgba(17,24,39,.06) 0 2px 4px -1px !important; }
        [data-testid="stButtonGroup"] button p { color: inherit !important; }  /* sin tocar los :color[…] del texto */

        ::selection { background: #DCE3FF; color: var(--tinta); }

        /* Pie de página: línea fina arriba y texto chico; al fondo de la ventana en vistas cortas. */
        [data-testid="stMainBlockContainer"] { display: flex; flex-direction: column; min-height: 100vh; padding-bottom: 0 !important; }
        [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] { flex: 1; }
        [data-testid="stLayoutWrapper"]:has(> .st-key-pie) { order: 999; margin-top: auto; }  /* al final, aunque se cree antes */
        .st-key-pie { border-top: 1px solid var(--linea); margin-top: 1rem; padding: 1rem 0 1.25rem; }
        .st-key-pie [data-testid="stCaptionContainer"] { font-size: .8125rem; color: var(--apagado); }
        .st-key-pie [data-testid="stElementContainer"]:last-child [data-testid="stCaptionContainer"] { text-align: right; }

        /* Página de acceso (login, acceso no permitido, cerraste sesión): pantalla dividida, panel azul
           de bienvenida a la izquierda y el formulario a la derecha. Ocupa toda la ventana. */
        [data-testid="stMainBlockContainer"]:has(.st-key-acceso) { padding: 0 !important; max-width: none !important; }
        .st-key-acceso { gap: 0 !important; min-height: 100vh; flex-wrap: nowrap; align-items: stretch; }
        [data-testid="stLayoutWrapper"]:has(> .st-key-acceso-izq) { flex: 1.5 1 0; min-width: 0; }
        [data-testid="stLayoutWrapper"]:has(> .st-key-acceso-der) { flex: 1 1 0; min-width: 0; }
        .st-key-acceso-izq { min-height: 100vh; height: 100%; justify-content: center; gap: 1.5rem; padding: 3rem clamp(2rem, 7vw, 7rem);
            background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 800 900' fill='none' stroke='%23ffffff' stroke-opacity='.10' stroke-width='1.5'%3E%3Cpath d='M-60 960C240 700 470 420 500 40'/%3E%3Cpath d='M20 990C330 720 560 470 590 120'/%3E%3Cpath d='M110 1010C420 740 650 520 690 210'/%3E%3Cpath d='M200 1020C500 770 730 580 790 300'/%3E%3Cpath d='M-150 920C150 680 380 380 400 -20'/%3E%3C/svg%3E") center / cover no-repeat, linear-gradient(165deg, #2B49F0 0%, #1B2BB0 100%); }
        .st-key-acceso-izq h1 { color: #FFFFFF !important; font-size: clamp(2.25rem, 4.5vw, 4rem) !important; line-height: 1.1 !important;
            letter-spacing: -0.025em; padding: 0 !important; max-width: 14ch; }
        .st-key-acceso-izq p { color: rgba(255,255,255,.9) !important; font-size: 1.125rem; line-height: 1.55; max-width: 34rem; }
        .st-key-acceso-izq [data-testid="stElementContainer"]:has([data-testid="stCaptionContainer"]) {
            position: absolute; left: clamp(2rem, 7vw, 7rem); bottom: 2.5rem; }
        .st-key-acceso-izq [data-testid="stCaptionContainer"] * { color: rgba(255,255,255,.75) !important; }
        .st-key-acceso-izq { position: relative; }
        .st-key-acceso-der { height: 100%; justify-content: center; align-items: center; padding: 3rem clamp(2rem, 5vw, 6rem); }
        .st-key-acceso-form { max-width: 420px; width: 100%; gap: .5rem; }
        .st-key-acceso-form h2 { font-size: 2rem !important; line-height: 1.2 !important; letter-spacing: -0.02em; padding: 0 0 .75rem !important; margin: 0; }
        .st-key-acceso-form h2, .st-key-acceso-form [data-testid="stCaptionContainer"] { text-align: center; }
        .st-key-acceso-form [data-testid="stCaptionContainer"] { font-size: .9375rem; }
        .st-key-login-ms button, .st-key-login-salir button { position: relative; height: 52px; border-radius: 12px !important;
            background: var(--tinta) !important; color: var(--superficie) !important; box-shadow: none !important; font-size: 1rem;
            margin-top: 1.25rem; transition: opacity 150ms ease; }
        .st-key-login-ms button p, .st-key-login-salir button p { color: var(--superficie) !important; }
        @media (hover: hover) and (pointer: fine) {
            .st-key-login-ms button:hover, .st-key-login-salir button:hover { opacity: .88; } }
        /* Logo de Microsoft sobre un cuadro blanco, a la izquierda del botón. */
        .st-key-login-ms button::before { content: ""; position: absolute; left: 14px; top: 50%; width: 28px; height: 28px;
            transform: translateY(-50%); border-radius: 7px; background: #FFFFFF center / 16px no-repeat
            url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 23 23'%3E%3Cpath fill='%23f35325' d='M1 1h10v10H1z'/%3E%3Cpath fill='%2381bc06' d='M12 1h10v10H12z'/%3E%3Cpath fill='%2305a6f0' d='M1 12h10v10H1z'/%3E%3Cpath fill='%23ffba08' d='M12 12h10v10H12z'/%3E%3C/svg%3E"); }
        /* Pantallas angostas: el panel azul pasa arriba y se queda con el logo y el saludo. */
        @media (max-width: 900px) {
            .st-key-acceso { flex-direction: column; min-height: 0; }
            [data-testid="stLayoutWrapper"]:has(> .st-key-acceso-izq), [data-testid="stLayoutWrapper"]:has(> .st-key-acceso-der) { flex: none; width: 100%; }
            .st-key-acceso-izq { min-height: 0; padding: 2rem 1.5rem 3.5rem; }
            .st-key-acceso-izq p { display: none; }
            .st-key-acceso-izq [data-testid="stCaptionContainer"] { display: none; }
            .st-key-acceso-der { padding: 2rem 1.5rem; } }

        /* Iconos de la barra (modo oscuro, cerrar sesión): cuadros de 40px, sin borde,
           gris que se oscurece al pasar el mouse; separados de los botones por una línea. */
        .st-key-cuenta { border-left: 1px solid var(--linea); padding-left: 12px; }
        /* Perfil: ícono de cuenta y nombre (el nombre se recorta con … si es largo; en pantallas
           angostas queda solo el ícono). */
        .st-key-perfil { height: 40px; padding: 0 8px 0 2px; gap: 6px !important; }
        .st-key-perfil p:has(span[role="img"]) { display: flex; align-items: center; justify-content: center;
            width: 32px; height: 32px; max-width: none; overflow: visible; border-radius: 50%;
            font-size: 20px; line-height: 1; color: var(--foco);
            background: color-mix(in srgb, var(--foco) 14%, transparent); }
        .st-key-perfil p { margin: 0; color: var(--tinta); font-size: .875rem; font-weight: 600; white-space: nowrap;
            max-width: 170px; overflow: hidden; text-overflow: ellipsis; }
        .st-key-cuenta button { width: 40px; height: 40px; min-height: 40px; padding: 0;
            justify-content: center; border-radius: 12px !important; color: var(--texto) !important; }
        .st-key-cuenta button:hover { background: var(--fondo-2) !important; color: var(--tinta) !important; }
        /* Ícono de información (¿Cómo se calcula?): sin la flechita del popover, en un cuadro de 40px. */
        .st-key-info-calculo button { border: 0 !important; background: transparent !important; box-shadow: none !important; }
        .st-key-info-calculo button div[aria-hidden="true"] { display: none; }
        .st-key-info-calculo button:focus-visible { outline: 2px solid var(--foco) !important; outline-offset: 2px; }
        /* Íconos (?) de ayuda: la marca mide 16px; el área de clic y de toque se extiende sin cambiar lo que se ve. */
        [data-testid="stTooltipHoverTarget"] button { position: relative; }
        [data-testid="stTooltipHoverTarget"] button::after { content: ""; position: absolute; inset: -.5rem; }
        [data-testid="stTooltipHoverTarget"] button:focus-visible {
            outline: 2px solid var(--foco); outline-offset: 2px; border-radius: 4px; }
        /* Solo icono: el texto queda para lectores de pantalla. */
        .st-key-cuenta button p { position: absolute; width: 1px; height: 1px;
                                  overflow: hidden; clip: rect(0 0 0 0); }
        </style>"""
    )
    # CSS de la fuente de datos en su propio bloque: el principal ya es muy grande y el navegador
    # descartaba todo el <style> al crecer más.
    st.html(
        """<style>
        /* Ícono de fuente de datos: discreto (gris, 16px) y con una burbuja que sale al pasar el cursor o
           enfocarlo con el teclado. En las tarjetas (resumen, detalle) va en la esquina superior derecha. */
        .fuente { position: relative; display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px;
            border-radius: 8px; color: var(--apagado); cursor: help; outline: none; transition: color 150ms ease, background-color 150ms ease; }
        /* El ícono es el glifo "database" de la fuente Material Symbols que ya carga Streamlit. */
        .fuente::before { content: "database"; font-family: "Material Symbols Rounded"; font-size: 18px; font-weight: 400;
            line-height: 1; letter-spacing: normal; font-feature-settings: "liga"; -webkit-font-smoothing: antialiased; }
        .fuente:hover, .fuente:focus-visible { color: var(--tinta); background: var(--fondo-2); }
        .fuente:focus-visible { outline: 2px solid var(--foco); outline-offset: 1px; }
        .fuente-tip { position: absolute; right: 0; top: calc(100% + 6px); z-index: 60; width: max-content; max-width: 300px;
            padding: .5rem .75rem; border-radius: 12px; background: var(--tinta); color: var(--superficie); font-size: .75rem;
            line-height: 1.45; font-weight: 400; text-align: left; box-shadow: var(--sombra-tarjeta); pointer-events: none;
            opacity: 0; visibility: hidden; transform: translateY(-2px);
            transition: opacity 120ms ease, transform 120ms ease, visibility 0s linear 120ms; }
        .fuente:hover .fuente-tip, .fuente:focus-visible .fuente-tip { opacity: 1; visibility: visible; transform: none; transition-delay: 0s; }
        @media (prefers-reduced-motion: reduce) { .fuente-tip { transition: none; } }
        .st-key-resumen, .st-key-detalle { position: relative; }
        /* Al llevar la pantalla al detalle, que no lo tape la barra superior. */
        .st-key-detalle { scroll-margin-top: 6rem; }
        [data-testid="stLayoutWrapper"]:has(> .st-key-fuente-resumen), [data-testid="stLayoutWrapper"]:has(> .st-key-fuente-detalle) {
            position: absolute; top: .6rem; right: .8rem; z-index: 5; width: max-content; }
        /* En la línea del resumen el ícono va a la derecha, centrado en vertical. */
        [data-testid="stLayoutWrapper"]:has(> .st-key-fuente-resumen) { top: 50%; right: 0; transform: translateY(-50%); }
        /* En las filas (bajo una tabla, junto a un título) el ícono se va al extremo derecho. */
        [data-testid="stLayoutWrapper"]:has(> .st-key-fuente-tabla), [data-testid="stLayoutWrapper"]:has(> .st-key-fuente-rutas) {
            margin-left: auto; flex: none; width: max-content; }

        </style>"""
    )
    # Fondo del panel de Inicio en su propio bloque, por la misma razón.
    st.html(
        """<style>
        /* Fondo de los paneles de título (Inicio y encabezado de cada vista): negro con la onda aurora y la rejilla de puntos (fondo_aurora()).
           Sin WebGL o mientras carga se queda el negro. El contenido va encima de los lienzos. */
        .st-key-hero { position: relative; overflow: hidden; background: #000 !important; }
        .st-key-hero > .aurora { position: absolute; inset: 0; z-index: 0; pointer-events: none; }
        .st-key-hero > .aurora canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
        .st-key-hero > :not(.aurora) { position: relative; z-index: 1; }
        /* Encabezados de las vistas de trabajo: franja baja (la tabla es lo importante); la aurora se ve en la franja,
           y el panel grande queda solo en Inicio. */
        .st-key-hero:not(:has(.st-key-centro)) { padding: 1rem var(--lado) 1.25rem !important; margin-bottom: 1rem !important; }
        .st-key-hero:not(:has(.st-key-centro)) h1 { font-size: 1.625rem !important; line-height: 1.2 !important; padding-bottom: 0 !important; }
        .st-key-hero [data-testid="stElementContainer"]:has(iframe) { display: none; }  /* script del fondo: sin hueco */
        </style>"""
    )
    if tema() == "dark":  # después del CSS base, para que sus valores ganen
        st.html(_CSS_OSCURO)


# Fondo animado del panel de Inicio (tomado de DISEÑOS UI/stitch-landing): onda tipo aurora en
# WebGL con los verdes azulados de DESEGO y una rejilla de puntos que reacciona al cursor.
# Corre en la página principal (no en el iframe de Streamlit) para seguir vivo entre vueltas;
# cada montaje se apaga solo cuando Streamlit quita el panel.
_AURORA_JS = r"""
window.__auroraVersion = 4;  // subir al cambiar este script: así se vuelve a cargar sin F5
window.__auroraMontar = function () {
  document.querySelectorAll('.st-key-hero').forEach(montar);
};
function montar(hero) {
  const d = document;
  if (hero.querySelector(':scope > .aurora')) return;
  const cont = d.createElement('div'); cont.className = 'aurora'; cont.setAttribute('aria-hidden', 'true');
  const glc = d.createElement('canvas'), dc = d.createElement('canvas');
  // Estilos clave en línea (además del CSS): sin ellos los lienzos entran al flujo y el panel
  // crece sin fin al medirse a sí mismo.
  Object.assign(hero.style, { position: 'relative', overflow: 'hidden', background: '#000' });
  for (const h of hero.children) Object.assign(h.style, { position: 'relative', zIndex: '1' });
  cont.style.cssText = 'position:absolute;inset:0;z-index:0;pointer-events:none';
  for (const c of [glc, dc]) c.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block';
  cont.append(glc, dc); hero.append(cont);  // al final: no estorba a los nodos de Streamlit
  const gl = glc.getContext('webgl'), dx = dc.getContext('2d');
  if (!gl) return;  // sin WebGL queda el fondo negro del CSS
  const FS = `precision highp float;uniform vec2 r,m;uniform float t,k,b,c;
  void main(){  /* b = altura base de la onda, c = curvatura hacia los lados (ver frame()) */
    vec2 uv=gl_FragCoord.xy/r;float a=r.x/r.y,x=uv.x-.5,dm=(uv.x-m.x)*a;
    float e=b+c*x*x+.025*sin(x*7.+t*.18)+.015*sin(x*13.-t*.28+1.7)+.02*sin(x*3.+t*.1)+k*.1*exp(-dm*dm/.2);
    e*=min(.64*a,1.);
    float d=e-uv.y,body=smoothstep(-.015,.05,d);
    vec3 v=vec3(0.,.573,.561),b=vec3(0.,.33,.38),c=vec3(.25,.88,.82);
    vec3 col=mix(v,b,.5+.5*sin(x*3.+t*.06+m.x*k*1.2+d*3.));
    col=mix(col,c,smoothstep(.15,.6,d)*(.5+.5*sin(t*.3-x*2.)));
    col+=vec3(.35,.8,.75)*exp(-abs(d)*28.)*.7;
    float dy=uv.y-m.y;
    col+=vec3(.3,.85,.8)*k*.5*exp(-(dm*dm+dy*dy)/.04)*step(-.1,d);
    float halo=exp(min(d,0.)*9.)*.28*(1.-body);
    gl_FragColor=vec4(col*body*(.6+.4*smoothstep(0.,.5,d))+(v*.8+.1)*halo,1.);
  }`;
  const sh = (tp, s) => { const o = gl.createShader(tp); gl.shaderSource(o, s); gl.compileShader(o); return o; };
  const pr = gl.createProgram();
  gl.attachShader(pr, sh(gl.VERTEX_SHADER, 'attribute vec2 a;void main(){gl_Position=vec4(a,0,1);}'));
  gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr); gl.useProgram(pr);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,3,-1,-1,3]), gl.STATIC_DRAW);
  const al = gl.getAttribLocation(pr, 'a'); gl.enableVertexAttribArray(al); gl.vertexAttribPointer(al, 2, gl.FLOAT, false, 0, 0);
  const U = n => gl.getUniformLocation(pr, n);

  let W, H, dpr, mx = .5, my = .3, dxp = .5, dyp = .3, tx = .5, ty = .3, k = 0, tk = 0, last = 0, vis = true;
  const size = () => {
    W = hero.clientWidth; H = hero.clientHeight; dpr = Math.min(devicePixelRatio || 1, 2);
    glc.width = W * .75; glc.height = H * .75; gl.viewport(0, 0, glc.width, glc.height);  // ponytail: 0.75 de resolución, el degradado suave lo oculta
    dc.width = W * dpr; dc.height = H * dpr; dx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  size();
  const ro = new ResizeObserver(size); ro.observe(hero);
  const io = new IntersectionObserver(([e]) => vis = e.isIntersecting); io.observe(hero);
  const mover = e => { const r = hero.getBoundingClientRect(); tx = (e.clientX - r.left) / r.width; ty = 1 - (e.clientY - r.top) / r.height; tk = 1; };
  const salir = () => tk = 0;
  addEventListener('pointermove', mover); d.documentElement.addEventListener('pointerleave', salir);
  const quieto = matchMedia('(prefers-reduced-motion: reduce)').matches;  // un solo cuadro, sin animar

  const g = 20;
  function frame(now) {
    if (!cont.isConnected) {  // Streamlit quitó el panel: se suelta todo
      ro.disconnect(); io.disconnect(); removeEventListener('pointermove', mover);
      d.documentElement.removeEventListener('pointerleave', salir); return;
    }
    if (!quieto) requestAnimationFrame(frame);
    if (!vis) return;
    const t = now / 1000, dt = Math.min(t - (last || t), .05); last = t;
    const lw = 1 - Math.exp(-dt * 6), ld = 1 - Math.exp(-dt * 14);  // la onda sigue al cursor ~170 ms; los puntos ~70 ms
    mx += (tx - mx) * lw; my += (ty - my) * lw; dxp += (tx - dxp) * ld; dyp += (ty - dyp) * ld; k += (tk - k) * (1 - Math.exp(-dt * 4));
    gl.uniform2f(U('r'), glc.width, glc.height); gl.uniform2f(U('m'), mx, my); gl.uniform1f(U('t'), t); gl.uniform1f(U('k'), k); // Inicio (alto): onda baja al centro y que sube a los lados, bajo el texto (la referencia usaba .34).
    // Encabezados (bajos): franja más alta y casi plana en la parte de abajo, sin llegar al texto.
    const bajo = H < 300; gl.uniform1f(U('b'), bajo ? .18 : .02); gl.uniform1f(U('c'), bajo ? .25 : 1.05);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    const px = dxp * W, py = (1 - dyp) * H;
    dx.clearRect(0, 0, W, H); dx.fillStyle = '#fff';
    for (let y = g / 2; y < H; y += g) for (let x = g / 2; x < W; x += g) {
      const ox = x - px, oy = y - py, d2 = ox * ox + oy * oy, f = k * Math.exp(-d2 / 30000), dd = Math.sqrt(d2) || 1, p = f * 4;
      dx.globalAlpha = .13 + .02 * Math.sin(t * .3 + x * .015 - y * .01) + f * .5;
      dx.beginPath(); dx.arc(x + ox / dd * p, y + oy / dd * p, 1 + f * 1.8, 0, 6.283); dx.fill();
    }
  }
  requestAnimationFrame(frame);
}
"""


def fondo_aurora() -> None:
    """Monta el fondo animado en el panel de título (va dentro de st.container(key="hero"))."""
    _script(
        f"""<script>
        const w = window.parent, d = w.document;
        if (w.__auroraVersion !== 4) {{
          const s = d.createElement('script');
          s.textContent = {json.dumps(_AURORA_JS)};
          d.head.appendChild(s);
        }}
        // El panel puede tardar un instante en aparecer: se intenta unas veces.
        let n = 0; (function intenta() {{ w.__auroraMontar();
          if (!d.querySelector('.st-key-hero > .aurora') && n++ < 20) setTimeout(intenta, 100); }})();
        </script>""")


_ESCAPES_MD = {ord(c): "\\" + c for c in "\\`*_{}[]()#+-.!|<>~$:"}


def sin_markdown(t) -> str:
    """Texto que viene de fuera (Notion, notas, cuenta) para meterlo en un texto con Markdown:
    sale tal cual, sin enlaces disfrazados, imágenes externas ni HTML."""
    return str(t).translate(_ESCAPES_MD)


# "Ayuda" aún no hace nada: se oculta hasta que tenga función (un botón muerto confunde).
MOSTRAR_AYUDA = False

_TITULO_JS = """
(function () {
  if (window.__hubTituloObs) return;
  // Streamlit vuelve a escribir el título genérico en cada vuelta: se vigila para dejar el de la vista.
  window.__hubTituloObs = new MutationObserver(function () {
    if (window.__hubTitulo && document.title !== window.__hubTitulo) document.title = window.__hubTitulo;
  });
  window.__hubTituloObs.observe(document.querySelector('title'), { childList: true, characterData: true, subtree: true });
})();
"""


def idioma_y_titulo(vista: str) -> None:
    """Idioma de la página (es) y título de la pestaña con el nombre de la vista (lectores de pantalla e historial)."""
    _script(
        f"""<script>
        const w = window.parent, d = w.document;
        d.documentElement.lang = 'es';
        w.__hubTitulo = {json.dumps(f"{vista} · HUB Jurídico DESEGO")};
        if (!w.__hubTituloObs) {{
          const s = d.createElement('script');
          s.textContent = {json.dumps(_TITULO_JS)};
          d.head.appendChild(s);
        }}
        d.title = w.__hubTitulo;
        </script>""")


def carga_semanal_activa() -> bool:
    """La vista «Carga semanal» solo sale en la computadora de quien hace la carga: con CARGA_SEMANAL = true
    o con NOTION_TOKEN_ESCRITURA. En el Cloud Run de las sucursales no se pone ninguno de los dos."""
    return _secreto("CARGA_SEMANAL").lower() in ("1", "true", "si", "sí") or bool(_secreto("NOTION_TOKEN_ESCRITURA"))


def barra_superior(titulo: str = "Consulta de clientes", vistas: list | None = None, actual=None) -> None:
    """Barra superior: logo, las vistas (si hay más de una), y a la derecha "Actualizar" (azul, recarga
    Notion) y el cambio de tema. No hay inicio de sesión, así que no lleva perfil."""
    idioma_y_titulo(titulo)
    with st.container(key="barra", horizontal=True, vertical_alignment="center", gap="medium"):
        st.image("assets/logo.png", width=113)  # 24px de alto
        if vistas and len(vistas) > 1:
            with st.container(key="nav", horizontal=True, width="content", vertical_alignment="center"):
                for i, v in enumerate(vistas):
                    activa = actual is not None and v.url_path == actual.url_path
                    with st.container(key=f"{'activa' if activa else 'vista'}-{i}", width="content"):
                        st.page_link(v, label=v.title, icon=v.icon)
        st.space("stretch")
        if st.button("Actualizar", icon=":material/refresh:", type="primary",
                     help="Volver a leer Notion"):
            st.session_state["forzar_recarga"] = True
            st.rerun()
        with st.container(key="cuenta", horizontal=True, width="content", gap="small"):
            oscuro = tema() == "dark"
            if st.button("Modo claro" if oscuro else "Modo oscuro", type="tertiary",
                         icon=":material/light_mode:" if oscuro else ":material/dark_mode:",
                         help="Cambiar a modo claro" if oscuro else "Cambiar a modo oscuro"):
                cambiar_tema()


def pie() -> None:
    """Pie de página: copyright a la izquierda, quién lo desarrolló al centro y versión del sistema a la derecha.

    app.py lo dibuja antes que la vista (si no, no saldría cuando una vista termina con
    st.stop()) y el CSS lo manda al final; si la vista es corta, queda al fondo de la ventana.
    """
    with st.container(key="pie", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption(version.copyright())
        st.caption("Desarrollado por Sistemas y Automatizaciones, Servicio Corporativo")
        st.caption(f"Versión {version.VERSION}")


_COOKIE_NOVEDADES = "hub_novedades"  # última versión de novedades que vio este navegador


def _novedades_vistas() -> None:
    st.session_state["novedades_vistas"] = True


_COLOR_SECCION = {"Novedades": "blue", "Mejorado": "green", "Corregido": "orange"}


@st.dialog("¿Qué cambió en el Hub?", on_dismiss=_novedades_vistas)  # la X y Esc también cuentan como vistas
def _ventana_novedades() -> None:
    st.caption(f"Versión {version.NOVEDADES_VERSION}")
    destacar = True  # la primera línea de la primera sección con cambios
    for seccion, puntos in version.NOVEDADES.items():
        if not puntos:
            continue
        st.badge(seccion, color=_COLOR_SECCION[seccion])
        if destacar:
            st.info(puntos[0], icon=":material/star:")
            puntos, destacar = puntos[1:], False
        if puntos:
            st.markdown("\n".join(f"- {p}" for p in puntos))
    if st.button("Entendido", type="primary", icon=":material/check:"):
        _novedades_vistas()
        st.rerun()
    # Se recuerda en cuanto se muestra: en la siguiente entrada ya no sale.
    _script(
        f"""<script>window.parent.document.cookie =
        "{_COOKIE_NOVEDADES}={version.NOVEDADES_VERSION}; max-age=31536000; path=/; SameSite=Lax";</script>""")


def novedades() -> None:
    """Ventana flotante con lo nuevo (version.NOVEDADES), una vez por navegador.

    Se llama en cada vuelta (app.py) hasta que se cierra: si solo se abriera en la primera, una
    segunda vuelta automática la quitaría. La cookie se lee al entrar (st.context.cookies).
    """
    vista = st.context.cookies.get(_COOKIE_NOVEDADES) == version.NOVEDADES_VERSION
    if not (vista or st.session_state.get("novedades_vistas")):
        _ventana_novedades()


def encabezado(titulo: str, descripcion: str, d: carga.Datos) -> None:
    """Título de la vista y, a la derecha, cuándo se leyó Notion, sobre el panel negro con la onda aurora
    (CSS .st-key-hero). El botón "Actualizar" vive en la barra superior."""
    with st.container(key="hero"):
        fondo_aurora()
        izq, der = st.columns([2.4, 1.6], vertical_alignment="bottom")
    with izq:
        st.title(titulo)
        st.caption(descripcion)
    with der.container(key="hero-der", horizontal=True, horizontal_alignment="right"):
        st.caption(f"Actualizado {d.actualizado:%d/%m %H:%M}")


# De dónde sale cada sección de datos (se muestra al pasar el cursor por el ícono de fuente).
_FUENTES = {
    "cobranza": "Notion · Estatus Clientes Cobranza (cobranza vigente) y Clientes Mayores > 6 Meses (cobranza jurídica)",
}


def fuente(clave: str, ubicacion: str) -> None:
    """Ícono discreto de base de datos; al pasar el cursor (o con el teclado) dice de dónde salen los datos.

    `clave`: qué base alimenta la sección (ver _FUENTES). `ubicacion`: nombre para el CSS
    (.st-key-fuente-<ubicacion>): "resumen" y "detalle" van en la esquina de su tarjeta.
    """
    d = datos()
    if d.origen == "demo":
        lineas = ["Datos de ejemplo: no hay conexión con Notion."]
    else:
        lineas = [_FUENTES[clave]]
        lineas.append(f"Leído de Notion: {d.actualizado:%d/%m %H:%M}")
    etiqueta = html.escape("Fuente de datos. " + ". ".join(lineas), quote=True)
    cuerpo = "<br>".join(["<strong>Fuente de datos</strong>"] + [html.escape(x) for x in lineas])
    with st.container(key=f"fuente-{ubicacion}"):
        st.html(
            f'<span class="fuente" tabindex="0" role="img" aria-label="{etiqueta}">'
            f'<span class="fuente-tip" role="tooltip">{cuerpo}</span></span>'
        )


def pista_y_fuente(pista: str | None, clave: str) -> None:
    """Línea bajo una tabla: la pista (p. ej. "Selecciona una fila…") a la izquierda y la fuente a la derecha."""
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption(pista or " ")
        fuente(clave, "tabla")


def kpis(valores: list[tuple[str, int | str]], fuente_de: str = "cobranza") -> None:
    """Fila de indicadores en una tarjeta blanca (los números con separador de miles)."""
    with st.container(key="resumen"):
        fuente(fuente_de, "resumen")
        for col, (nombre, valor) in zip(st.columns(len(valores)), valores):
            col.metric(nombre, valor if isinstance(valor, str) else f"{valor:,}")
