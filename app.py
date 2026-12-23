"""HUB Jurídico — DESEGO.

Consulta de solo lectura para sucursales: ¿el cliente tiene adeudo en cobranza vigente o un caso
en Jurídico? Une las bases de Notion «Estatus Clientes Cobranza» y «Clientes Mayores > 6 Meses».

Ejecutar:  streamlit run app.py
"""

import streamlit as st

from hub.ui.comun import (
    barra_superior,
    carga_semanal_activa,
    cerrar_por_inactividad,
    estilos,
    novedades,
    pie,
)

st.set_page_config(page_title="HUB Jurídico DESEGO", page_icon=":material/gavel:", layout="wide")
estilos()
cerrar_por_inactividad()  # pestaña sin uso → se sale de la página y Cloud Run deja de facturar

vistas = [st.Page("paginas/consulta.py", title="Consulta de clientes", icon=":material/search:", default=True)]
if carga_semanal_activa():  # solo en la computadora de quien hace la carga (ver comun.carga_semanal_activa)
    vistas.append(st.Page("paginas/carga_semanal.py", title="Carga semanal", icon=":material/upload_file:",
                          url_path="carga-semanal"))
paginas = st.navigation(vistas, position="hidden")
barra_superior(paginas.title, vistas, paginas)
pie()  # se dibuja antes que la vista (CSS lo manda al final): así sale aunque la vista termine con st.stop()
novedades()  # ventana con lo nuevo, la primera vez que se entra después de un despliegue
paginas.run()
