"""Carga semanal: subir el reporte de antigüedad de saldos y pasarlo a «Estatus Clientes Cobranza».

Pasos: 1) subir el Excel, 2) ver el desglose de lo que se haría según las reglas de cada caso
(hub/datos/semanal.py) sin escribir nada, 3) confirmar y aplicar, 4) ver el desglose de lo que se hizo.

Solo sale en la barra si CARGA_SEMANAL = true o hay NOTION_TOKEN_ESCRITURA (en la computadora de quien
hace la carga; nunca en el Cloud Run de las sucursales). Aplicar necesita NOTION_TOKEN_ESCRITURA.
"""

from __future__ import annotations

import hashlib
import io
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from hub.datos import registro, semanal
from hub.datos.notion import REGISTRO_CARGAS, ClienteNotion, explicar_error, fuentes
from hub.ui.comun import _secreto, entorno_notion, fondo_aurora, pantalla_carga, sin_markdown, token_notion

DS = fuentes(entorno_notion())["vigente"]
DS_REGISTRO = _secreto("NOTION_REGISTRO_CARGAS") or REGISTRO_CARGAS
MINUTOS_DESGLOSE = 15  # más que esto entre leer Notion y aplicar: hay que volver a leer
COLUMNAS = {"Clave": st.column_config.TextColumn(width="small"),
            "Cliente": st.column_config.TextColumn(width="medium"),
            "Campo": st.column_config.TextColumn(width="small"),
            "Antes": st.column_config.TextColumn(width="small"),
            "Ahora": st.column_config.TextColumn(width="small"),
            "Nota": st.column_config.TextColumn(width="medium"),
            "Notion": st.column_config.LinkColumn(display_text="Abrir", width="small")}

with st.container(key="hero"):
    fondo_aurora()
    st.title("Carga semanal")
    st.caption("Sube el reporte de antigüedad de saldos (hoja Vencidos). Primero verás qué se haría con cada "
               "cliente; en Notion no se escribe nada hasta que confirmes.")

with st.expander("Reglas de la carga (reunión con Luis, dic 2026)", icon=":material/rule:"):
    st.markdown("\n".join(f"- **{t}:** {r}" for t, r in semanal.CASOS.values()))
    st.markdown("- **Prioridad:** por mes desde el Mes de Origen de Mora: meses 1 y 2 Baja, 3 y 4 Media, 5 y 6 Alta.")

token = token_notion()
token_escritura = _secreto("NOTION_TOKEN_ESCRITURA")
if not token:
    st.warning("Falta NOTION_TOKEN en .streamlit/secrets.toml: sin él no se puede comparar contra Notion.",
               icon=":material/key_off:")
    st.stop()

# ---------------------------------------------------------------------------
# 1) Archivo
# ---------------------------------------------------------------------------

c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
archivo = c1.file_uploader("Reporte de la semana", type=["xlsx"], key="carga_archivo",
                           help="Reporte_AntigSaldos_CxC SEM NN-vencidos-limpio.xlsx")
hoy_mx = datetime.now(ZoneInfo("America/Mexico_City")).date()
fecha = c2.date_input("Fecha de la carga", value=hoy_mx, format="DD/MM/YYYY", key="carga_fecha",
                      help="Con esta fecha se cuentan los meses desde el Mes de Origen.")

if archivo is None:
    st.session_state.pop("carga_resultado", None)
    st.info("Sube el Excel para ver el desglose.", icon=":material/upload_file:")
    st.stop()

contenido = archivo.getvalue()
huella = hashlib.sha256(contenido).hexdigest()[:16]


@st.cache_data(show_spinner=False, max_entries=4)
def _leer_reporte(huella: str, _contenido: bytes) -> tuple[list[semanal.FilaReporte], list[str]]:
    return semanal.leer_reporte_con_avisos(io.BytesIO(_contenido))


try:
    reporte, avisos_reporte = _leer_reporte(huella, contenido)
except Exception as e:  # noqa: BLE001
    st.error(f"No se pudo leer el Excel: {sin_markdown(e)}", icon=":material/error:")
    st.stop()
if not reporte:
    st.warning("El reporte no trae clientes.", icon=":material/warning:")
    st.stop()


