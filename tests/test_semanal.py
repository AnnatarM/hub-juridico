from datetime import date

import pandas as pd
import pytest

from hub.datos import semanal as s
from hub.datos.notion_escritura import a_notion

HOY = date(2026, 12, 16)


def _pagina(pid, clave, estado="Cliente", origen="Diciembre 2026", morosidad="Vigente", saldo=100.0,
            prioridad="Baja", creado="2026-12-01T16:00:00.000Z", cliente="CLIENTE"):
    def txt(t):
        return [{"plain_text": t}] if t else []
    return {
        "id": pid, "url": f"https://notion.so/{pid}", "created_time": creado,
        "properties": {
            "Título": {"type": "title", "title": txt(clave)},
            "Cliente": {"type": "rich_text", "rich_text": txt(cliente)},
            "Estado": {"type": "status", "status": {"name": estado}},
            "Mes de Origen de Mora": {"type": "select", "select": {"name": origen} if origen else None},
            "Estatus morosidad": {"type": "select", "select": {"name": morosidad} if morosidad else None},
            "Prioridad": {"type": "select", "select": {"name": prioridad} if prioridad else None},
            "Saldo": {"type": "number", "number": saldo},
            "Interés": {"type": "number", "number": 10.0},
            "Saldo Total": {"type": "number", "number": saldo + 10},
            "Documentos": {"type": "number", "number": 1},
            "Vencimiento": {"type": "date", "date": {"start": "2026-11-01"}},
        },
    }


def _fila(clave, saldo=100.0, cliente="CLIENTE"):
    return s.FilaReporte(clave, cliente, 1, date(2026, 11, 1), saldo, 10.0, saldo + 10, "Hermosillo")


def test_meses_y_prioridad():
    assert s.nombre_mes(date(2026, 12, 3)) == "Diciembre 2026"
    assert s.leer_mes("Septiembre 2026") == (2026, 9)
    assert s.leer_mes("algo") is None
    assert s.numero_mes((2026, 12), HOY) == 1
    assert s.numero_mes((2026, 6), HOY) == 7  # junio en diciembre: ya expiró (reunión)
    assert [s.prioridad(m) for m in range(1, 8)] == ["Baja", "Baja", "Media", "Media", "Alta", "Alta", "Alta"]
    assert s.morosidad(6) == "Vigente" and s.morosidad(7) == "Expirados"


def test_clave_a_cinco_digitos():
    assert s.normalizar_clave(251) == "00251"
    assert s.normalizar_clave("251.0") == "00251"
    assert s.normalizar_clave("14170") == "14170"
    assert s.normalizar_clave(None) == ""


def test_cliente_nuevo_entra_gris_y_baja():
    plan = s.planear([], [_fila("00251", cliente="RIGOBERTO")], HOY)
    (alta,) = plan.altas
    assert alta.valores["Estado"] == "Cliente"
    assert alta.valores["Prioridad"] == "Baja"
    assert alta.valores["Mes de Origen de Mora"] == "Diciembre 2026"
    assert alta.valores["Estatus morosidad"] == "Vigente"
    assert alta.valores["Título"] == "00251" and alta.valores["Cliente"] == "RIGOBERTO"
    assert "Sucursal" not in alta.valores
    assert s.planear([], [_fila("00251")], HOY, con_sucursal=True).altas[0].valores["Sucursal"] == "Hermosillo"


def test_existente_solo_actualiza_deuda_y_no_toca_estado():
    pg = _pagina("p1", "00251", estado="Promesa de pago", origen="Octubre 2026", prioridad="Baja")
    plan = s.planear([pg], [_fila("00251", saldo=500.0)], HOY)
    (c,) = plan.actualizaciones
    assert c.valores["Saldo"] == 500.0 and c.antes["Saldo"] == 100.0
    assert c.valores["Prioridad"] == "Media"  # octubre -> diciembre = mes 3
    assert "Estado" not in c.valores and "Cliente" not in c.valores


def test_sin_cambios_no_se_escribe():
    plan = s.planear([_pagina("p1", "00251")], [_fila("00251")], HOY)
    assert plan.sin_cambio == 1 and not plan.actualizaciones


def test_expira_despues_del_mes_6():
    pg = _pagina("p1", "00251", origen="Junio 2026", prioridad="Alta")
    (c,) = s.planear([pg], [_fila("00251")], HOY).actualizaciones
    assert c.valores["Estatus morosidad"] == "Expirados"
    assert c.valores["Fecha de estatus morosidad"] == "2026-12-16"


