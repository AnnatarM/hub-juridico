"""Registro de las cargas semanales que sí se aplicaron.

Para que, si pasan varias semanas sin cargar, el pre-informe no presente como de una sola semana lo
que se juntó (Annatar, 23 dic 2026). Dos lugares posibles:
- Notion: base «Registro de cargas semanales» (data source en NOTION_REGISTRO_CARGAS). No depende de
  ninguna PC. Necesita que las dos integraciones (lectura y escritura) estén conectadas a esa base.
- Archivo: registro_cargas.json en la carpeta de la app (si no hay base en Notion). Solo vive en esa PC.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ARCHIVO = Path(__file__).resolve().parents[2] / "registro_cargas.json"
MX = ZoneInfo("America/Mexico_City")
DIAS_SEMANA_SALTADA = 10  # más de esto entre cargas: probablemente se saltó al menos una semana


@dataclass
class Carga:
    fecha_carga: str  # AAAA-MM-DD (la fecha con que se contaron los meses)
    semana: int | None  # número de semana del reporte (SEM 52), si viene en el nombre
    archivo: str
    aplicada: str  # fecha y hora en que se escribió en Notion (ISO)
    nuevos: int = 0
    monto_nuevos: float = 0.0
    liquidados: int = 0
    monto_liquidado: float = 0.0
    expiran: int = 0
    actualizados: int = 0
    eliminados: int = 0
    errores: int = 0
    completa: bool = True  # False mientras se aplica o si se interrumpió a la mitad

    @property
    def fecha(self) -> date:
        return date.fromisoformat(self.fecha_carga[:10])

    def nombre(self) -> str:
        return ((f"SEM {self.semana} · " if self.semana else "") + f"{self.fecha:%d/%m/%Y}"
                + ("" if self.completa else " (incompleta)"))


def semana_de(nombre_archivo: str) -> int | None:
    """'Reporte_AntigSaldos_CxC SEM 52-vencidos-limpio.xlsx' -> 52."""
    m = re.search(r"SEM[\s_-]*(\d{1,2})", nombre_archivo or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


def aviso(cargas: list[Carga], fecha: date, semana: int | None) -> tuple[str, str] | None:
    """(nivel, texto) para mostrar antes de aplicar; None si todo está en orden.

    nivel: "error" (esta semana ya se aplicó completa: pide confirmar), "warning" (se saltaron
    semanas, la semana del archivo no cuadra o una carga anterior quedó a medias) o "info" (primera carga).
    """
    avisos: list[tuple[str, str]] = []
    if semana:
        iso = fecha.isocalendar().week
        distancia = min(abs(iso - semana), 52 - abs(iso - semana))  # cuenta el cambio de año (52 -> 1)
        if distancia > 1:
            avisos.append(("warning", f"El archivo dice semana {semana}, pero la fecha de carga {fecha:%d/%m/%Y} "
                                      f"es de la semana {iso}. Revisa que sea el archivo y la fecha correctos."))
    if not cargas:
        avisos.append(("info", "No hay cargas registradas: esta será la primera. El monto de liquidados puede "
                               "incluir pagos de semanas anteriores, no solo de esta semana."))
        return _peor(avisos)
    misma = [c for c in cargas if semana and c.semana == semana and abs((c.fecha - fecha).days) < 60]
    if any(c.completa for c in misma):
        c = next(c for c in misma if c.completa)
        avisos.append(("error", f"La semana {semana} ya se aplicó el {_cuando(c)}. Si la vuelves a aplicar, "
                                "los montos del registro se duplicarían."))
    elif misma:
        avisos.append(("warning", f"La carga de la semana {semana} del {_cuando(misma[-1])} quedó a medias. "
                                  "Aplicarla otra vez termina lo que faltó: el registro sumará las dos partes sin "
                                  "contar dos veces lo que ya se hizo."))
    completas = [c for c in cargas if c.completa] or cargas
    ultima = max(completas, key=lambda c: (c.fecha_carga, c.aplicada))
    dias = (fecha - ultima.fecha).days
    if dias < 0 and not misma:
        avisos.append(("warning", f"Ya hay una carga con fecha posterior ({ultima.nombre()}). ¿Es un reporte viejo?"))
    elif dias > DIAS_SEMANA_SALTADA:
        semanas = round(dias / 7)
        avisos.append(("warning", f"La última carga aplicada fue {ultima.nombre()} (hace {dias} días, unas {semanas} "
                                  "semanas). Los montos de esta carga pueden juntar varias semanas: no los reportes "
                                  "como de una sola."))
    return _peor(avisos)


def _cuando(c: Carga) -> str:
    try:
        return f"{datetime.fromisoformat(c.aplicada):%d/%m/%Y %H:%M}"
    except ValueError:
        return f"{c.fecha:%d/%m/%Y}"


def _peor(avisos: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Junta los avisos en uno, con el nivel más alto."""
    if not avisos:
        return None
    orden = {"error": 0, "warning": 1, "info": 2}
    nivel = min((n for n, _ in avisos), key=orden.get)
    return nivel, " ".join(t for _, t in sorted(avisos, key=lambda a: orden[a[0]]))


