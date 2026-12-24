"""Resumen en PDF de la carga semanal: pre-informe y todos los cambios por caso.

Sale antes de aplicar («Pre-informe: todavía no se escribió nada») o después, con el resultado de
cada cambio («Informe de carga aplicada»). Sin Streamlit: lo usa la pestaña «Carga semanal».
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from . import semanal

LOGO = Path(__file__).resolve().parents[2] / "assets" / "logo.png"
TINTA, GRIS, TENUE = (33, 37, 41), (108, 117, 125), (241, 243, 245)
AZUL, ROJO, NARANJA = (29, 78, 216), (185, 28, 28), (180, 83, 9)
_CAMBIOS = {"—": "-", "–": "-", "→": "->", "…": "...", "✓": "", "✗": "", "“": '"', "”": '"', "’": "'"}


def _t(texto) -> str:
    """Texto para las fuentes base del PDF (latin-1): cambia los pocos signos que no caben."""
    texto = "" if texto is None else str(texto)
    for a, b in _CAMBIOS.items():
        texto = texto.replace(a, b)
    return texto.encode("latin-1", "replace").decode("latin-1")


@dataclass
class Datos:
    plan: semanal.Plan
    archivo: str
    clientes_reporte: int
    fecha: date
    aviso: tuple[str, str] | None = None  # (nivel, texto) del registro de cargas
    aplicada: datetime | None = None  # si ya se aplicó
    errores: dict | None = None  # (accion, clave, page_id) -> error, solo si se aplicó
    registro: str | None = None  # cómo quedó anotada en el registro (o el error)
    otros: list | None = None  # más avisos (nivel, texto): del reporte y del plan


class _PDF(FPDF):
    titulo = ""

    def header(self):
        if LOGO.exists():
            self.image(str(LOGO), x=self.l_margin, y=8, h=7)
        self.set_font("helvetica", "B", 10)
        self.set_text_color(*GRIS)
        self.cell(0, 7, _t(self.titulo), align="R")
        self.ln(11)

    def footer(self):
        self.set_y(-12)
        self.set_font("helvetica", "", 8)
        self.set_text_color(*GRIS)
        self.cell(0, 5, _t(f"HUB Jurídico · DESEGO · Uso interno · Página {self.page_no()} de {{nb}}"), align="C")


def _llave(c: semanal.Cambio) -> tuple:
    return (c.accion, c.clave, c.page_id)


def generar(d: Datos) -> bytes:
    aplicado = d.aplicada is not None
    errores = d.errores or {}
    pdf = _PDF(orientation="L", format="A4")
    pdf.titulo = "Informe de carga aplicada" if aplicado else "Pre-informe de carga semanal (sin aplicar)"
    pdf.set_title(pdf.titulo)
    pdf.set_author("HUB Jurídico - DESEGO")
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    ancho = pdf.epw

    # Encabezado
    pdf.set_text_color(*TINTA)
    pdf.set_font("helvetica", "B", 18)
    pdf.cell(0, 10, _t("Carga semanal · " + ("Informe de lo que se hizo" if aplicado else "Pre-informe")),
             new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", "", 10)
    pdf.set_text_color(*GRIS)
    lineas = [f"Archivo: {d.archivo}",
              f"{d.clientes_reporte:,} clientes en el reporte · fecha de carga {d.fecha:%d/%m/%Y}"]
    if aplicado:
        lineas.append(f"Aplicada en Notion el {d.aplicada:%d/%m/%Y a las %H:%M}")
    lineas.append(f"Generado el {datetime.now():%d/%m/%Y %H:%M}")
    for linea in lineas:
        pdf.cell(0, 5, _t(linea), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    # Estado (qué es este documento)
    if aplicado:
        hechos = sum(1 for c in d.plan.todos() if c.accion != "revisar" and not errores.get(_llave(c)))
        fallas = sum(1 for e in errores.values() if e)
        _caja(pdf, f"Carga aplicada: {hechos:,} cambios escritos en Notion"
                   + (f", {fallas:,} con error (en el detalle dice cuáles)." if fallas else "."),
              NARANJA if fallas else AZUL)
        if d.registro:
            _caja(pdf, d.registro, GRIS)
    else:
        _caja(pdf, "Pre-informe: todavía no se escribió nada en Notion. Los números son lo que se haría al aplicar.",
              AZUL)
    for nivel, texto in ([d.aviso] if d.aviso else []) + list(d.otros or []):
        _caja(pdf, texto, ROJO if nivel == "error" else NARANJA if nivel == "warning" else GRIS)

    # Montos y conteos
    r = semanal.resumen(d.plan)
    grupos = semanal.por_caso(d.plan)
    pdf.ln(1)
    _subtitulo(pdf, "Resumen (montos sobre el Saldo, sin interés)")
    mitad = ancho / 2
    montos = (("Ingresado (liquidados)", r.monto_liquidado, r.liquidados),
              ("Saldo de clientes nuevos", r.monto_nuevos, r.nuevos))
    pdf.set_font("helvetica", "B", 16)
    pdf.set_text_color(*TINTA)
    for _, monto, _ in montos:
        pdf.cell(mitad, 8, _t(f"${monto:,.2f}"))
    pdf.ln(8)
    pdf.set_font("helvetica", "", 9)
    pdf.set_text_color(*GRIS)
    for etiqueta, _, n in montos:
        pdf.cell(mitad, 4, _t(f"{etiqueta} · {n:,} clientes"))
    pdf.ln(7)
    no_se_tocan = len(grupos.get("sin_clave", [])) + len(grupos.get("repetida", []))
    conteos = [("Nuevos", r.nuevos), ("Se liquidan", r.liquidados), ("Pasan a Expirados", r.expiran),
               ("Se actualizan", r.actualizados), ("Sin cambio", d.plan.sin_cambio),
               ("Vacías a eliminar", r.vacias), ("No se tocan", no_se_tocan)]
    pdf.set_text_color(*TINTA)
    pdf.set_font("helvetica", "", 9)
    with pdf.table(col_widths=(1,) * len(conteos), text_align="CENTER", line_height=5.5,
                   headings_style=FontFace(emphasis="BOLD", fill_color=TENUE), borders_layout="HORIZONTAL_LINES") as t:
        t.row([_t(n) for n, _ in conteos])
        t.row([f"{v:,}" for _, v in conteos])
    pdf.ln(3)

    # Detalle por caso
    for caso, cambios in grupos.items():
        titulo, regla = semanal.CASOS.get(caso, (caso, ""))
        con_error = sum(1 for c in cambios if errores.get(_llave(c)))
        _subtitulo(pdf, f"{titulo} · {len(cambios):,}" + (f" · {con_error} con error" if con_error else ""))
        pdf.set_font("helvetica", "I", 8.5)
        pdf.set_text_color(*GRIS)
        pdf.multi_cell(0, 4, _t(regla), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
        _tabla(pdf, cambios, errores if aplicado else None)
        pdf.ln(3)

    salida = pdf.output()
    return bytes(salida)


def _caja(pdf: FPDF, texto: str, color: tuple) -> None:
    pdf.set_draw_color(*color)
    pdf.set_text_color(*color)
    pdf.set_font("helvetica", "B", 9.5)
    pdf.set_line_width(0.4)
    pdf.multi_cell(0, 5.5, _t(texto), border="L", padding=(1.5, 3), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1.5)
    pdf.set_line_width(0.2)


def _subtitulo(pdf: FPDF, texto: str) -> None:
    if pdf.will_page_break(20):
        pdf.add_page()
    pdf.set_font("helvetica", "B", 12)
    pdf.set_text_color(*TINTA)
    pdf.cell(0, 7, _t(texto), new_x="LMARGIN", new_y="NEXT")


def _tabla(pdf: FPDF, cambios: list[semanal.Cambio], errores: dict | None) -> None:
    columnas = (["Resultado"] if errores is not None else []) + ["Clave", "Cliente", "Campo", "Antes", "Ahora", "Nota"]
    anchos = ([24] if errores is not None else []) + [16, 52, 38, 34, 34]
    anchos.append(pdf.epw - sum(anchos))  # la nota ocupa el resto
    pdf.set_font("helvetica", "", 8)
    pdf.set_text_color(*TINTA)
    pdf.set_draw_color(222, 226, 230)
    omitir = (semanal.P["clave"], semanal.P["cliente"])
    with pdf.table(col_widths=anchos, width=sum(anchos), align="LEFT", line_height=4.2, text_align="LEFT",
                   headings_style=FontFace(emphasis="BOLD", fill_color=TENUE), borders_layout="HORIZONTAL_LINES",
                   repeat_headings=1) as t:
        t.row([_t(c) for c in columnas])
        for c in cambios:
            renglones = semanal.renglones(c, omitir=omitir) or [("", "", "")]
            for i, (campo, antes, ahora) in enumerate(renglones):
                primero = i == 0
                fila = []
                if errores is not None:
                    error = errores.get(_llave(c))
                    fila.append(("Error: " + error if error else "No se toca" if c.accion == "revisar" else "Hecho")
                                if primero else "")
                fila += [c.clave if primero else "", c.cliente if primero else "", campo, antes, ahora,
                         c.nota if primero else ""]
                t.row([_t(v) for v in fila])
