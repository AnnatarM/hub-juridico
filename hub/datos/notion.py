"""Lectura de la API de Notion y conversión de páginas a valores simples.

- El token vive solo en el servidor (variable de entorno o secrets de Streamlit).
- Notion permite ~3 solicitudes por segundo: se espera entre páginas y se
  reintenta si responde 429.
- Solo lectura: el HUB Jurídico no escribe nada en Notion.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Iterator

import requests

log = logging.getLogger("hub.notion")

API = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"  # versión con data sources (collection://...)

# Data sources del espacio "CONTROL CORP" (RAR Jurídico y Gestor de Cartera Vencida).
# Por ahora solo hay producción; si se crean copias de pruebas, se agregan aquí.
ENTORNOS = {
    "produccion": {
        "vigente": "3e29ebab-ae70-808f-9751-000bc17ddb03",  # Estatus Clientes Cobranza
        "juridico": "3099ebab-ae70-809f-849a-000b9e1f4f49",  # Clientes Mayores > 6 Meses
    },
}
FUENTES = ENTORNOS["produccion"]
# Base «Registro de cargas semanales» (la usa solo la carga semanal, no el buscador).
REGISTRO_CARGAS = "43f9ebab-ae70-810a-8613-000b58593045"


def fuentes(entorno: str) -> dict[str, str]:
    if entorno not in ENTORNOS:
        raise ValueError(f"Entorno desconocido: {entorno!r}. Usa 'produccion'.")
    return ENTORNOS[entorno]


def claves_token(entorno: str) -> list[str]:
    """Dónde buscar el token, en orden: el del entorno (NOTION_TOKEN_PRODUCCION) y, si no está,
    el genérico NOTION_TOKEN (el que usa Cloud Run)."""
    return [f"NOTION_TOKEN_{entorno.strip().upper()}", "NOTION_TOKEN"]


class ClienteNotion:
    def __init__(self, token: str, pausa: float = 0.35, timeout: float = 30):
        self._s = requests.Session()
        self._s.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Notion-Version": NOTION_VERSION,
                "Content-Type": "application/json",
            }
        )
        self._pausa = pausa
        self._timeout = timeout

    def _peticion(self, metodo: str, ruta: str, seguro_repetir: bool = True, **kwargs) -> dict:
        """Petición a Notion con reintentos.

        429 (límite de peticiones) siempre se reintenta: Notion no hizo nada. Errores 5xx y fallas de
        red solo si `seguro_repetir`: al crear una página no, porque Notion pudo haberla creado aunque
        la respuesta no llegara (se duplicaría el cliente).
        """
        for intento in range(5):
            try:
                r = self._s.request(metodo, f"{API}{ruta}", timeout=self._timeout, **kwargs)
            except (requests.ConnectionError, requests.Timeout):
                if not seguro_repetir or intento == 4:
                    raise
                time.sleep(1 + intento)
                continue
            if r.status_code == 429 or (r.status_code >= 500 and seguro_repetir):
                espera = float(r.headers.get("Retry-After", 1 + intento))
                time.sleep(espera)
                continue
            r.raise_for_status()
            time.sleep(self._pausa)
            return r.json()
        r.raise_for_status()
        return {}

    def consultar(self, data_source_id: str) -> Iterator[dict]:
        """Todas las páginas de un data source (paginado de 100 en 100)."""
        cursor = None
        while True:
            cuerpo: dict[str, Any] = {"page_size": 100}
            if cursor:
                cuerpo["start_cursor"] = cursor
            datos = self._peticion("POST", f"/data_sources/{data_source_id}/query", json=cuerpo)
            yield from datos.get("results", [])
            if not datos.get("has_more"):
                break
            cursor = datos.get("next_cursor")

    def tiene_contenido(self, page_id: str) -> bool:
        """True si la página tiene algo escrito en su cuerpo (al menos un bloque)."""
        return bool(self._peticion("GET", f"/blocks/{page_id}/children", params={"page_size": 1}).get("results"))

    def data_source(self, data_source_id: str) -> dict:
        """Esquema de una base: título y propiedades."""
        return self._peticion("GET", f"/data_sources/{data_source_id}")


def explicar_error(error: Exception, detalle_tecnico: bool = False) -> str:
    """Mensaje claro en español para los errores más comunes de Notion.

    El error completo siempre va al log (consola / logs de Cloud Run). En pantalla, un
    error inesperado solo dice que algo falló, sin el texto técnico, salvo que se pida
    `detalle_tecnico` (scripts de diagnóstico).
    """
    log.error("Error con Notion: %r", error, exc_info=error)
    if isinstance(error, requests.HTTPError) and error.response is not None:
        codigo = error.response.status_code
        try:
            detalle = error.response.json().get("message", "")
        except ValueError:
            detalle = ""
        if codigo == 401:
            return "El token no es válido (401). Revisa que lo hayas copiado completo."
        if codigo == 403:
            return "La integración no tiene permiso de lectura (403). Activa 'Read content'."
        if codigo == 404:
            return (
                "Notion no encuentra la base (404). Casi siempre significa que la base "
                "no está compartida con la integración (••• → Conexiones)."
            )
        if codigo == 400:
            return f"Solicitud rechazada por Notion (400): {detalle}"
        return f"Error de Notion ({codigo}): {detalle}"
    if isinstance(error, requests.ConnectionError):
        return "No hay conexión con api.notion.com. Revisa internet o el proxy de la red."
    if isinstance(error, requests.Timeout):
        return "Notion tardó demasiado en responder. Intenta de nuevo en un momento."
    if detalle_tecnico:
        return f"Error inesperado: {error!r}"
    return "Ocurrió un error inesperado. Intenta de nuevo; si sigue pasando, avisa a Sistemas y Automatizaciones."


# ---------------------------------------------------------------------------
# Conversión de propiedades
# ---------------------------------------------------------------------------


def _texto(partes: list[dict] | None) -> str:
    return "".join(p.get("plain_text", "") for p in partes or []).strip()


def valor(prop: dict | None) -> Any:
    """Valor Python simple de una propiedad de Notion, según su tipo."""
    if not prop:
        return None
    tipo = prop.get("type")
    v = prop.get(tipo)
    if tipo in ("title", "rich_text"):
        return _texto(v)
    if tipo in ("number", "checkbox", "url", "email", "phone_number"):
        return v
    if tipo in ("select", "status"):
        return v.get("name") if v else None
    if tipo == "multi_select":
        return [o["name"] for o in v or []]
    if tipo == "date":
        return v.get("start") if v else None
    if tipo == "relation":
        return [r["id"] for r in v or []]
    if tipo == "people":
        return [p.get("name") or p.get("id") for p in v or []]
    if tipo == "files":
        archivos = []
        for f in v or []:
            interno = f.get(f.get("type"), {}) or {}
            archivos.append({"nombre": f.get("name"), "url": interno.get("url")})
        return archivos
    if tipo == "formula":
        return v.get(v.get("type")) if v else None
    if tipo == "rollup":
        return v.get(v.get("type")) if v else None
    if tipo in ("created_time", "last_edited_time"):
        return v
    return v


def propiedades(pagina: dict) -> dict[str, Any]:
    """Propiedades de una página con los nombres ya recortados (trim).

    En Notion hay nombres como ' Estado', 'Confirmación Fecha ',
    '\\n  Nombre del Cte\\n  ' o '  Folio  ODS'; aquí todos quedan sin
    espacios extra.
    """
    return {limpiar_nombre(nombre): valor(p) for nombre, p in pagina.get("properties", {}).items()}


def limpiar_nombre(nombre: str) -> str:
    """'  Folio  ODS' -> 'Folio ODS': sin espacios al inicio/fin ni repetidos."""
    return " ".join(nombre.split())