# ---------------------------------------------------------------------------
# Archivo local
# ---------------------------------------------------------------------------


class RegistroArchivo:
    lugar = "archivo"

    def __init__(self, ruta: Path = ARCHIVO):
        self.ruta = ruta

    def leer(self) -> list[Carga]:
        if not self.ruta.exists():
            return []
        datos = json.loads(self.ruta.read_text(encoding="utf-8"))
        nombres = {f.name for f in fields(Carga)}
        return [Carga(**{k: v for k, v in d.items() if k in nombres}) for d in datos]

    def _guardar(self, cargas: list[Carga]) -> None:
        temporal = self.ruta.with_suffix(".tmp")
        temporal.write_text(json.dumps([asdict(c) for c in cargas], ensure_ascii=False, indent=2), encoding="utf-8")
        temporal.replace(self.ruta)

    def agregar(self, carga: Carga) -> int:
        cargas = self.leer() + [carga]
        self._guardar(cargas)
        return len(cargas) - 1

    def actualizar(self, llave: int, carga: Carga) -> None:
        cargas = self.leer()
        cargas[llave] = carga
        self._guardar(cargas)


# ---------------------------------------------------------------------------
# Notion
# ---------------------------------------------------------------------------

# Propiedad de Notion -> campo de Carga. «Carga» es el título (SEM 52 · 28/12/2026).
PROPIEDADES = {
    "Fecha de carga": "fecha_carga", "Semana": "semana", "Archivo": "archivo", "Aplicada": "aplicada",
    "Nuevos": "nuevos", "Monto nuevos": "monto_nuevos", "Liquidados": "liquidados",
    "Monto liquidado": "monto_liquidado", "Pasan a Expirados": "expiran", "Actualizados": "actualizados",
    "Eliminados": "eliminados", "Errores": "errores",
}


class RegistroNotion:
    lugar = "notion"

    def __init__(self, cliente, data_source_id: str, escritor=None):
        self.cliente, self.ds, self.escritor = cliente, data_source_id, escritor

    def leer(self) -> list[Carga]:
        from .notion import propiedades

        cargas = []
        for pg in self.cliente.consultar(self.ds):
            p = propiedades(pg)
            if not p.get("Fecha de carga"):
                continue
            valores = {campo: p.get(nombre) for nombre, campo in PROPIEDADES.items()}
            valores["semana"] = int(valores["semana"]) if valores["semana"] is not None else None
            valores["aplicada"] = valores["aplicada"] or valores["fecha_carga"]
            for campo in ("nuevos", "liquidados", "expiran", "actualizados", "eliminados", "errores"):
                valores[campo] = int(valores[campo] or 0)
            for campo in ("monto_nuevos", "monto_liquidado"):
                valores[campo] = float(valores[campo] or 0)
            valores["archivo"] = valores["archivo"] or ""
            valores["completa"] = "incompleta" not in (p.get("Carga") or "").lower()
            cargas.append(Carga(**valores))
        return cargas

    @staticmethod
    def _valores(carga: Carga) -> dict:
        return {"Carga": carga.nombre(), **{nombre: getattr(carga, campo) for nombre, campo in PROPIEDADES.items()}}

    def agregar(self, carga: Carga) -> str | None:
        """Necesita un escritor (notion_escritura.EscritorNotion) apuntando a la base del registro."""
        return (self.escritor.crear(self._valores(carga)) or {}).get("id")

    def actualizar(self, llave: str, carga: Carga) -> None:
        self.escritor.actualizar(llave, self._valores(carga))


