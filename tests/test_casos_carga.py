"""Casos límite de la carga semanal (Annatar, 24 dic 2026: «confirmar que se cubren todos los casos»).

Todo con datos simulados: un Notion falso en memoria (NotionFalso) que guarda las páginas en el
mismo formato que la API, para poder aplicar, interrumpir y volver a planear sobre lo que quedó.
"""

from datetime import date, datetime

import pandas as pd
import pytest
import requests

from hub.datos import registro as r
from hub.datos import semanal as s
from hub.datos.notion import ClienteNotion
from hub.datos.notion_escritura import a_notion

HOY = date(2026, 12, 16)
TIPOS = {"Título": "title", "Cliente": "rich_text", "Estado": "status", "Mes de Origen de Mora": "select",
         "Estatus morosidad": "select", "Prioridad": "select", "Saldo": "number", "Interés": "number",
         "Saldo Total": "number", "Documentos": "number", "Vencimiento": "date",
         "Fecha de estatus morosidad": "date"}


def _api(tipo, v):
    """Valor -> formato que REGRESA la API (con plain_text), para que el plan lo lea igual que en Notion."""
    if tipo in ("title", "rich_text"):
        return {"type": tipo, tipo: [{"plain_text": str(v)}] if v else []}
    return {"type": tipo, **a_notion(tipo, v)}


def pagina(pid, clave, **valores):
    base = {"Título": clave, "Cliente": "CLIENTE", "Estado": "Cliente", "Mes de Origen de Mora": "Diciembre 2026",
            "Estatus morosidad": "Vigente", "Prioridad": "Baja", "Saldo": 100.0, "Interés": 10.0,
            "Saldo Total": 110.0, "Documentos": 1, "Vencimiento": "2026-11-01", "Fecha de estatus morosidad": None}
    base.update(valores)
    return {"id": pid, "url": f"https://notion.so/{pid}", "created_time": "2026-12-01T16:00:00.000Z",
            "properties": {k: _api(TIPOS[k], v) for k, v in base.items()}}


def fila(clave, saldo=100.0, vence=date(2026, 11, 1), cliente="CLIENTE"):
    return s.FilaReporte(clave, cliente, 1, vence, saldo, 10.0, saldo + 10, "Hermosillo")


class NotionFalso:
    """Escritor de Notion en memoria. `falla_en`: número de operación (1, 2, …) que truena;
    `cortar_en`: a partir de esa operación todo truena (como un token revocado o sin internet)."""

    def __init__(self, paginas=(), falla_en=(), cortar_en=None, esquema=TIPOS):
        self.paginas = {p["id"]: p for p in paginas}
        self.ops, self.falla_en, self.cortar_en, self.esquema = 0, set(falla_en), cortar_en, esquema

    def tiene(self, nombre):
        return nombre in self.esquema

    def _op(self):
        self.ops += 1
        if self.ops in self.falla_en or (self.cortar_en and self.ops >= self.cortar_en):
            raise RuntimeError(f"falla simulada en la operación {self.ops}")

    def crear(self, valores):
        self._op()
        pid = f"nueva{self.ops}"
        self.paginas[pid] = {"id": pid, "url": f"https://notion.so/{pid}", "created_time": "2026-12-16T18:00:00.000Z",
                             "properties": {k: _api(self.esquema[k], v) for k, v in valores.items()}}
        return {"id": pid}

    def actualizar(self, page_id, valores):
        self._op()
        self.paginas[page_id]["properties"].update({k: _api(self.esquema[k], v) for k, v in valores.items()})

    def eliminar(self, page_id):
        self._op()
        del self.paginas[page_id]

    def lista(self):
        return list(self.paginas.values())


def _excel(tmp_path, filas, hoja="Vencidos", arriba=()):
    ruta = tmp_path / "reporte.xlsx"
    columnas = ["Clave", "Cliente", "Documentos", "F. Ven", "Saldo", "Interes", "Saldo Total", "Sucursal", "Vendedor"]
    with pd.ExcelWriter(ruta) as w:
        pd.DataFrame([list(a) + [None] * (len(columnas) - len(a)) for a in arriba] + [columnas] + filas
                     ).to_excel(w, sheet_name=hoja, index=False, header=False)
    return ruta


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------


