from datetime import date, datetime

from hub.datos import informe_pdf as ip
from hub.datos import semanal as s


def _plan():
    plan = s.Plan(fecha=date(2026, 12, 28))
    plan.altas.append(s.Cambio("alta", "00001", "ÑANDÚ — SA", {"Título": "00001", "Saldo": 100.0},
                               caso="nuevo", saldo=100.0))
    plan.actualizaciones.append(s.Cambio("actualizar", "00002", "B", {"Estatus morosidad": "liquidado"},
                                         {"Estatus morosidad": "Vigente"}, "p2", caso="liquida", saldo=50.0))
    return plan


def test_pre_informe_y_aplicado_generan_pdf():
    plan = _plan()
    pre = ip.generar(ip.Datos(plan, "SEM 52.xlsx", 2, date(2026, 12, 28), ("warning", "Se saltaron semanas → ojo")))
    assert pre.startswith(b"%PDF") and len(pre) > 1000
    errores = {ip._llave(plan.actualizaciones[0]): "falló"}
    post = ip.generar(ip.Datos(plan, "SEM 52.xlsx", 2, date(2026, 12, 28), aplicada=datetime(2026, 12, 28, 10, 0),
                               errores=errores, registro="Anotada en el registro."))
    assert post.startswith(b"%PDF")


def test_texto_latin1():
    assert ip._t("A — B → C ✓") == "A - B -> C "