# ---------------------------------------------------------------------------
# Armar y abrir
# ---------------------------------------------------------------------------


def carga_de(detalle, fecha: date, archivo: str, aplicada: datetime | None = None, completa: bool = True) -> Carga:
    """Carga con lo que SÍ se escribió (detalle de semanal.aplicar: [(Cambio, error|None)]).

    Los montos son sobre el Saldo; un cambio con error no se cuenta.
    """
    aplicada = aplicada or datetime.now(MX)
    if aplicada.tzinfo is None:  # hora local de la PC de cobranza
        aplicada = aplicada.replace(tzinfo=MX)
    hechos = [c for c, e in detalle if not e]
    del_caso = lambda *casos: [c for c in hechos if c.caso in casos]  # noqa: E731
    return Carga(
        fecha_carga=fecha.isoformat(), semana=semana_de(archivo), archivo=archivo,
        aplicada=aplicada.isoformat(timespec="minutes"),
        nuevos=len(del_caso("nuevo")), monto_nuevos=round(sum(c.saldo for c in del_caso("nuevo")), 2),
        liquidados=len(del_caso("liquida")), monto_liquidado=round(sum(c.saldo for c in del_caso("liquida")), 2),
        expiran=len(del_caso("expira", "expira_sin_reporte")), actualizados=len(del_caso("actualiza", "volvio")),
        eliminados=len(del_caso("vacia")), errores=sum(1 for _, e in detalle if e), completa=completa,
    )


class Anotador:
    """Va anotando una carga en el registro mientras se aplica, para que una interrupción no la pierda.

    empezar() crea la fila «(incompleta)» antes de escribir nada; avance() la actualiza con lo hecho
    hasta ahí; terminar() deja los números finales y la marca completa. Si el registro falla, la
    carga sigue (los cambios en Notion importan más) y `error` dice qué pasó.
    """

    def __init__(self, reg, fecha: date, archivo: str, aplicada: datetime | None = None):
        self.reg, self.fecha, self.archivo = reg, fecha, archivo
        self.aplicada = aplicada or datetime.now(MX)
        self.llave = None
        self.error: str | None = None
        self.carga: Carga | None = None

    def _anotar(self, detalle, completa: bool) -> None:
        if self.error:
            return
        self.carga = carga_de(detalle, self.fecha, self.archivo, self.aplicada, completa)
        try:
            if self.llave is None:
                self.llave = self.reg.agregar(self.carga)
                if self.llave is None:
                    raise RuntimeError("el registro no regresó el id de la fila")
            else:
                self.reg.actualizar(self.llave, self.carga)
        except Exception as e:  # noqa: BLE001
            from .notion import explicar_error

            self.error = explicar_error(e)

    def empezar(self) -> None:
        self._anotar([], completa=False)

    def avance(self, detalle) -> None:
        self._anotar(detalle, completa=False)

    def terminar(self, detalle) -> None:
        """Completa solo si todo salió bien; con errores queda «(incompleta)» y se puede reaplicar."""
        self._anotar(detalle, completa=bool(detalle) and not any(e for _, e in detalle))
        if self.carga and not self.error:
            self.reg.cargas.append(self.carga)


def abrir(cliente, data_source_id: str | None):
    """(registro, problema). Lee el registro de Notion; si no se puede, usa el archivo local y dice por qué."""
    if data_source_id:
        reg = RegistroNotion(cliente, data_source_id)
        try:
            reg.cargas = reg.leer()
            return reg, None
        except Exception as e:  # noqa: BLE001
            from .notion import explicar_error

            problema = (f"No se pudo leer la base «Registro de cargas semanales» en Notion ({explicar_error(e)}) "
                        "Revisa que las dos integraciones estén conectadas a esa base. Mientras, se usa el "
                        "registro guardado en esta computadora.")
    else:
        problema = None
    reg = RegistroArchivo()
    reg.cargas = reg.leer()
    return reg, problema