# Notion se lee una vez por archivo (tarda unos segundos) y se guarda en la sesión.
def _leer_notion() -> None:
    cliente = ClienteNotion(token)
    esquema = cliente.data_source(DS).get("properties", {})
    paginas = list(cliente.consultar(DS))
    # Las páginas sin clave ni datos solo se eliminan si su cuerpo también está vacío.
    con_cuerpo = {pid for pid in semanal.candidatas_vacias(paginas) if cliente.tiene_contenido(pid)}
    reg, problema = registro.abrir(cliente, DS_REGISTRO)
    st.session_state["carga_notion"] = {
        "paginas": paginas,
        "con_sucursal": any(" ".join(n.split()) == semanal.P["sucursal"] for n in esquema),
        "con_cuerpo": con_cuerpo,
        "registro": reg, "problema_registro": problema,
        "leido": time.time(),
    }


if st.session_state.pop("forzar_recarga", False):  # botón «Actualizar» de la barra: vuelve a leer Notion
    st.session_state.pop("carga_notion", None)
    st.session_state.pop("carga_resultado", None)
if "carga_notion" not in st.session_state or st.session_state.get("carga_huella") != huella:
    st.session_state.pop("carga_resultado", None)
    aviso = pantalla_carga("Preparando desglose de carga", ("Leyendo Notion", "Registro de cargas", "Comparando con el reporte"),
                           f"{len(reporte):,} clientes en el reporte. Tarda unos segundos; todavía no se escribe nada.")
    try:
        _leer_notion()
    except Exception as e:  # noqa: BLE001
        aviso.empty()
        st.error(explicar_error(e), icon=":material/error:")
        st.stop()
    aviso.empty()
    st.session_state["carga_huella"] = huella

notion = st.session_state["carga_notion"]
plan = semanal.planear(notion["paginas"], reporte, fecha, con_sucursal=notion["con_sucursal"],
                       con_cuerpo=notion["con_cuerpo"])
grupos = semanal.por_caso(plan)
res = semanal.resumen(plan)
reg = notion["registro"]
resultado = st.session_state.get("carga_resultado")

# ---------------------------------------------------------------------------
# 2) Desglose
# ---------------------------------------------------------------------------


def _filas(c: semanal.Cambio, error: str | None = None) -> list[dict]:
    """Un renglón por cada cambio del cliente; clave, cliente, nota y enlace solo en el primero."""
    salida = []
    for i, (campo, antes, ahora) in enumerate(semanal.renglones(c, omitir=(semanal.P["clave"], semanal.P["cliente"]))):
        fila = {}
        if resultado is not None:
            fila["Resultado"] = ("Error: " + error if error else "Hecho") if i == 0 else ""
        primero = i == 0
        salida.append(fila | {"Clave": c.clave if primero else "", "Cliente": c.cliente if primero else "",
                              "Campo": campo, "Antes": antes, "Ahora": ahora,
                              "Nota": c.nota if primero else "", "Notion": (c.url or None) if primero else None})
    return salida


def _llave(c: semanal.Cambio) -> tuple:
    return (c.accion, c.clave, c.page_id)


errores = {_llave(c): e for c, e in resultado["detalle"]} if resultado else {}

if resultado:
    hechos = sum(1 for _, e in resultado["detalle"] if not e)
    fallas = len(resultado["detalle"]) - hechos
    (st.success if not fallas else st.warning)(
        f"Carga aplicada el {resultado['cuando']:%d/%m/%Y %H:%M}: {hechos:,} cambios escritos en Notion"
        + (f", {fallas:,} con error (abajo dice cuáles)." if fallas else "."),
        icon=":material/task_alt:" if not fallas else ":material/warning:")
    if resultado.get("registro_error"):
        st.error("Los cambios sí se escribieron, pero no se pudo anotar la carga en el registro: "
                 f"{resultado['registro_error']} Anótala a mano en «Registro de cargas semanales».",
                 icon=":material/error:")
    elif resultado.get("carga"):
        st.caption(f"Anotada en el registro de cargas ({'Notion' if reg.lugar == 'notion' else 'esta computadora'}) "
                   f"como {resultado['carga'].nombre()}.")
    st.subheader("Desglose de lo que se hizo")
else:
    st.subheader("Desglose de lo que se haría")
    st.caption(f"{archivo.name} · {len(reporte):,} clientes en el reporte · fecha de carga {fecha:%d/%m/%Y}. "
               "Todavía no se ha escrito nada en Notion.")

