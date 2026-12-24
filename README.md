# HUB Jurídico — DESEGO

Consulta de **solo lectura** para las sucursales (piloto: Hermosillo). Antes de dar un servicio, se
busca al cliente y se ve si tiene adeudo en **cobranza vigente** o un caso en **cobranza jurídica**,
con un semáforo que indica si puede darse servicio.

Fuentes en Notion (la integración solo tiene acceso a estas dos):

| Apartado | Base | Data source |
|---|---|---|
| Cobranza vigente | Estatus Clientes Cobranza (solo `Estatus morosidad = Vigente`) | `3e29ebab-ae70-808f-9751-000bc17ddb03` |
| Cobranza jurídica | Clientes Mayores > 6 Meses (dentro de «RAR: Jurídico») | `3099ebab-ae70-809f-849a-000b9e1f4f49` |

Las dos bases no comparten un número de cliente: se unen por **nombre normalizado** (sin acentos,
mayúsculas ni signos).

## Correr en la computadora

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
copy .streamlit\secrets.toml.example .streamlit\secrets.toml   # y pega el token en NOTION_TOKEN
.venv\Scripts\python scripts\probar_conexion.py                   # revisa acceso y campos
.venv\Scripts\streamlit run app.py
```

Sin token, la app abre con **datos de ejemplo** (`hub/datos/demo.py`). No tiene inicio de sesión:
cualquiera que abra la dirección ve los datos.

Pruebas: `.venv\Scripts\python -m pytest`

## Estructura (la misma del HUB de servicios)

```
app.py                  entrada: estilos, barra superior, pie y la vista
paginas/consulta.py     buscador + tarjeta del cliente + lista de la sucursal
hub/datos/notion.py     API de Notion (solo lectura) y conversión de propiedades
hub/datos/transformacion.py  páginas → registros → una fila por cliente; búsqueda
hub/datos/reglas.py     semáforo de servicio (PRELIMINAR, por confirmar con Jurídico)
hub/datos/carga.py      lectura con copia en disco (.cache/, 6 h) o datos de ejemplo
hub/ui/comun.py         estilos, barra, carga, novedades, pie
hub/version.py          versión y ventana de novedades
scripts/                probar_conexion.py · refrescar_datos.py · carga_semanal.py
hub/datos/semanal.py    reglas de la carga semanal (sin Notion)
hub/datos/notion_escritura.py  escritura en Notion, solo para la carga semanal
```

## Carga semanal de cobranza

Pasa el reporte «Reporte_AntigSaldos_CxC SEM NN-vencidos-limpio.xlsx» (hoja Vencidos) a
«Estatus Clientes Cobranza». Las reglas están en `hub/datos/semanal.py`.

**Desde la app:** con `CARGA_SEMANAL = true` (o `NOTION_TOKEN_ESCRITURA`) en `secrets.toml`, la barra
superior muestra «Consulta de clientes» y «Carga semanal». Ahí se sube el Excel, se ve el desglose por
caso sin escribir nada, se confirma y se aplica; al final queda el desglose de lo que se hizo. En el
Cloud Run de las sucursales no se pone ninguna de las dos: la pestaña no aparece.

**Desde la terminal:**

```powershell
# 1) Prueba en seco: no escribe nada; deja el detalle en salida\plan_<fecha>.xlsx
.venv\Scripts\python scripts\carga_semanal.py "Reporte_AntigSaldos_CxC SEM 50-vencidos-limpio.xlsx"
# 2) Ya revisado, escribir en Notion (necesita NOTION_TOKEN_ESCRITURA en secrets.toml)
.venv\Scripts\python scripts\carga_semanal.py "Reporte_AntigSaldos_CxC SEM 50-vencidos-limpio.xlsx" --aplicar
```

| Caso | Qué hace |
|---|---|
| Clave nueva | La agrega: Estado «Cliente», Prioridad Baja, Mes de Origen = mes de la carga, Vigente |
| Clave que ya existe | Actualiza Saldo, Interés, Saldo Total, Documentos y Vencimiento; recalcula Prioridad y Estatus morosidad. **No toca el Estado** |
| Pagado/Resuelto que ya no viene | Estatus morosidad «liquidado»; conserva todo lo demás (sobre todo el Saldo). Su Saldo se suma como «Ingresado» en el pre-informe |
| liquidado que vuelve a salir | Regresa a Vigente |
| Pagado/Resuelto o liquidado que vuelve, ¿deuda nueva? | Si el vencimiento del reporte (el más antiguo de sus documentos) es posterior al que tenía en Notion, es deuda nueva: el Mes de Origen empieza de nuevo (Prioridad Baja). Si es igual o anterior, o falta alguna fecha, se conserva. El desglose dice por qué |
| Página sin clave, sin datos y con el cuerpo vacío | A la papelera de Notion. Sin clave pero con datos: no se toca |
| Pagado/Resuelto que vuelve a salir | Regresa su Estado a «Cliente» (regla escrita en la propiedad Estado) |
| Vigente que ya no viene y no está pagado | No lo toca. Solo si ya pasó el mes 6 cambia su Estatus morosidad a «Expirados» |
| Mes 7 o más desde el Mes de Origen | Estatus morosidad «Expirados» |

`--fecha AAAA-MM-DD` cambia la fecha de la carga (para repetir una semana pasada).

**Pre-informe:** antes de aplicar se ve la suma del Saldo (sin interés) de los que se liquidan
(ingresado) y de los clientes nuevos, más los conteos. El botón «Pre-informe (PDF)» lo descarga con todos los cambios por
caso; después de aplicar, «Informe aplicado (PDF)» trae además el resultado de cada cambio.

**Registro de cargas:** cada carga aplicada se anota en la base de Notion «Registro de cargas semanales»
(`NOTION_REGISTRO_CARGAS`; las dos integraciones deben estar conectadas a ella). Antes de aplicar, la
app avisa si esa semana ya se aplicó o si se saltaron semanas, para no inflar los informes. Si no puede
leer la base, usa `registro_cargas.json` en la carpeta de la app y lo dice. En el script, `--repetir`
aplica una semana que ya está en el registro. `--forzar` aplica aunque el reporte parezca incompleto.

**Protecciones** (pruebas en `tests/test_casos_carga.py`): filas de totales o claves con letras se
saltan y se avisan; montos con `$` y comas, fechas como texto o número de serie de Excel se leen bien;
si menos del 40 % de los Vigente vienen en el reporte pide confirmar; si una propiedad de Notion fue
renombrada no escribe nada; tras 10 errores seguidos (token sin permiso, sin internet) se detiene; al
crear clientes no reintenta tras una caída (no duplica); el registro se va anotando cada 10 cambios
como «(incompleta)», así una carga interrumpida se puede volver a aplicar sin duplicar clientes ni
montos; si el desglose tiene más de 15 minutos pide volver a leer Notion antes de aplicar.

## Desplegar en Cloud Run

Igual que el HUB de servicios: `gcloud builds submit --config cloudbuild.yaml` (imagen
`hub-juridico`) y el `secrets.toml` (token) montado desde Secret Manager en
`/secrets/secrets.toml`. **Ojo:** sin inicio de sesión, el servicio no debe quedar público
(`--no-allow-unauthenticated` o acceso solo desde la red de DESEGO). `SUCURSAL` puede ir como variable (`env.yaml.example`).
