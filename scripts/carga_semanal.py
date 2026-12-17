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

from hub.datos import semanal  # noqa: E402
from hub.datos.notion import ClienteNotion, claves_token, explicar_error, fuentes  # noqa: E402
from scripts.refrescar_datos import leer  # noqa: E402

SALIDA = RAIZ / "salida"


def _resumen(plan: semanal.Plan, total_reporte: int) -> str:
    return (
        f"Reporte: {total_reporte} clientes · fecha de carga {plan.fecha:%d/%m/%Y}\n"
        f"  Nuevos (se agregan):          {len(plan.altas)}\n"
        f"  Existentes que cambian:       {len(plan.actualizaciones)}\n"
        f"  Existentes sin cambio:        {plan.sin_cambio}\n"
        f"  Pagado/Resuelto (se eliminan): {len(plan.eliminaciones)}\n"
        f"  Sin clave o repetidos (no se tocan): {len(plan.revisar)}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reporte", type=Path, help="Excel de antigüedad de saldos (hoja Vencidos)")
    ap.add_argument("--aplicar", action="store_true", help="escribir en Notion (sin esto, solo prueba en seco)")
    ap.add_argument("--fecha", help="fecha de la carga AAAA-MM-DD (por omisión, hoy en Ciudad de México)")
    ap.add_argument("--hoja", help="nombre de la hoja (por omisión «Vencidos» o la primera)")
    a = ap.parse_args(argv)

    hoy = date.fromisoformat(a.fecha) if a.fecha else datetime.now(ZoneInfo("America/Mexico_City")).date()
    ds = fuentes("produccion")["vigente"]

    clave_token = "NOTION_TOKEN_ESCRITURA" if a.aplicar else None
    token = leer(clave_token) if clave_token else next((t for t in map(leer, claves_token("produccion")) if t), "")
    if not token:
        print("Falta NOTION_TOKEN_ESCRITURA en .streamlit/secrets.toml." if a.aplicar
              else "Falta NOTION_TOKEN en .streamlit/secrets.toml.")
        return 1

    reporte = semanal.leer_reporte(a.reporte, a.hoja)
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
    except Exception as e:  # noqa: BLE001
        print(explicar_error(e, detalle_tecnico=True))
        return 1

    plan = semanal.planear(paginas, reporte, hoy, con_sucursal=con_sucursal)
    print(_resumen(plan, len(reporte)))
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

    errores = 0
    for c in plan.altas + plan.actualizaciones + plan.eliminaciones:
        try:
            if c.accion == "alta":
                cliente.crear(c.valores)
            elif c.accion == "actualizar":
                cliente.actualizar(c.page_id, c.valores)
            elif c.accion == "eliminar":
                cliente.eliminar(c.page_id)
        except Exception as e:  # noqa: BLE001
            errores += 1
            print(f"  ✗ {c.accion} {c.clave} {c.cliente}: {explicar_error(e, detalle_tecnico=True)}")
    hechos = len(plan.altas) + len(plan.actualizaciones) + len(plan.eliminaciones) - errores
    print(f"\nListo: {hechos} cambios escritos en Notion, {errores} con error.")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