def _pesos(v: float) -> str:
    return f"${v:,.2f}"


if notion["problema_registro"]:
    st.warning(notion["problema_registro"], icon=":material/history:")
aviso_registro = None if resultado else registro.aviso(reg.cargas, fecha, registro.semana_de(archivo.name))
if aviso_registro:
    nivel, texto = aviso_registro
    {"error": st.error, "warning": st.warning, "info": st.info}[nivel](texto, icon=":material/history:")
if not resultado:
    for nivel, texto in plan.avisos:
        (st.error if nivel == "error" else st.warning)(texto, icon=":material/report:")
    if avisos_reporte:
        with st.expander(f"Revisa el Excel · {len(avisos_reporte)} detalle(s)", icon=":material/table_view:"):
            st.markdown("\n".join(f"- {sin_markdown(a)}" for a in avisos_reporte))

with st.container(key="resumen"):
    st.markdown("**Pre-informe**" if not resultado else "**Informe de lo que se pidió**")
    m1, m2 = st.columns(2)
    m1.metric("Ingresado (liquidados)", _pesos(res.monto_liquidado),
              help="Suma del Saldo de los Pagado/Resuelto que ya no vienen y pasan a «liquidado». Sin interés.")
    m2.metric("Saldo de clientes nuevos", _pesos(res.monto_nuevos),
              help="Suma del Saldo de los clientes que se agregan. Sin interés.")
    numeros = [("Nuevos", res.nuevos), ("Se liquidan", res.liquidados), ("Pasan a Expirados", res.expiran),
               ("Se actualizan", res.actualizados), ("Sin cambio", plan.sin_cambio),
               ("Vacías a eliminar", res.vacias)]
    for col, (nombre, valor) in zip(st.columns(len(numeros)), numeros):
        col.metric(nombre, f"{valor:,}")
    no_se_tocan = len(grupos.get("sin_clave", [])) + len(grupos.get("repetida", []))
    if no_se_tocan:
        st.caption(f"{no_se_tocan:,} registros sin clave con datos o con clave repetida no se tocan (abajo dice cuáles).")

if not notion["con_sucursal"]:
    st.caption("La base todavía no tiene la propiedad «Sucursal»: ese dato del reporte no se carga.")

for caso, cambios in grupos.items():
    titulo, regla = semanal.CASOS.get(caso, (caso, ""))
    con_error = sum(1 for c in cambios if errores.get(_llave(c)))
    etiqueta = f"{titulo} · {len(cambios):,}" + (f" · {con_error} con error" if con_error else "")
    with st.expander(etiqueta, expanded=bool(con_error)):
        st.caption(regla)
        tabla = pd.DataFrame([f for c in cambios for f in _filas(c, errores.get(_llave(c)))])
        if tabla["Notion"].isna().all():  # altas: todavía no tienen página en Notion
            tabla = tabla.drop(columns="Notion")
        if not tabla["Nota"].astype(bool).any():
            tabla = tabla.drop(columns="Nota")
        st.dataframe(tabla, hide_index=True, column_config=COLUMNAS, width="stretch", placeholder="",
                     height=min(35 * len(tabla) + 38, 560))

excel = io.BytesIO()
semanal.tabla(plan).to_excel(excel, index=False)


def _pdf() -> bytes:
    from hub.datos import informe_pdf

    datos = informe_pdf.Datos(plan, archivo.name, len(reporte), fecha, aviso_registro,
                              otros=plan.avisos + [("warning", a) for a in avisos_reporte])
    if resultado:
        carga = resultado.get("carga")
        datos.aplicada, datos.errores = resultado["cuando"], errores
        datos.registro = (f"No se pudo anotar en el registro de cargas: {resultado['registro_error']}"
                          if resultado.get("registro_error") else
                          f"Anotada en el registro de cargas como {carga.nombre()}." if carga else None)
    return informe_pdf.generar(datos)


b1, b3, b2, _ = st.columns([1, 1, 1, 1])
b1.download_button("Descargar desglose (Excel)", excel.getvalue(), icon=":material/download:",
                   file_name=f"plan_{fecha:%Y-%m-%d}.xlsx", width="stretch")