def test_excel_titulos_arriba_totales_y_claves_con_letras(tmp_path):
    ruta = _excel(tmp_path, [
        [251, "RIGO", 1, date(2026, 11, 23), 5.0, 0.5, 5.5, "Hermosillo", "X"],
        ["Total", None, None, None, 5.0, 0.5, 5.5, None, None],
        ["ABC1", "RARO", 1, date(2026, 11, 23), 1.0, 0, 1, None, None],
        [None, None, None, None, None, None, None, None, None],
    ], arriba=[("Reporte de antigüedad de saldos",), ("Corte 14/12/2026",)])
    filas, avisos = s.leer_reporte_con_avisos(ruta)
    assert [f.clave for f in filas] == ["00251"]
    assert any("Total" in a and "ABC1" in a for a in avisos)


def test_excel_montos_y_fechas_como_texto_o_numero_de_serie(tmp_path):
    ruta = _excel(tmp_path, [
        ["251", "A", "2", "24/11/2026", "$1,234.50", "$10.00", "", "Hermosillo", ""],
        ["252", "B", 1, "2026-11-01", "(50.00)", 0, 0, "", ""],
        ["253", "C", 1, 46350, 7, 0, 7, "", ""],  # 46350 = 24/11/2026 en Excel
    ])
    filas = {f.clave: f for f in s.leer_reporte(ruta)}
    a, b, c = filas["00251"], filas["00252"], filas["00253"]
    assert (a.saldo, a.interes, a.saldo_total, a.documentos) == (1234.5, 10.0, 1244.5, 2)
    assert a.vencimiento == date(2026, 11, 24)
    assert b.vencimiento == date(2026, 11, 1) and b.saldo == -50.0  # ISO no se lee al revés
    assert c.vencimiento == date(2026, 11, 24)


def test_excel_saldo_vacio_y_fecha_mala_avisan(tmp_path):
    ruta = _excel(tmp_path, [["251", "A", 1, "no sé", None, 0, 0, "", ""]])
    filas, avisos = s.leer_reporte_con_avisos(ruta)
    assert filas[0].saldo == 0.0 and filas[0].vencimiento is None
    assert any("sin saldo" in a for a in avisos) and any("sin fecha" in a for a in avisos)


def test_excel_claves_repetidas_se_juntan_y_avisan(tmp_path):
    ruta = _excel(tmp_path, [["251", "A", 1, date(2026, 11, 20), 10, 1, 11, "", ""],
                             [251.0, "A", 2, date(2026, 10, 5), 5, 0, 5, "", ""]])
    filas, avisos = s.leer_reporte_con_avisos(ruta)
    (f,) = filas
    assert (f.saldo, f.documentos, f.vencimiento) == (15.0, 3, date(2026, 10, 5))
    assert any("varias filas" in a for a in avisos)


def test_excel_otra_hoja_o_sin_columnas(tmp_path):
    ruta = _excel(tmp_path, [["251", "A", 1, date(2026, 11, 20), 10, 1, 11, "", ""]], hoja="Hoja1")
    filas, avisos = s.leer_reporte_con_avisos(ruta)
    assert len(filas) == 1 and any("no tiene hoja «Vencidos»" in a for a in avisos)

    sin_clave = tmp_path / "x.xlsx"
    pd.DataFrame({"Cliente": ["A"], "Saldo": [1]}).to_excel(sin_clave, sheet_name="Vencidos", index=False)
    with pytest.raises(ValueError, match="Clave"):
        s.leer_reporte(sin_clave)

    sin_saldo = tmp_path / "y.xlsx"
    pd.DataFrame({"Clave": ["1"], "Cliente": ["A"]}).to_excel(sin_saldo, sheet_name="Vencidos", index=False)
    with pytest.raises(ValueError, match="saldo"):
        s.leer_reporte(sin_saldo)


def test_excel_vacio_no_trae_clientes(tmp_path):
    assert s.leer_reporte(_excel(tmp_path, [])) == []


# ---------------------------------------------------------------------------
# Reglas y fechas
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("origen, prioridad, morosidad", [
    ("Diciembre 2026", "Baja", "Vigente"),    # mes 1
    ("Noviembre 2026", "Baja", "Vigente"),    # mes 2
    ("Octubre 2026", "Media", "Vigente"),     # mes 3
    ("Septiembre 2026", "Media", "Vigente"),  # mes 4
    ("Agosto 2026", "Alta", "Vigente"),       # mes 5
    ("Julio 2026", "Alta", "Vigente"),        # mes 6: todavía vigente
    ("Junio 2026", "Alta", "Expirados"),      # mes 7: expira
    ("Enero 2026", "Alta", "Expirados"),
])
def test_limites_de_meses(origen, prioridad, morosidad):
    pg = pagina("p1", "00001", **{"Mes de Origen de Mora": origen, "Prioridad": None, "Estatus morosidad": "Vigente"})
    plan = s.planear([pg], [fila("00001")], HOY)
    (c,) = plan.actualizaciones
    assert c.valores["Prioridad"] == prioridad
    assert c.valores.get("Estatus morosidad", "Vigente") == morosidad


