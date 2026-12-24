"""Carga semanal: pasa el reporte de antigüedad de saldos a «Estatus Clientes Cobranza».

Uso (en la carpeta del HUB):
    .venv\\Scripts\\python scripts\\carga_semanal.py "Reporte_AntigSaldos_CxC SEM 50-vencidos-limpio.xlsx"
    .venv\\Scripts\\python scripts\\carga_semanal.py "<reporte>.xlsx" --aplicar

Sin --aplicar es una PRUEBA EN SECO: lee Notion, muestra qué cambiaría y deja el detalle en
salida/plan_<fecha>.xlsx. No escribe nada.
Con --aplicar escribe en Notion. Necesita NOTION_TOKEN_ESCRITURA (integración con permiso de
insertar y actualizar contenido); la app del HUB sigue usando su token de solo lectura.

Reglas: hub/datos/semanal.py.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from hub.datos import registro, semanal  # noqa: E402
from hub.datos.notion import REGISTRO_CARGAS, ClienteNotion, claves_token, explicar_error, fuentes  # noqa: E402
from scripts.refrescar_datos import leer  # noqa: E402

SALIDA = RAIZ / "salida"


def _resumen(plan: semanal.Plan, total_reporte: int) -> str:
    r = semanal.resumen(plan)
    no_se_tocan = len(plan.revisar)
    return (
        f"Reporte: {total_reporte} clientes · fecha de carga {plan.fecha:%d/%m/%Y}\n"
        f"  Pre-informe (sobre el Saldo, sin interés)\n"
        f"    Ingresado (liquidados):     ${r.monto_liquidado:,.2f}  ({r.liquidados} clientes)\n"
        f"    Saldo de clientes nuevos:   ${r.monto_nuevos:,.2f}  ({r.nuevos} clientes)\n"
        f"  Pasan a Expirados:            {r.expiran}\n"
        f"  Existentes que cambian:       {r.actualizados}\n"
        f"  Existentes sin cambio:        {plan.sin_cambio}\n"
        f"  Páginas vacías (a la papelera): {r.vacias}\n"
        f"  Sin clave con datos o repetidos (no se tocan): {no_se_tocan}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reporte", type=Path, help="Excel de antigüedad de saldos (hoja Vencidos)")
    ap.add_argument("--aplicar", action="store_true", help="escribir en Notion (sin esto, solo prueba en seco)")
    ap.add_argument("--fecha", help="fecha de la carga AAAA-MM-DD (por omisión, hoy en Ciudad de México)")
    ap.add_argument("--hoja", help="nombre de la hoja (por omisión «Vencidos» o la primera)")
    ap.add_argument("--repetir", action="store_true", help="aplicar aunque esa semana ya esté en el registro")
    ap.add_argument("--forzar", action="store_true", help="aplicar aunque el reporte parezca incompleto")
    a = ap.parse_args(argv)

    hoy = date.fromisoformat(a.fecha) if a.fecha else datetime.now(ZoneInfo("America/Mexico_City")).date()
    ds = fuentes("produccion")["vigente"]

    clave_token = "NOTION_TOKEN_ESCRITURA" if a.aplicar else None
    token = leer(clave_token) if clave_token else next((t for t in map(leer, claves_token("produccion")) if t), "")
    if not token:
        print("Falta NOTION_TOKEN_ESCRITURA en .streamlit/secrets.toml." if a.aplicar
              else "Falta NOTION_TOKEN en .streamlit/secrets.toml.")
        return 1

    try:
        reporte, avisos_reporte = semanal.leer_reporte_con_avisos(a.reporte, a.hoja)
    except ValueError as e:
        print(f"No se pudo leer el reporte: {e}")
        return 1
    for aviso in avisos_reporte:
        print(f"Aviso del Excel: {aviso}")
    if not reporte:
        print("El reporte no trae clientes: no se hizo nada.")
        return 1

    try:
        if a.aplicar:
            from hub.datos.notion_escritura import EscritorNotion

            cliente = EscritorNotion(token, ds)
            con_sucursal = cliente.tiene(semanal.P["sucursal"])
        else:
            cliente = ClienteNotion(token)
            esquema = cliente.data_source(ds).get("properties", {})
            con_sucursal = any(" ".join(n.split()) == semanal.P["sucursal"] for n in esquema)
        paginas = list(cliente.consultar(ds))
        con_cuerpo = {pid for pid in semanal.candidatas_vacias(paginas) if cliente.tiene_contenido(pid)}
    except Exception as e:  # noqa: BLE001
        print(explicar_error(e, detalle_tecnico=True))
        return 1

    ds_registro = leer("NOTION_REGISTRO_CARGAS") or REGISTRO_CARGAS
    reg, problema = registro.abrir(cliente, ds_registro)
    if problema:
        print(f"Aviso: {problema}")
    avisar = registro.aviso(reg.cargas, hoy, registro.semana_de(a.reporte.name))

    plan = semanal.planear(paginas, reporte, hoy, con_sucursal=con_sucursal, con_cuerpo=con_cuerpo)
    print(_resumen(plan, len(reporte)))
    if avisar:
        print(f"\n{'¡OJO! ' if avisar[0] != 'info' else ''}{avisar[1]}")
    for nivel, texto in plan.avisos:
        print(f"\n¡OJO! {texto}")
    if not con_sucursal:
        print("  (La base aún no tiene la propiedad «Sucursal»: no se escribe la sucursal.)")

    SALIDA.mkdir(exist_ok=True)
    archivo = SALIDA / f"plan_{hoy:%Y-%m-%d}{'_aplicado' if a.aplicar else ''}.xlsx"
    try:
        semanal.tabla(plan).to_excel(archivo, index=False)
        print(f"Detalle: {archivo}")
    except OSError as e:
        print(f"No se pudo guardar el detalle ({e}).")

    if not a.aplicar:
        print("\nPrueba en seco: no se escribió nada. Revisa el detalle y corre de nuevo con --aplicar.")
        return 0

    if avisar and avisar[0] == "error" and not a.repetir:
        print("No se aplicó. Si de verdad quieres repetir esta semana, corre de nuevo con --repetir.")
        return 1
    if any(n == "error" for n, _ in plan.avisos) and not a.forzar:
        print("No se aplicó por el aviso del reporte. Si sí es el archivo correcto, corre de nuevo con --forzar.")
        return 1
    faltan = semanal.propiedades_faltantes(plan, cliente)
    if faltan:
        print(f"La base de Notion ya no tiene estas propiedades: {', '.join(faltan)}. No se escribió nada.")
        return 1

    if reg.lugar == "notion":
        from hub.datos.notion_escritura import EscritorNotion

        reg.escritor = EscritorNotion(token, reg.ds)
    anotador = registro.Anotador(reg, hoy, a.reporte.name)
    anotador.empezar()
    resultados = semanal.aplicar(plan, cliente, punto=anotador.avance)
    anotador.terminar(resultados)
    errores = 0
    for c, error in resultados:
        if error:
            errores += 1
            print(f"  ✗ {c.accion} {c.clave} {c.cliente}: {error}")
    print(f"\nListo: {len(resultados) - errores} cambios escritos en Notion, {errores} con error.")
    if anotador.error:
        print(f"No se pudo anotar la carga en el registro: {anotador.error} Anótala a mano.")
        errores += 1
    elif anotador.carga:
        print(f"Anotada en el registro de cargas como {anotador.carga.nombre()}.")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