def test_pagado_que_ya_no_viene_se_liquida_y_los_demas_no_se_tocan():
    pagado = _pagina("p1", "00001", estado="Pagado/Resuelto", saldo=250.0)
    ya_liquidado = _pagina("p3", "00003", estado="Pagado/Resuelto", morosidad="liquidado")
    pendiente = _pagina("p2", "00002", estado="Promesa de pago", origen="Octubre 2026")
    plan = s.planear([pagado, ya_liquidado, pendiente], [], HOY)
    assert not plan.eliminaciones and not plan.revisar
    (c,) = plan.actualizaciones
    assert c.page_id == "p1" and c.caso == "liquida" and c.saldo == 250.0
    assert c.valores == {"Estatus morosidad": "liquidado", "Fecha de estatus morosidad": "2026-12-16"}


def test_liquidado_que_vuelve_a_salir_regresa_a_vigente():
    pg = _pagina("p1", "00001", estado="Pagado/Resuelto", morosidad="liquidado")
    (c,) = s.planear([pg], [_fila("00001", saldo=80.0)], HOY).actualizaciones
    assert c.valores["Estatus morosidad"] == "Vigente" and c.valores["Estado"] == "Cliente"


def _fila_v(clave, vence):
    return s.FilaReporte(clave, "CLIENTE", 1, vence, 80.0, 10.0, 90.0, "Hermosillo")


def test_pagado_que_vuelve_con_deuda_nueva_reinicia_mes_de_origen():
    # En Notion vencía el 01/11; el reporte trae un documento que vence después: deuda nueva.
    pg = _pagina("p1", "00001", estado="Pagado/Resuelto", origen="Septiembre 2026", prioridad="Media")
    (c,) = s.planear([pg], [_fila_v("00001", date(2026, 12, 10))], HOY).actualizaciones
    assert c.caso == "volvio"
    assert c.valores["Mes de Origen de Mora"] == s.nombre_mes(HOY) and c.valores["Prioridad"] == "Baja"
    assert "Deuda nueva" in c.nota


def test_pagado_que_vuelve_con_la_misma_deuda_conserva_mes_de_origen():
    pg = _pagina("p1", "00001", estado="Pagado/Resuelto", origen="Septiembre 2026", prioridad="Baja")
    (c,) = s.planear([pg], [_fila_v("00001", date(2026, 11, 1))], HOY).actualizaciones
    assert "Mes de Origen de Mora" not in c.valores and c.valores["Prioridad"] != "Baja"
    assert "Misma deuda" in c.nota


def test_liquidado_sin_vencimiento_conserva_mes_de_origen():
    pg = _pagina("p1", "00001", morosidad="liquidado", origen="Octubre 2026")
    pg["properties"]["Vencimiento"]["date"] = None
    (c,) = s.planear([pg], [_fila_v("00001", date(2026, 12, 10))], HOY).actualizaciones
    assert c.caso == "volvio" and "Mes de Origen de Mora" not in c.valores
    assert c.valores["Estatus morosidad"] == "Vigente" and "Sin vencimiento en Notion" in c.nota


def _vacia(pid, cliente=""):
    return {"id": pid, "url": f"https://notion.so/{pid}", "created_time": "2026-09-22T18:00:00.000Z",
            "properties": {"Título": {"type": "title", "title": []},
                           "Cliente": {"type": "rich_text", "rich_text": [{"plain_text": cliente}] if cliente else []},
                           "Saldo": {"type": "number", "number": None},
                           "Estado": {"type": "status", "status": {"name": "Cliente"}},
                           "Antecedentes Juridicos ": {"type": "relation", "relation": []}}}


def test_paginas_vacias_se_eliminan_solo_si_tambien_el_cuerpo_esta_vacio():
    paginas = [_vacia("v1"), _vacia("v2"), _vacia("c1", cliente="ALGO")]
    assert s.candidatas_vacias(paginas) == ["v1", "v2"]
    plan = s.planear(paginas, [], HOY, con_cuerpo={"v2"})
    assert [c.page_id for c in plan.eliminaciones] == ["v1"]
    assert sorted(c.page_id for c in plan.revisar) == ["c1", "v2"]
    # Sin revisar el cuerpo no se borra nada
    assert not s.planear(paginas, [], HOY).eliminaciones