b3.download_button("Informe aplicado (PDF)" if resultado else "Pre-informe (PDF)", _pdf, mime="application/pdf",
                   icon=":material/picture_as_pdf:", width="stretch",
                   file_name=f"{'informe_aplicado' if resultado else 'preinforme'}_{fecha:%Y-%m-%d}.pdf",
                   help="Resumen con los montos, los conteos y todos los cambios por caso.")
if b2.button("Volver a leer Notion", icon=":material/refresh:", width="stretch",
             help=f"Notion se leyó a las {datetime.fromtimestamp(notion['leido']):%H:%M}"):
    st.session_state.pop("carga_notion", None)
    st.session_state.pop("carga_resultado", None)
    st.rerun()

# ---------------------------------------------------------------------------
# 3) Aplicar
# ---------------------------------------------------------------------------

if resultado:
    st.info("Para otra carga, sube el reporte de la semana siguiente. Si vuelves a leer Notion verás qué "
            "quedó pendiente.", icon=":material/info:")
    st.stop()

total = len(plan.altas) + len(plan.actualizaciones) + len(plan.eliminaciones)
st.subheader("Aplicar en Notion")
if not total:
    st.success("No hay nada que cambiar en Notion.", icon=":material/check_circle:")
    st.stop()
if not token_escritura:
    st.warning("Para aplicar falta NOTION_TOKEN_ESCRITURA en .streamlit/secrets.toml (integración con permiso "
               "de insertar y actualizar contenido). El desglose de arriba sí es válido.", icon=":material/key_off:")
    st.stop()

ok = st.checkbox(f"Revisé el desglose: escribir {total:,} cambios en Notion "
                 f"({len(plan.altas):,} altas, {len(plan.actualizaciones):,} actualizaciones, "
                 f"{len(plan.eliminaciones):,} {'página vacía' if len(plan.eliminaciones) == 1 else 'páginas vacías'} "
                 "a la papelera).", key="carga_ok")
if aviso_registro and aviso_registro[0] == "error":
    ok = st.checkbox("Sé que esta semana ya se aplicó y quiero aplicarla otra vez.", key="carga_repetir") and ok
if any(n == "error" for n, _ in plan.avisos):
    ok = st.checkbox("Revisé el aviso del reporte y sí es el archivo correcto.", key="carga_reporte_ok") and ok
minutos = (time.time() - notion["leido"]) / 60
if minutos > MINUTOS_DESGLOSE:
    st.warning(f"El desglose se armó hace {minutos:.0f} minutos y Cobranza pudo cambiar algo en Notion desde "
               "entonces. Vuelve a leer Notion antes de aplicar.", icon=":material/schedule:")
    ok = False
if st.button("Aplicar carga", type="primary", icon=":material/cloud_upload:", disabled=not ok):
    from hub.datos.notion_escritura import EscritorNotion

    barra = st.progress(0.0, text="Escribiendo en Notion…")
    cuando = datetime.now(registro.MX)
    try:
        escritor = EscritorNotion(token_escritura, DS)
        if reg.lugar == "notion":
            reg.escritor = EscritorNotion(token_escritura, reg.ds)
        anotador = registro.Anotador(reg, fecha, archivo.name, cuando)
        faltan = semanal.propiedades_faltantes(plan, escritor)
        if faltan:
            raise ValueError(f"La base de Notion ya no tiene estas propiedades: {', '.join(faltan)}. "
                             "No se escribió nada. Revisa si alguien las renombró.")
        anotador.empezar()  # fila «(incompleta)» por si la carga se interrumpe
        detalle = semanal.aplicar(plan, escritor,
                                  lambda i, n: barra.progress(i / n, text=f"Escribiendo en Notion… {i:,} de {n:,}"),
                                  punto=anotador.avance)
    except Exception as e:  # noqa: BLE001
        barra.empty()
        st.error(explicar_error(e) if not isinstance(e, ValueError) else str(e), icon=":material/error:")
        st.stop()
    anotador.terminar(detalle)
    carga, registro_error = anotador.carga, anotador.error
    st.session_state["carga_resultado"] = {"detalle": detalle, "cuando": cuando, "carga": carga,
                                           "registro_error": registro_error}
    st.session_state.pop("carga_ok", None)
    st.session_state.pop("carga_repetir", None)
    st.session_state.pop("carga_reporte_ok", None)
    st.rerun()