def test_cambio_de_anio():
    # Origen diciembre 2026, carga en enero 2027: mes 2 (Baja); en marzo 2027: mes 4 (Media); junio 2027: mes 7.
    pg = pagina("p1", "00001", **{"Prioridad": None})
    assert s.planear([pg], [fila("00001")], date(2027, 1, 4)).actualizaciones[0].valores["Prioridad"] == "Baja"
    assert s.planear([pg], [fila("00001")], date(2027, 3, 1)).actualizaciones[0].valores["Prioridad"] == "Media"
    c = s.planear([pg], [fila("00001")], date(2027, 6, 7)).actualizaciones[0]
    assert c.valores["Estatus morosidad"] == "Expirados"
    # Alta en enero 2027: Mes de Origen «Enero 2027»
    (alta,) = s.planear([], [fila("00002")], date(2027, 1, 4)).altas
    assert alta.valores["Mes de Origen de Mora"] == "Enero 2027"


def test_sin_mes_de_origen_usa_fecha_de_creacion_y_lo_escribe():
    pg = pagina("p1", "00001", **{"Mes de Origen de Mora": None})
    (c,) = s.planear([pg], [fila("00001", saldo=200.0)], HOY).actualizaciones
    assert c.valores["Mes de Origen de Mora"] == "Diciembre 2026"


def test_expirado_que_vuelve_dentro_de_6_meses_regresa_a_vigente():
    pg = pagina("p1", "00001", **{"Estatus morosidad": "Expirados", "Mes de Origen de Mora": "Octubre 2026"})
    (c,) = s.planear([pg], [fila("00001")], HOY).actualizaciones
    assert c.valores["Estatus morosidad"] == "Vigente" and c.valores["Prioridad"] == "Media"


def test_vigente_que_no_viene_no_se_toca_hasta_el_mes_7():
    joven = pagina("p1", "00001", **{"Mes de Origen de Mora": "Julio 2026"})
    viejo = pagina("p2", "00002", **{"Mes de Origen de Mora": "Junio 2026"})
    plan = s.planear([joven, viejo], [], HOY)
    (c,) = plan.actualizaciones
    assert c.page_id == "p2" and c.valores["Estatus morosidad"] == "Expirados" and set(c.valores) == {
        "Estatus morosidad", "Fecha de estatus morosidad"}


def test_estado_de_cobranza_no_se_toca():
    pg = pagina("p1", "00001", Estado="Promesa de pago")
    (c,) = s.planear([pg], [fila("00001", saldo=999.0)], HOY).actualizaciones
    assert "Estado" not in c.valores


def test_liquidado_no_se_cuenta_dos_veces():
    pagado = pagina("p1", "00001", Estado="Pagado/Resuelto", Saldo=500.0)
    plan = s.planear([pagado], [], HOY)
    assert s.resumen(plan).monto_liquidado == 500.0
    ya = pagina("p1", "00001", Estado="Pagado/Resuelto", Saldo=500.0, **{"Estatus morosidad": "liquidado"})
    assert s.resumen(s.planear([ya], [], HOY)).monto_liquidado == 0


def test_pagado_que_vuelve_con_varios_documentos_mezclados_conserva_origen():
    # El reporte junta un documento viejo (01/11) y uno nuevo (10/12): el más antiguo no es posterior -> misma deuda.
    pg = pagina("p1", "00001", Estado="Pagado/Resuelto", **{"Mes de Origen de Mora": "Octubre 2026"})
    (c,) = s.planear([pg], [fila("00001", vence=date(2026, 11, 1))], HOY).actualizaciones
    assert "Mes de Origen de Mora" not in c.valores and "Misma deuda" in c.nota


def test_clave_repetida_en_notion_no_se_toca():
    plan = s.planear([pagina("p1", "00001"), pagina("p2", "00001")], [fila("00001", saldo=5.0)], HOY)
    assert not plan.actualizaciones and not plan.altas and plan.revisar[0].caso == "repetida"