def test_pre_informe_suma_solo_saldo():
    pagado = _pagina("p1", "00001", estado="Pagado/Resuelto", saldo=1000.0)
    viejo = _pagina("p3", "00003", origen="Junio 2026")
    plan = s.planear([pagado, viejo], [_fila("00003"), _fila("00009", saldo=300.0), _fila("00010", saldo=50.5)], HOY)
    r = s.resumen(plan)
    assert (r.nuevos, r.monto_nuevos, r.liquidados, r.monto_liquidado, r.expiran) == (2, 350.5, 1, 1000.0, 1)


def test_no_viene_y_cumple_6_meses_solo_pasa_a_expirados():
    pg = _pagina("p1", "00002", estado="Promesa de pago", origen="Junio 2026", saldo=1.0)
    (c,) = s.planear([pg], [], HOY).actualizaciones
    assert c.valores == {"Estatus morosidad": "Expirados", "Fecha de estatus morosidad": "2026-12-16"}


def test_pagado_que_vuelve_a_salir_regresa_a_cliente():
    pg = _pagina("p1", "00001", estado="Pagado/Resuelto")
    plan = s.planear([pg], [_fila("00001", saldo=50.0)], HOY)
    assert not plan.eliminaciones
    assert plan.actualizaciones[0].valores["Estado"] == "Cliente"


def test_sin_mes_de_origen_usa_fecha_de_creacion():
    pg = _pagina("p1", "00251", origen=None, creado="2026-09-22T18:00:00.000Z", prioridad=None)
    (c,) = s.planear([pg], [_fila("00251")], HOY).actualizaciones
    assert c.valores["Mes de Origen de Mora"] == "Septiembre 2026"
    assert c.valores["Prioridad"] == "Media"  # septiembre -> diciembre = mes 4


def test_clave_repetida_en_notion_no_se_toca():
    plan = s.planear([_pagina("p1", "00251"), _pagina("p2", "00251")], [_fila("00251", saldo=9.0)], HOY)
    assert not plan.actualizaciones and plan.revisar[0].clave == "00251"


def test_leer_reporte(tmp_path):
    ruta = tmp_path / "reporte.xlsx"
    df = pd.DataFrame({
        "Clave": ["251", "251", "14170"], "Cliente": ["RIGO", "RIGO", "ANA"], "Documentos": [1, 2, 1],
        "F. Ven": pd.to_datetime(["2026-10-23", "2026-09-01", "2026-11-21"]),
        "Saldo": [100.0, 50.0, 10.0], "Interes": [1.0, 1.0, 0.5], "Saldo Total": [101.0, 51.0, 10.5],
        "Sucursal": ["Occidente", "Occidente", None], "Vendedor": ["X", "X", "Y"],
    })
    with pd.ExcelWriter(ruta) as w:
        pd.DataFrame({"a": [1]}).to_excel(w, sheet_name="Otra", index=False)
        df.to_excel(w, sheet_name="Vencidos", index=False)
    filas = {f.clave: f for f in s.leer_reporte(ruta)}
    assert set(filas) == {"00251", "14170"}
    r = filas["00251"]
    assert (r.documentos, r.saldo, r.saldo_total, r.vencimiento) == (3, 150.0, 152.0, date(2026, 9, 1))
    assert filas["14170"].sucursal == ""


def test_formato_notion():
    assert a_notion("select", "Baja") == {"select": {"name": "Baja"}}
    assert a_notion("status", "Cliente") == {"status": {"name": "Cliente"}}
    assert a_notion("date", None) == {"date": None}
    assert a_notion("title", "00251")["title"][0]["text"]["content"] == "00251"
    with pytest.raises(ValueError):
        a_notion("people", [])


