"""Escritura en Notion, SOLO para la carga semanal (`scripts/carga_semanal.py --aplicar`).

La app del HUB no importa este módulo: sigue siendo de solo lectura. La carga usa su propio token
(NOTION_TOKEN_ESCRITURA) de una integración con permiso de insertar y actualizar contenido.
"""

from __future__ import annotations

from .notion import ClienteNotion


def a_notion(tipo: str, v) -> dict:
    """Valor Python simple -> formato de propiedad de la API de Notion, según el tipo del esquema."""
    if tipo == "title":
        return {"title": [{"text": {"content": str(v or "")}}]}
    if tipo == "rich_text":
        return {"rich_text": [{"text": {"content": str(v)}}] if v else []}
    if tipo == "number":
        return {"number": v}
    if tipo == "select":
        return {"select": {"name": v} if v else None}
    if tipo == "status":
        return {"status": {"name": v} if v else None}
    if tipo == "date":
        return {"date": {"start": v} if v else None}
    raise ValueError(f"Tipo de propiedad no soportado en la carga: {tipo}")


class EscritorNotion(ClienteNotion):
    def __init__(self, token: str, data_source_id: str, **kw):
        super().__init__(token, **kw)
        self.ds = data_source_id
        esquema = self.data_source(data_source_id).get("properties", {})
        # nombre recortado -> (nombre real con espacios, tipo)
        self.esquema = {" ".join(n.split()): (n, p["type"]) for n, p in esquema.items()}

    def tiene(self, propiedad: str) -> bool:
        return propiedad in self.esquema

    def _props(self, valores: dict) -> dict:
        salida = {}
        for nombre, v in valores.items():
            if nombre not in self.esquema:
                raise KeyError(f"La propiedad «{nombre}» no existe en la base.")
            real, tipo = self.esquema[nombre]
            salida[real] = a_notion(tipo, v)
        return salida

    def crear(self, valores: dict) -> dict:
        cuerpo = {"parent": {"type": "data_source_id", "data_source_id": self.ds}, "properties": self._props(valores)}
        return self._peticion("POST", "/pages", seguro_repetir=False, json=cuerpo)

    def actualizar(self, page_id: str, valores: dict) -> dict:
        return self._peticion("PATCH", f"/pages/{page_id}", json={"properties": self._props(valores)})

    def eliminar(self, page_id: str) -> dict:
        """Manda la página a la papelera de Notion (se puede restaurar unos 30 días)."""
        return self._peticion("PATCH", f"/pages/{page_id}", json={"in_trash": True})