def test_reporte_incompleto_avisa():
    paginas = [pagina(f"p{i}", f"{i:05d}") for i in range(1, 31)]
    plan = s.planear(paginas, [fila("00001")], HOY)
    assert plan.avisos and plan.avisos[0][0] == "error"
    completo = s.planear(paginas, [fila(f"{i:05d}") for i in range(1, 31)], HOY)
    assert not completo.avisos


# ---------------------------------------------------------------------------
# Registro: semanas repetidas, saltadas, cambio de año, archivo equivocado
# ---------------------------------------------------------------------------


def _carga(fecha, semana, completa=True):
    return r.Carga(fecha_carga=fecha, semana=semana, archivo=f"SEM {semana}.xlsx",
                   aplicada=f"{fecha}T10:00-06:00", completa=completa)


def test_registro_cambio_de_anio_y_repeticion():
    cargas = [_carga("2026-12-28", 52)]  # lunes 28 dic 2026 es semana ISO 53; el reporte dice 52
    assert r.aviso(cargas, date(2027, 1, 4), 1) is None  # semana 1 de 2027: en orden
    nivel, texto = r.aviso(cargas + [_carga("2027-01-04", 1)], date(2027, 1, 5), 1)
    assert nivel == "error" and "ya se aplicó" in texto  # repetir la semana 1 aunque cambió el año


def test_registro_semana_del_archivo_no_cuadra_con_la_fecha():
    nivel, texto = r.aviso([_carga("2026-12-14", 50)], date(2026, 12, 21), 47)
    assert nivel == "warning" and "dice semana 47" in texto


def test_registro_reporte_viejo():
    nivel, texto = r.aviso([_carga("2026-12-21", 51)], date(2026, 12, 14), 50)
    assert nivel == "warning" and "posterior" in texto


def test_registro_carga_incompleta_se_puede_terminar():
    nivel, texto = r.aviso([_carga("2026-12-21", 51, completa=False)], date(2026, 12, 21), 51)
    assert nivel == "warning" and "a medias" in texto


# ---------------------------------------------------------------------------
# Aplicar: errores, propiedad renombrada, interrupción y reaplicar
# ---------------------------------------------------------------------------


def _escenario():
    paginas = [pagina("p1", "00001", Saldo=100.0),
               pagina("p2", "00002", Estado="Pagado/Resuelto", Saldo=300.0),
               pagina("p3", "00003", Estado="Pagado/Resuelto", Saldo=200.0)]
    reporte = [fila("00001", saldo=150.0)] + [fila(f"{i:05d}", saldo=10.0) for i in range(10, 30)]
    return paginas, reporte


def test_propiedad_renombrada_no_escribe_nada():
    paginas, reporte = _escenario()
    esquema = {k: v for k, v in TIPOS.items() if k != "Saldo Total"}
    notion = NotionFalso(paginas, esquema=esquema)
    with pytest.raises(ValueError, match="Saldo Total"):
        s.aplicar(s.planear(notion.lista(), reporte, HOY), notion)
    assert notion.ops == 0


def test_token_sin_permiso_se_detiene_y_no_sigue_intentando():
    paginas, reporte = _escenario()
    notion = NotionFalso(paginas, cortar_en=1)
    detalle = s.aplicar(s.planear(notion.lista(), reporte, HOY), notion)
    assert notion.ops == s.MAX_ERRORES_SEGUIDOS
    assert all(e for _, e in detalle) and "No se intentó" in detalle[-1][1]


def test_un_error_suelto_no_detiene_los_demas():
    paginas, reporte = _escenario()
    notion = NotionFalso(paginas, falla_en={3})
    detalle = s.aplicar(s.planear(notion.lista(), reporte, HOY), notion)
    assert sum(1 for _, e in detalle if e) == 1 and len(detalle) == notion.ops


