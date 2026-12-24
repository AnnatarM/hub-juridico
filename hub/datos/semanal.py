"""Carga semanal de «Estatus Clientes Cobranza» a partir del reporte de antigüedad de saldos.

Solo calcula QUÉ cambiaría (un plan); no escribe nada. La escritura la hace
`scripts/carga_semanal.py --aplicar` con `notion_escritura.py`.

Reglas (reunión con Luis, 15 dic 2026):
1. Cliente nuevo (su clave no está en Notion): se agrega con Estado «Cliente» (gris, sin estatus),
   Prioridad Baja, Mes de Origen = mes de la carga, y número, nombre y deuda.
2. Cliente que ya existe: solo se actualizan saldo, interés, saldo total, documentos y vencimiento.
   El Estado lo mueve Cobranza a mano y no se toca.
3. Estado «Pagado/Resuelto» y ya no viene en el reporte: Estatus morosidad «liquidado»; se conserva todo
   lo demás, sobre todo el saldo (reunión antes de Navidad, 23 dic; antes se eliminaba). Un liquidado
   no se vuelve a contar en las cargas siguientes, y si vuelve a salir en el reporte regresa a Vigente.
   Si ya no viene y NO está pagado, se queda sin modificar (Luis, 17 dic), salvo que cumpla 6 meses.
   Las páginas sin clave y vacías (sin datos ni contenido) se mandan a la papelera (23 dic).
4. Prioridad por mes desde el Mes de Origen de Mora (mes 1 = mes en que el saldo entró a la base):
   meses 1-2 Baja, 3-4 Media, 5-6 Alta.
5. Pasado el mes 6: Estatus morosidad «Expirados» (después pasará a cartera jurídica; esa base
   todavía no se toca).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .notion import propiedades

# ---------------------------------------------------------------------------
# Reglas (cambiarlas solo aquí)
# ---------------------------------------------------------------------------

# "origen": meses desde el Mes de Origen de Mora (reunión 15 dic).
# "vencimiento": días de mora desde la fecha de vencimiento (descripción de la propiedad en Notion).
BASE_PRIORIDAD = "origen"
MESES_PRIORIDAD = [(2, "Baja"), (4, "Media"), (6, "Alta")]  # hasta el mes N -> prioridad
DIAS_PRIORIDAD = [(60, "Baja"), (120, "Media")]  # más de 120 días -> Alta
MESES_VIGENCIA = 6  # del mes 7 en adelante: Expirados

PAGADO = "Pagado/Resuelto"
ESTADO_NUEVO = "Cliente"
VIGENTE, EXPIRADO, LIQUIDADO = "Vigente", "Expirados", "liquidado"

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre"]

# Propiedades de Notion (nombres ya recortados, como los deja notion.propiedades).
P = {
    "clave": "Título", "cliente": "Cliente", "documentos": "Documentos", "vencimiento": "Vencimiento",
    "saldo": "Saldo", "interes": "Interés", "saldo_total": "Saldo Total", "estado": "Estado",
    "prioridad": "Prioridad", "morosidad": "Estatus morosidad", "fecha_morosidad": "Fecha de estatus morosidad",
    "origen": "Mes de Origen de Mora", "sucursal": "Sucursal",
}

# Columnas del reporte (hoja «Vencidos») -> campo interno.
COLUMNAS_REPORTE = {
    "clave": "clave", "cliente": "cliente", "documentos": "documentos", "f ven": "vencimiento",
    "saldo": "saldo", "interes": "interes", "saldo total": "saldo_total", "sucursal": "sucursal",
}


# ---------------------------------------------------------------------------
# Meses y prioridad
# ---------------------------------------------------------------------------


def nombre_mes(d: date) -> str:
    """date(2026, 12, 3) -> 'Diciembre 2026' (formato de «Mes de Origen de Mora»)."""
    return f"{MESES[d.month - 1]} {d.year}"


def leer_mes(texto: str | None) -> tuple[int, int] | None:
    """'Diciembre 2026' -> (2026, 12); None si no se entiende."""
    if not texto:
        return None
    partes = _sin_acentos(texto).lower().split()
    if len(partes) != 2 or not partes[1].isdigit():
        return None
    nombres = [_sin_acentos(m).lower() for m in MESES]
    if partes[0] not in nombres:
        return None
    return int(partes[1]), nombres.index(partes[0]) + 1


def numero_mes(origen: tuple[int, int], hoy: date) -> int:
    """Mes 1 = el mismo mes de origen; mes 2 = el siguiente, etc."""
    return (hoy.year * 12 + hoy.month) - (origen[0] * 12 + origen[1]) + 1


def prioridad(mes: int, vencimiento: date | None = None, hoy: date | None = None) -> str:
    if BASE_PRIORIDAD == "vencimiento" and vencimiento and hoy:
        dias = (hoy - vencimiento).days
        return next((p for tope, p in DIAS_PRIORIDAD if dias <= tope), "Alta")
    return next((p for tope, p in MESES_PRIORIDAD if mes <= tope), "Alta")


def morosidad(mes: int) -> str:
    return VIGENTE if mes <= MESES_VIGENCIA else EXPIRADO


# ---------------------------------------------------------------------------
# Reporte de Excel
# ---------------------------------------------------------------------------


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def _columna(nombre) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _sin_acentos(str(nombre)).lower()).split())


def normalizar_clave(valor) -> str:
    """251 / '251' / 251.0 -> '00251' (así está el Título en Notion)."""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return ""
    texto = str(valor).strip()
    if re.fullmatch(r"\d+\.0+", texto):
        texto = texto.split(".")[0]
    return texto.zfill(5) if texto.isdigit() else texto


@dataclass
class FilaReporte:
    clave: str
    cliente: str
    documentos: int
    vencimiento: date | None
    saldo: float
    interes: float
    saldo_total: float
    sucursal: str = ""


def _fecha(v) -> date | None:
    """Fecha del Excel: celda de fecha, número de serie de Excel, '24/11/2026' o '2026-11-24'."""
    if v is None or (not isinstance(v, (date, datetime)) and pd.isna(v)):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):  # número de serie de Excel (días desde 1899-12-30)
        return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))).date() if 20000 < v < 80000 else None
    texto = str(v).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}([ T].*)?", texto):  # ISO: año primero (dayfirst lo leería al revés)
        try:
            return date.fromisoformat(texto[:10])
        except ValueError:
            return None
    t = pd.to_datetime(texto, errors="coerce", dayfirst=True)
    return None if pd.isna(t) else t.date()


def _texto(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def _numero(v) -> float:
    """Número del Excel; acepta texto como '$1,234.50' o '(1,234.50)' (negativo)."""
    if isinstance(v, str):
        texto = v.strip().replace("$", "").replace(",", "").replace(" ", "")
        negativo = texto.startswith("(") and texto.endswith(")")
        v = ("-" + texto.strip("()")) if negativo else texto
    n = pd.to_numeric(v, errors="coerce")
    return 0.0 if pd.isna(n) else round(float(n), 2)


def _es_numero(v) -> bool:
    if v is None or (isinstance(v, float) and pd.isna(v)) or (isinstance(v, str) and not v.strip()):
        return False
    return not pd.isna(pd.to_numeric(str(v).strip().replace("$", "").replace(",", "").strip("()"), errors="coerce"))


def leer_reporte(ruta: str | Path, hoja: str | None = None) -> list[FilaReporte]:
    """Lee el reporte de vencidos (ver leer_reporte_con_avisos). Solo las filas."""
    return leer_reporte_con_avisos(ruta, hoja)[0]


def leer_reporte_con_avisos(ruta: str | Path, hoja: str | None = None) -> tuple[list[FilaReporte], list[str]]:
    """Lee el reporte de vencidos. Busca la hoja «Vencidos» (o la primera) y la fila con «Clave».

    Si una clave sale en varias filas, se juntan: se suman saldos y documentos y queda el
    vencimiento más antiguo. Las filas con una «clave» que no es número (totales, notas) se
    saltan. Devuelve (filas, avisos) para que quien carga revise lo que no cuadra.
    """
    avisos: list[str] = []
    libro = pd.read_excel(ruta, sheet_name=None, header=None, dtype=object)
    if hoja is None:
        hoja = next((h for h in libro if _columna(h) == "vencidos"), None)
        if hoja is None:
            hoja = next(iter(libro))
            avisos.append(f"El archivo no tiene hoja «Vencidos»: se usó «{hoja}». Revisa que sea el reporte correcto.")
    elif hoja not in libro:
        raise ValueError(f"El archivo no tiene la hoja «{hoja}».")
    crudo = libro[hoja]
    encabezado = next((i for i, fila in crudo.iterrows()
                       if "clave" in {_columna(v) for v in fila if v is not None and not pd.isna(v)}), None)
    if encabezado is None:
        raise ValueError(f"La hoja «{hoja}» no tiene una columna «Clave». ¿Es el reporte de antigüedad de saldos?")
    df = crudo.iloc[encabezado + 1:].copy()
    df.columns = [_columna(c) if c is not None and not pd.isna(c) else "" for c in crudo.iloc[encabezado]]
    faltan = [c for c in ("clave", "cliente", "saldo") if c not in df.columns]
    if faltan:
        raise ValueError(f"Faltan columnas en el reporte: {', '.join(faltan)}.")
    opcionales = [n for c, n in (("f ven", "F. Ven"), ("interes", "Interes"), ("saldo total", "Saldo Total"),
                                 ("documentos", "Documentos")) if c not in df.columns]
    if opcionales:
        avisos.append(f"Faltan columnas: {', '.join(opcionales)}. Esos datos se cargarían vacíos o en cero.")

    juntas: dict[str, FilaReporte] = {}
    saltadas, sin_saldo, sin_fecha, repetidas = [], [], [], set()
    for _, f in df.iterrows():
        crudo_clave = f.get("clave")
        if crudo_clave is None or (isinstance(crudo_clave, float) and pd.isna(crudo_clave)) or not str(crudo_clave).strip():
            continue
        clave = normalizar_clave(crudo_clave)
        if not clave.isdigit():
            saltadas.append(str(crudo_clave).strip())
            continue
        if not _es_numero(f.get("saldo")):
            sin_saldo.append(clave)
        fila = FilaReporte(
            clave=clave,
            cliente=_texto(f.get("cliente")),
            documentos=int(_numero(f.get("documentos")) or 1),
            vencimiento=_fecha(f.get("f ven")),
            saldo=_numero(f.get("saldo")),
            interes=_numero(f.get("interes")),
            saldo_total=_numero(f.get("saldo total")) or round(_numero(f.get("saldo")) + _numero(f.get("interes")), 2),
            sucursal=_texto(f.get("sucursal")),
        )
        if fila.vencimiento is None and "f ven" in df.columns:
            sin_fecha.append(clave)
        if clave in juntas:
            repetidas.add(clave)
            a = juntas[clave]
            a.documentos += fila.documentos
            a.saldo = round(a.saldo + fila.saldo, 2)
            a.interes = round(a.interes + fila.interes, 2)
            a.saldo_total = round(a.saldo_total + fila.saldo_total, 2)
            fechas = [d for d in (a.vencimiento, fila.vencimiento) if d]
            a.vencimiento = min(fechas) if fechas else None
        else:
            juntas[clave] = fila

    def _lista(xs):
        return ", ".join(xs[:8]) + (f" y {len(xs) - 8} más" if len(xs) > 8 else "")

    if saltadas:
        avisos.append(f"Se saltaron {len(saltadas)} filas cuya clave no es un número (totales o notas): {_lista(saltadas)}.")
    if sin_saldo:
        avisos.append(f"{len(sin_saldo)} claves sin saldo numérico (se cargarían con $0.00): {_lista(sin_saldo)}.")
    if sin_fecha:
        avisos.append(f"{len(sin_fecha)} claves sin fecha de vencimiento válida: {_lista(sin_fecha)}.")
    if repetidas:
        avisos.append(f"{len(repetidas)} claves vienen en varias filas y se juntaron (se suman saldos): "
                      f"{_lista(sorted(repetidas))}.")
    return list(juntas.values()), avisos


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


@dataclass
class Cambio:
    accion: str  # "alta", "actualizar", "eliminar", "revisar"
    clave: str
    cliente: str
    valores: dict = field(default_factory=dict)  # propiedad de Notion -> valor nuevo (Python simple)
    antes: dict = field(default_factory=dict)  # propiedad -> valor actual (solo las que cambian)
    page_id: str | None = None
    url: str | None = None
    nota: str = ""
    # Caso de la regla, para el desglose: nuevo, actualiza, volvio, expira, expira_sin_reporte,
    # eliminar, sin_clave, repetida.
    caso: str = ""
    saldo: float = 0.0  # para el pre-informe: saldo de los nuevos y de los que se liquidan


@dataclass
class Plan:
    fecha: date
    altas: list[Cambio] = field(default_factory=list)
    actualizaciones: list[Cambio] = field(default_factory=list)
    eliminaciones: list[Cambio] = field(default_factory=list)
    revisar: list[Cambio] = field(default_factory=list)  # problemas de datos (sin clave, repetidas): no se tocan
    sin_cambio: int = 0
    avisos: list[tuple[str, str]] = field(default_factory=list)  # (nivel, texto): "error" pide confirmar

    def todos(self) -> list[Cambio]:
        return self.altas + self.actualizaciones + self.eliminaciones + self.revisar


def _iguales(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a or 0) - float(b or 0)) < 0.005
        except (TypeError, ValueError):
            return False
    return (a or None) == (b or None)


def _deuda(f: FilaReporte, con_sucursal: bool) -> dict:
    v = {
        P["documentos"]: f.documentos,
        P["vencimiento"]: f.vencimiento.isoformat() if f.vencimiento else None,
        P["saldo"]: f.saldo,
        P["interes"]: f.interes,
        P["saldo_total"]: f.saldo_total,
    }
    if con_sucursal and f.sucursal:
        v[P["sucursal"]] = f.sucursal
    return v


def deuda_nueva(f: FilaReporte, p: dict) -> tuple[bool, str]:
    """¿Un Pagado/Resuelto o liquidado que vuelve a salir trae deuda nueva? (Luis, 24 dic 2026).

    Si es deuda nueva, el Mes de Origen empieza de nuevo; si es la misma (p. ej. pago parcial), se
    conserva. El reporte no trae el folio del documento, así que se usa el vencimiento: el del reporte
    es el más antiguo de sus documentos; si aun ese es posterior al que estaba en Notion, todos los
    documentos son nuevos. Si es igual o anterior, sigue al menos un documento de antes.
    Devuelve (es_nueva, por qué) para el desglose.
    """
    try:  # Notion da AAAA-MM-DD (no usar _fecha: lee día primero)
        antes = date.fromisoformat(str(p.get(P["vencimiento"]))[:10]) if p.get(P["vencimiento"]) else None
    except ValueError:
        antes = None
    if not f.vencimiento or not antes:
        falta = "el reporte" if not f.vencimiento else "Notion"
        return False, f"Sin vencimiento en {falta}: no se puede saber si es deuda nueva; se conserva el Mes de Origen"
    if f.vencimiento > antes:
        return True, (f"Deuda nueva: vence el {f.vencimiento:%d/%m/%Y}, después del vencimiento anterior "
                      f"({antes:%d/%m/%Y}); el Mes de Origen empieza de nuevo")
    return False, (f"Misma deuda: el documento más antiguo vence el {f.vencimiento:%d/%m/%Y} "
                   f"(antes {antes:%d/%m/%Y}); se conserva el Mes de Origen")


def _origen(p: dict, pagina: dict) -> tuple[tuple[int, int] | None, bool]:
    """(año, mes) de origen y si hay que escribirlo (faltaba y se tomó de la fecha de creación)."""
    origen = leer_mes(p.get(P["origen"]))
    if origen:
        return origen, False
    creado = pd.to_datetime(pagina.get("created_time"), errors="coerce", utc=True)
    if pd.isna(creado):
        return None, False
    creado = creado.tz_convert("America/Mexico_City")
    return (creado.year, creado.month), True


# Propiedades que cuentan como «datos» de una página (los select/status no: Notion les pone valor por omisión).
_TIPOS_CON_DATO = {"title", "rich_text", "number", "date", "relation", "files", "people", "url", "email",
                   "phone_number", "checkbox"}


def sin_datos(pagina: dict) -> bool:
    """True si la página no tiene clave ni ningún dato capturado en sus propiedades (no revisa el cuerpo)."""
    for prop in pagina.get("properties", {}).values():
        tipo = prop.get("type")
        if tipo not in _TIPOS_CON_DATO:
            continue
        v = prop.get(tipo)
        if tipo in ("title", "rich_text") and "".join(t.get("plain_text", "") for t in v or []).strip():
            return False
        if tipo == "checkbox" and v:
            return False
        if tipo not in ("title", "rich_text", "checkbox") and v not in (None, [], {}, ""):
            return False
    return True


def candidatas_vacias(paginas: list[dict]) -> list[str]:
    """Ids de las páginas sin clave ni datos: hay que revisar su cuerpo antes de darlas por vacías."""
    return [pg["id"] for pg in paginas if not normalizar_clave(propiedades(pg).get(P["clave"])) and sin_datos(pg)]


def planear(paginas: list[dict], reporte: list[FilaReporte], hoy: date, con_sucursal: bool = False,
            con_cuerpo: set[str] | None = None) -> Plan:
    """Compara Notion contra el reporte y arma la lista de cambios. No escribe nada.

    `con_cuerpo`: ids (de candidatas_vacias) que sí tienen contenido en el cuerpo. Si es None no se
    revisó el cuerpo y ninguna página sin clave se elimina.
    """
    plan = Plan(fecha=hoy)
    por_clave: dict[str, list[tuple[dict, dict]]] = {}
    for pg in paginas:
        p = propiedades(pg)
        clave = normalizar_clave(p.get(P["clave"]))
        if not clave:
            if con_cuerpo is not None and pg["id"] not in con_cuerpo and sin_datos(pg):
                plan.eliminaciones.append(Cambio("eliminar", "", "", page_id=pg["id"], url=pg.get("url"),
                                                 nota="Sin clave, sin datos y sin contenido", caso="vacia"))
                continue
            plan.revisar.append(Cambio("revisar", "", p.get(P["cliente"]) or "", page_id=pg["id"],
                                       url=pg.get("url"), nota="Sin clave en Título: no se puede comparar.",
                                       caso="sin_clave"))
            continue
        por_clave.setdefault(clave, []).append((pg, p))

    en_reporte = {f.clave for f in reporte}
    # ¿Reporte incompleto o equivocado? Normalmente casi todos los Vigente de Notion vienen cada semana.
    vigentes = {c for c, ex in por_clave.items() if any(p.get(P["morosidad"]) == VIGENTE for _, p in ex)}
    if len(vigentes) >= 20:
        vienen = len(vigentes & en_reporte) / len(vigentes)
        if vienen < 0.4:
            plan.avisos.append(("error", f"Solo {vienen:.0%} de los clientes Vigente de Notion vienen en este reporte. "
                                         "¿Es el archivo completo y de la semana correcta? Revisa antes de aplicar."))

    for f in reporte:
        existentes = por_clave.get(f.clave, [])
        if len(existentes) > 1:
            plan.revisar.append(Cambio("revisar", f.clave, f.cliente,
                                       nota=f"La clave está {len(existentes)} veces en Notion: no se tocó.", caso="repetida"))
            continue
        if not existentes:
            valores = {P["clave"]: f.clave, P["cliente"]: f.cliente, **_deuda(f, con_sucursal),
                       P["estado"]: ESTADO_NUEVO, P["prioridad"]: prioridad(1, f.vencimiento, hoy),
                       P["morosidad"]: VIGENTE, P["fecha_morosidad"]: hoy.isoformat(),
                       P["origen"]: nombre_mes(hoy)}
            plan.altas.append(Cambio("alta", f.clave, f.cliente, valores, nota="Cliente nuevo", caso="nuevo",
                                     saldo=f.saldo))
            continue

        pg, p = existentes[0]
        nuevos = _deuda(f, con_sucursal)
        notas = []
        if not p.get(P["cliente"]):
            nuevos[P["cliente"]] = f.cliente
        origen, escribir_origen = _origen(p, pg)
        volvio = p.get(P["estado"]) == PAGADO or p.get(P["morosidad"]) == LIQUIDADO
        if volvio:
            nueva, motivo = deuda_nueva(f, p)
            if nueva:
                origen, escribir_origen = (hoy.year, hoy.month), True
        if origen:
            mes = numero_mes(origen, hoy)
            nuevos[P["prioridad"]] = prioridad(mes, f.vencimiento, hoy)
            nuevos[P["morosidad"]] = morosidad(mes)
            if escribir_origen:
                nuevos[P["origen"]] = nombre_mes(date(*origen, 1))
            if mes > MESES_VIGENCIA:
                notas.append(f"Mes {mes}: expirado, va a cartera jurídica")
        else:
            notas.append("Sin mes de origen: no se calculó prioridad")
        if p.get(P["estado"]) == PAGADO:
            # Descripción de «Estado» en Notion: si un Pagado/Resuelto vuelve a salir en el
            # reporte (saldo nuevo o pago parcial), regresa a «Cliente».
            nuevos[P["estado"]] = ESTADO_NUEVO
            notas.append("Estaba Pagado/Resuelto y volvió a salir en el reporte")
        elif volvio:
            notas.append("Estaba liquidado y volvió a salir en el reporte")
        if volvio:
            notas.append(motivo)

        cambian = {k: v for k, v in nuevos.items() if not _iguales(p.get(k), v)}
        if P["morosidad"] in cambian:
            cambian[P["fecha_morosidad"]] = hoy.isoformat()
        if not cambian:
            plan.sin_cambio += 1
            continue
        plan.actualizaciones.append(Cambio(
            "actualizar", f.clave, p.get(P["cliente"]) or f.cliente, cambian,
            {k: p.get(k) for k in cambian}, pg["id"], pg.get("url"), "; ".join(notas),
            "volvio" if volvio else "expira" if cambian.get(P["morosidad"]) == EXPIRADO else "actualiza"))

    for clave, existentes in por_clave.items():
        if clave in en_reporte:
            continue
        for pg, p in existentes:
            cliente = p.get(P["cliente"]) or ""
            if p.get(P["estado"]) == PAGADO:
                # Reunión antes de Navidad (23 dic): ya no se elimina; pasa a «liquidado» y conserva el saldo.
                # Si ya estaba liquidado no se toca (no se vuelve a contar en el pre-informe).
                if p.get(P["morosidad"]) != LIQUIDADO:
                    plan.actualizaciones.append(Cambio(
                        "actualizar", clave, cliente,
                        {P["morosidad"]: LIQUIDADO, P["fecha_morosidad"]: hoy.isoformat()},
                        {P["morosidad"]: p.get(P["morosidad"]), P["fecha_morosidad"]: p.get(P["fecha_morosidad"])},
                        pg["id"], pg.get("url"), "Pagado/Resuelto y ya no viene en el reporte", "liquida",
                        float(p.get(P["saldo"]) or 0)))
            elif p.get(P["morosidad"]) == VIGENTE:
                # Luis (17 dic): si ya no viene y no está pagado, se queda como está. Solo cambia
                # cuando cumple los 6 meses: pasa a Expirados (sin escribir ningún otro dato).
                origen, _ = _origen(p, pg)
                if origen and (mes := numero_mes(origen, hoy)) > MESES_VIGENCIA:
                    plan.actualizaciones.append(Cambio(
                        "actualizar", clave, cliente,
                        {P["morosidad"]: EXPIRADO, P["fecha_morosidad"]: hoy.isoformat()},
                        {P["morosidad"]: VIGENTE, P["fecha_morosidad"]: p.get(P["fecha_morosidad"])},
                        pg["id"], pg.get("url"), f"Mes {mes}: expirado, va a cartera jurídica (ya no viene en el reporte)",
                        "expira_sin_reporte"))
    return plan


# Para el desglose (pantalla y Excel): caso -> (título, qué dice la regla). En este orden.
CASOS = {
    "nuevo": ("Clientes nuevos", "No estaban en Notion: se agregan con Estado «Cliente», Prioridad Baja, "
              "Mes de Origen = mes de la carga y Estatus morosidad «Vigente»."),
    "actualiza": ("Clientes que ya existían", "Solo se actualizan saldo, interés, saldo total, documentos y "
                  "vencimiento, y se recalcula la prioridad por el Mes de Origen. El Estado no se toca."),
    "volvio": ("Pagado/Resuelto o liquidados que volvieron a salir", "Estaban en Pagado/Resuelto y vienen otra vez en el "
               "reporte: se actualiza su deuda, su Estado regresa a «Cliente» y vuelven a Vigente. Si el vencimiento "
               "del reporte es posterior al que tenían, es deuda nueva y el Mes de Origen empieza de nuevo (Prioridad "
               "Baja); si no, es la misma deuda y se conserva."),
    "expira": ("Cumplen 6 meses", "Pasaron del mes 6 desde su Mes de Origen: Estatus morosidad «Expirados» "
               "(después van a cartera jurídica)."),
    "expira_sin_reporte": ("Cumplen 6 meses y ya no vienen", "Ya no vienen en el reporte y no están pagados: "
                           "no se modifica nada, salvo que pasan a «Expirados» al cumplir 6 meses."),
    "liquida": ("Pagado/Resuelto que se liquidan", "Están en Pagado/Resuelto y ya no vienen en el reporte: su "
                "Estatus morosidad pasa a «liquidado» y se conserva todo lo demás, sobre todo el saldo. Los que ya "
                "estaban liquidados no se vuelven a contar."),
    "vacia": ("Páginas vacías que se eliminan", "No tienen clave, ningún dato ni contenido: se mandan a la "
              "papelera de Notion (se pueden restaurar unos 30 días)."),
    "sin_clave": ("Registros sin clave con datos", "No tienen clave en Título pero sí algún dato o contenido: "
                  "no se pueden comparar y no se tocan."),
    "repetida": ("Claves repetidas", "La clave está más de una vez en Notion: no se tocan hasta que se corrija."),
}


@dataclass
class Resumen:
    """Pre-informe: montos sobre el campo Saldo (sin interés ni saldo total), como se pidió el 23 dic."""
    nuevos: int
    monto_nuevos: float
    liquidados: int
    monto_liquidado: float
    expiran: int
    actualizados: int
    vacias: int


def resumen(plan: Plan) -> Resumen:
    g = por_caso(plan)
    n = lambda *casos: sum(len(g.get(c, [])) for c in casos)  # noqa: E731
    return Resumen(
        nuevos=n("nuevo"), monto_nuevos=round(sum(c.saldo for c in g.get("nuevo", [])), 2),
        liquidados=n("liquida"), monto_liquidado=round(sum(c.saldo for c in g.get("liquida", [])), 2),
        expiran=n("expira", "expira_sin_reporte"), actualizados=n("actualiza", "volvio"), vacias=n("vacia"))


def por_caso(plan: Plan) -> dict[str, list[Cambio]]:
    """Cambios agrupados por caso, en el orden de CASOS (solo los casos con algo)."""
    grupos = {c: [] for c in CASOS}
    for c in plan.todos():
        grupos.setdefault(c.caso, []).append(c)
    return {k: v for k, v in grupos.items() if v}


MAX_ERRORES_SEGUIDOS = 10


def propiedades_faltantes(plan: Plan, escritor) -> list[str]:
    """Propiedades que el plan quiere escribir y no existen en la base (p. ej. alguien renombró una)."""
    if not hasattr(escritor, "tiene"):
        return []
    usadas = {k for c in plan.altas + plan.actualizaciones for k in c.valores}
    return sorted(k for k in usadas if not escritor.tiene(k))


def aplicar(plan: Plan, escritor, avance=None, punto=None, cada: int = 10) -> list[tuple[Cambio, str | None]]:
    """Escribe en Notion las altas, actualizaciones y eliminaciones del plan.

    `escritor` es un notion_escritura.EscritorNotion. `avance(hechos, total)` es opcional (barra de
    progreso). `punto(resultados)` se llama cada `cada` cambios con lo hecho hasta ahí (para ir
    anotando el registro por si la carga se interrumpe). Devuelve (cambio, error o None) por cada uno.
    Un error no detiene los demás, salvo que fallen MAX_ERRORES_SEGUIDOS seguidos (token sin permiso,
    sin internet, base cambiada): entonces no se intenta el resto y se marca así.
    Antes de escribir nada revisa que existan todas las propiedades; si falta alguna, no escribe nada.
    """
    from .notion import explicar_error

    faltan = propiedades_faltantes(plan, escritor)
    if faltan:
        raise ValueError(f"La base de Notion ya no tiene estas propiedades: {', '.join(faltan)}. "
                         "No se escribió nada. Revisa si alguien las renombró.")
    pendientes = plan.altas + plan.actualizaciones + plan.eliminaciones
    resultados: list[tuple[Cambio, str | None]] = []
    seguidos = 0
    for i, c in enumerate(pendientes, 1):
        if seguidos >= MAX_ERRORES_SEGUIDOS:
            ultimo = resultados[-1][1]
            resultados += [(x, f"No se intentó: se detuvo tras {seguidos} errores seguidos ({ultimo})")
                           for x in pendientes[i - 1:]]
            break
        try:
            if c.accion == "alta":
                escritor.crear(c.valores)
            elif c.accion == "actualizar":
                escritor.actualizar(c.page_id, c.valores)
            elif c.accion == "eliminar":
                escritor.eliminar(c.page_id)
            resultados.append((c, None))
            seguidos = 0
        except Exception as e:  # noqa: BLE001
            resultados.append((c, explicar_error(e, detalle_tecnico=True)))
            seguidos += 1
        if avance:
            avance(i, len(pendientes))
        if punto and i % cada == 0 and i < len(pendientes):
            punto(resultados)
    return resultados


_PESOS = {P["saldo"], P["interes"], P["saldo_total"]}
_FECHAS = {P["vencimiento"], P["fecha_morosidad"]}


def formato(propiedad: str, v) -> str:
    """Valor legible: pesos con comas y 2 decimales, fechas dd/mm/aaaa, vacío como «—»."""
    if v in (None, ""):
        return "—"
    if propiedad in _PESOS:
        try:
            return f"${float(v):,.2f}"
        except (TypeError, ValueError):
            return str(v)
    if propiedad in _FECHAS:
        try:
            return date.fromisoformat(str(v)[:10]).strftime("%d/%m/%Y")
        except ValueError:
            return str(v)
    if propiedad == P["documentos"] and isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def renglones(c: Cambio, omitir: tuple = ()) -> list[tuple[str, str, str]]:
    """Un (campo, antes, ahora) por cada propiedad que cambia, ya con formato. En un alta, antes = «—»."""
    if c.accion == "eliminar":
        return [("Página", "Vacía", "A la papelera de Notion")]
    if c.accion == "revisar":
        return [("Registro", "—", "No se toca")]
    if c.antes:
        return [(k, formato(k, c.antes.get(k)), formato(k, v)) for k, v in c.valores.items()]
    return [(k, "—", formato(k, v)) for k, v in c.valores.items() if v not in (None, "") and k not in omitir]


def detalle(c: Cambio, sep: str = "; ", omitir: tuple = ()) -> str:
    """'Saldo: $100.00 → $500.00; Prioridad: Baja → Media' (o solo los valores, en un alta).

    `sep="\n"` deja un cambio por renglón (pantalla). `omitir`: propiedades que no se muestran.
    """
    if c.antes:
        partes = [f"{k}: {formato(k, c.antes.get(k))} → {formato(k, v)}" for k, v in c.valores.items()]
    else:
        partes = [f"{k}: {formato(k, v)}" for k, v in c.valores.items() if v not in (None, "") and k not in omitir]
    return sep.join(partes)


def tabla(plan: Plan) -> pd.DataFrame:
    """El plan como tabla (para revisar en Excel antes de aplicar)."""
    filas = [{"Acción": c.accion, "Caso": CASOS.get(c.caso, (c.caso,))[0], "Clave": c.clave, "Cliente": c.cliente,
              "Cambios": detalle(c), "Nota": c.nota, "Notion": c.url or ""} for c in plan.todos()]
    return pd.DataFrame(filas, columns=["Acción", "Caso", "Clave", "Cliente", "Cambios", "Nota", "Notion"])
