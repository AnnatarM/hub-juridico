from datetime import date, datetime

from hub.datos import registro as r
from hub.datos import semanal as s


def _carga(fecha, semana=None, **kw):
    return r.Carga(fecha_carga=fecha, semana=semana, archivo=f"SEM {semana}.xlsx", aplicada=f"{fecha}T10:00-06:00", **kw)


def test_semana_de():
    assert r.semana_de("Reporte_AntigSaldos_CxC SEM 52-vencidos-limpio.xlsx") == 52
    assert r.semana_de("Reporte_AntigSaldos_CxC_SEM_7.xlsx") == 7
    assert r.semana_de("reporte.xlsx") is None


def test_aviso():
    assert r.aviso([], date(2026, 12, 28), 52)[0] == "info"
    cargas = [_carga("2026-12-21", 51)]
    assert r.aviso(cargas, date(2026, 12, 28), 52) is None  # una semana después: en orden
    nivel, texto = r.aviso(cargas, date(2026, 12, 22), 51)
    assert nivel == "error" and "ya se aplicó" in texto  # la misma semana otra vez
    nivel, texto = r.aviso(cargas, date(2027, 1, 11), 2)
    assert nivel == "warning" and "3 semanas" in texto  # se saltaron semanas


def test_registro_archivo(tmp_path):
    reg = r.RegistroArchivo(tmp_path / "registro.json")
    assert reg.leer() == []
    reg.agregar(_carga("2026-12-21", 51, nuevos=3, monto_nuevos=10.5))
    reg.agregar(_carga("2026-12-28", 52))
    leidas = reg.leer()
    assert [c.semana for c in leidas] == [51, 52] and leidas[0].monto_nuevos == 10.5


def test_carga_de_cuenta_solo_lo_hecho():
    detalle = [
        (s.Cambio("alta", "1", "A", {}, caso="nuevo", saldo=100.0), None),
        (s.Cambio("alta", "2", "B", {}, caso="nuevo", saldo=50.0), "falló"),
        (s.Cambio("actualizar", "3", "C", {}, caso="liquida", saldo=30.0), None),
        (s.Cambio("actualizar", "4", "D", {}, caso="expira"), None),
        (s.Cambio("eliminar", "", "", caso="vacia"), None),
    ]
    c = r.carga_de(detalle, date(2026, 12, 28), "Reporte SEM 52.xlsx", datetime(2026, 12, 28, 9, 30, tzinfo=r.MX))
    assert (c.nuevos, c.monto_nuevos, c.liquidados, c.monto_liquidado) == (1, 100.0, 1, 30.0)
    assert (c.expiran, c.eliminados, c.errores, c.semana) == (1, 1, 1, 52)
    assert c.aplicada == "2026-12-28T09:30-06:00" and c.nombre() == "SEM 52 · 28/12/2026"


class _Notion:
    def __init__(self, paginas=None, falla=None):
        self.paginas, self.falla, self.creadas = paginas or [], falla, []

    def consultar(self, ds):
        if self.falla:
            raise self.falla
        return self.paginas

    def crear(self, valores):
        self.creadas.append(valores)


def test_registro_notion_lee_y_agrega():
    pagina = {"properties": {
        "Carga": {"type": "title", "title": [{"plain_text": "SEM 51 · 21/12/2026"}]},
        "Fecha de carga": {"type": "date", "date": {"start": "2026-12-21"}},
        "Semana": {"type": "number", "number": 51},
        "Aplicada": {"type": "date", "date": {"start": "2026-12-21T10:00:00.000-06:00"}},
        "Monto liquidado": {"type": "number", "number": 1234.5},
        "Liquidados": {"type": "number", "number": 4},
    }}
    reg, problema = r.abrir(_Notion([pagina, {"properties": {}}]), "ds")
    assert problema is None and reg.lugar == "notion"
    [c] = reg.cargas
    assert (c.semana, c.liquidados, c.monto_liquidado, c.nuevos) == (51, 4, 1234.5, 0)

    escritor = _Notion()
    reg.escritor = escritor
    reg.agregar(_carga("2026-12-28", 52, nuevos=2))
    [v] = escritor.creadas
    assert v["Carga"] == "SEM 52 · 28/12/2026" and v["Nuevos"] == 2 and v["Fecha de carga"] == "2026-12-28"


def test_abrir_sin_acceso_usa_archivo(monkeypatch, tmp_path):
    monkeypatch.setattr(r, "ARCHIVO", tmp_path / "registro.json")
    monkeypatch.setattr(r.RegistroArchivo.__init__, "__defaults__", (tmp_path / "registro.json",))
    reg, problema = r.abrir(_Notion(falla=RuntimeError("404")), "ds")
    assert reg.lugar == "archivo" and "integraciones" in problema and reg.cargas == []