def test_interrumpida_y_reaplicada_no_duplica_clientes_ni_montos(tmp_path):
    paginas, reporte = _escenario()
    notion = NotionFalso(paginas, cortar_en=12)  # se cae a la mitad (p. ej. se fue el internet)
    reg = r.RegistroArchivo(tmp_path / "registro.json")
    reg.cargas = reg.leer()
    plan1 = s.planear(notion.lista(), reporte, HOY)
    assert s.resumen(plan1).monto_liquidado == 500.0
    anotador = r.Anotador(reg, HOY, "SEM 51.xlsx", datetime(2026, 12, 16, 10, 0, tzinfo=r.MX))
    anotador.empezar()
    detalle1 = s.aplicar(plan1, notion, punto=anotador.avance, cada=5)
    anotador.terminar(detalle1)
    primera = reg.leer()
    assert len(primera) == 1 and not primera[0].completa  # quedó «(incompleta)», con lo que sí se hizo

    # Vuelve el internet: se lee otra vez Notion y se aplica lo que faltó.
    notion.cortar_en = None
    plan2 = s.planear(notion.lista(), reporte, HOY)
    nivel, _ = r.aviso(reg.leer(), HOY, 51)
    assert nivel == "warning"  # «quedó a medias»: no bloquea
    anotador2 = r.Anotador(reg, HOY, "SEM 51.xlsx")
    anotador2.empezar()
    detalle2 = s.aplicar(plan2, notion, punto=anotador2.avance)
    anotador2.terminar(detalle2)

    claves = [p["properties"]["Título"]["title"][0]["plain_text"] for p in notion.lista()]
    assert len(claves) == len(set(claves)) == 23  # 3 de antes + 20 nuevos, sin duplicados
    cargas = reg.leer()
    assert sum(c.nuevos for c in cargas) == 20
    assert sum(c.monto_liquidado for c in cargas) == 500.0  # cada liquidado se contó una sola vez
    assert cargas[-1].completa
    # Una tercera vez ya no hay nada que hacer y el registro avisa que se repetiría.
    plan3 = s.planear(notion.lista(), reporte, HOY)
    assert not (plan3.altas or plan3.actualizaciones or plan3.eliminaciones)
    assert r.aviso(cargas, HOY, 51)[0] == "error"


def test_registro_que_falla_no_detiene_la_carga(tmp_path):
    class RegistroRoto:
        lugar, cargas = "notion", []

        def agregar(self, carga):
            raise RuntimeError("sin permiso en la base del registro")

    paginas, reporte = _escenario()
    notion = NotionFalso(paginas)
    anotador = r.Anotador(RegistroRoto(), HOY, "SEM 51.xlsx")
    anotador.empezar()
    detalle = s.aplicar(s.planear(notion.lista(), reporte, HOY), notion, punto=anotador.avance)
    anotador.terminar(detalle)
    assert not any(e for _, e in detalle) and anotador.error


# ---------------------------------------------------------------------------
# Peticiones a Notion: límite de peticiones y caídas sin duplicar
# ---------------------------------------------------------------------------


class _Resp:
    def __init__(self, codigo, cuerpo=None):
        self.status_code, self._cuerpo, self.headers = codigo, cuerpo or {}, {"Retry-After": "0"}

    def json(self):
        return self._cuerpo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def _cliente(respuestas, monkeypatch):
    c = ClienteNotion("ntn_prueba")
    llamadas = []

    def request(metodo, url, **kw):
        llamadas.append(metodo)
        x = respuestas.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    monkeypatch.setattr(c._s, "request", request)
    monkeypatch.setattr("hub.datos.notion.time.sleep", lambda s: None)
    return c, llamadas


def test_limite_de_peticiones_se_reintenta(monkeypatch):
    c, llamadas = _cliente([_Resp(429), _Resp(429), _Resp(200, {"ok": 1})], monkeypatch)
    assert c._peticion("POST", "/pages", seguro_repetir=False) == {"ok": 1} and len(llamadas) == 3


def test_crear_no_se_reintenta_si_notion_pudo_haberlo_hecho(monkeypatch):
    c, llamadas = _cliente([_Resp(502), _Resp(200)], monkeypatch)
    with pytest.raises(requests.HTTPError):
        c._peticion("POST", "/pages", seguro_repetir=False)
    assert len(llamadas) == 1
    c, llamadas = _cliente([requests.ConnectionError("se cayó"), _Resp(200)], monkeypatch)
    with pytest.raises(requests.ConnectionError):
        c._peticion("POST", "/pages", seguro_repetir=False)


def test_actualizar_si_se_reintenta_tras_caida(monkeypatch):
    c, llamadas = _cliente([requests.Timeout("lento"), _Resp(503), _Resp(200, {"id": "x"})], monkeypatch)
    assert c._peticion("PATCH", "/pages/x") == {"id": "x"} and len(llamadas) == 3