def test_script_en_seco_no_escribe(tmp_path, monkeypatch):
    import scripts.carga_semanal as cs

    ruta = tmp_path / "r.xlsx"
    pd.DataFrame({"Clave": ["251", "7"], "Cliente": ["RIGO", "ANA"], "Documentos": [1, 1],
                  "F. Ven": pd.to_datetime(["2026-11-23", "2026-11-01"]), "Saldo": [5.0, 7.0],
                  "Interes": [0.5, 0.7], "Saldo Total": [5.5, 7.7], "Sucursal": ["Occidente", "Mérida"]}
                 ).to_excel(ruta, sheet_name="Vencidos", index=False)

    class Falso:
        escrituras = 0

        def __init__(self, token):
            pass

        def data_source(self, ds):
            return {"properties": {"Título": {}, "Cliente": {}}}

        def consultar(self, ds):
            return [_pagina("p1", "00251", saldo=1.0), _pagina("p2", "00009", estado="Pagado/Resuelto")]

        def _peticion(self, *a, **k):
            Falso.escrituras += 1

    monkeypatch.setattr(cs, "ClienteNotion", Falso)
    monkeypatch.setattr(cs, "leer", lambda clave: "ntn_prueba" if clave == "NOTION_TOKEN" else "")
    monkeypatch.setattr(cs, "SALIDA", tmp_path / "salida")
    assert cs.main([str(ruta), "--fecha", "2026-12-16"]) == 0
    assert Falso.escrituras == 0
    plan = pd.read_excel(tmp_path / "salida" / "plan_2026-12-16.xlsx")
    assert sorted(plan["Acción"]) == ["actualizar", "actualizar", "alta"]


def test_casos_y_aplicar():
    pagado = _pagina("p1", "00001", estado="Pagado/Resuelto")
    volvio = _pagina("p2", "00002", estado="Pagado/Resuelto", saldo=1.0)
    viejo = _pagina("p3", "00003", origen="Junio 2026", saldo=1.0)
    plan = s.planear([pagado, volvio, viejo, _pagina("p4", "")], [_fila("00002"), _fila("00003"), _fila("00009")], HOY)
    grupos = s.por_caso(plan)
    assert list(grupos) == ["nuevo", "volvio", "expira", "liquida", "sin_clave"]

    class Escritor:
        def __init__(self):
            self.hechos = []

        def crear(self, v):
            self.hechos.append(("crear", v["Título"]))

        def actualizar(self, pid, v):
            if pid == "p3":
                raise RuntimeError("falla")
            self.hechos.append(("actualizar", pid))

        def eliminar(self, pid):
            self.hechos.append(("eliminar", pid))

    e = Escritor()
    avance = []
    res = s.aplicar(plan, e, lambda i, n: avance.append((i, n)))
    assert e.hechos == [("crear", "00009"), ("actualizar", "p2"), ("actualizar", "p1")]
    assert [c.clave for c, err in res if err] == ["00003"]
    assert avance[-1] == (4, 4)


def test_vista_carga_solo_con_bandera(monkeypatch):
    from hub.ui import comun

    valores = {}
    monkeypatch.setattr(comun, "_secreto", lambda k: valores.get(k, ""))
    assert not comun.carga_semanal_activa()
    valores["CARGA_SEMANAL"] = "true"
    assert comun.carga_semanal_activa()
    valores.clear()
    valores["NOTION_TOKEN_ESCRITURA"] = "ntn_x"
    assert comun.carga_semanal_activa()


@pytest.mark.parametrize("valor", [True, "true", 1])
def test_bandera_sin_comillas_en_secrets(monkeypatch, valor):
    """CARGA_SEMANAL = true (sin comillas) llega como bool desde secrets.toml y debe contar."""
    from hub.ui import comun

    monkeypatch.delenv("CARGA_SEMANAL", raising=False)
    monkeypatch.delenv("NOTION_TOKEN_ESCRITURA", raising=False)
    monkeypatch.setattr(comun.st, "secrets", {"CARGA_SEMANAL": valor})
    assert comun.carga_semanal_activa()


def test_detalle_legible_un_cambio_por_renglon():
    c = s.Cambio("actualizar", "00251", "X", {"Interés": 265.6545, "Vencimiento": "2026-11-23", "Prioridad": "Media"},
                 {"Interés": 531.309, "Vencimiento": "2026-10-23", "Prioridad": None})
    assert s.detalle(c, sep="\n") == ("Interés: $531.31 → $265.65\nVencimiento: 23/10/2026 → 23/11/2026\n"
                                      "Prioridad: — → Media")
    assert s.formato("Saldo Total", 12760.0) == "$12,760.00"


def test_renglones_un_cambio_por_fila():
    c = s.Cambio("actualizar", "00251", "X", {"Saldo": 500.0, "Prioridad": "Media"}, {"Saldo": 100.0, "Prioridad": "Baja"})
    assert s.renglones(c) == [("Saldo", "$100.00", "$500.00"), ("Prioridad", "Baja", "Media")]
    alta = s.Cambio("alta", "1", "Y", {"Título": "00001", "Saldo": 5.0, "Vencimiento": None})
    assert s.renglones(alta, omitir=("Título",)) == [("Saldo", "—", "$5.00")]
