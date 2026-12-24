# HUB Jurídico — DESEGO

Contexto para Claude Code. Responde en **español de México**, de forma clara y simple.

## Qué es

- Buscador de **solo lectura** para personal de sucursal (piloto **Hermosillo**; después Monterrey,
  Guadalajara…), que no consulta Salesforce ni Kepler. Buscan un cliente y ven si debe, en qué
  apartado está (cobranza vigente con Prioridad Alta/Media/Baja, o cobranza jurídica con Estatus y
  monto) y, con eso, si se le puede dar servicio.
- Pedido por Luis (CI) en reunión de dic 2026; lo desarrolla Annatar Murillo (área de Servicio).
- Estructura copiada del HUB de servicios (`techinfoserviciodesego/proyecto-busqueda`): Python +
  Streamlit, lógica de datos en `hub/datos/` sin Streamlit, Cloud Run.
- **Sin inicio de sesión** (Annatar quitó el login de Microsoft 365 el 7 dic 2026).

## Reglas de trabajo

- **La app no escribe nada en Notion.** Su integración es de solo lectura. La única escritura es la
  carga semanal (pestaña «Carga semanal» o `scripts/carga_semanal.py --aplicar`, con
  `NOTION_TOKEN_ESCRITURA` aparte; la pestaña solo sale con `CARGA_SEMANAL`/ese token, nunca en Cloud Run) y siempre se
  corre antes en seco y se revisa con Annatar.
- **Reglas de la carga semanal** (`hub/datos/semanal.py`, reunión con Luis del 15 dic 2026): nuevos con
  Estado «Cliente» y Prioridad Baja; existentes solo saldo/interés/documentos/vencimiento (el Estado lo
  mueve Cobranza); Pagado/Resuelto que ya no viene pasa a «liquidado» conservando sus datos (reunión 23 dic;
  liquidado que vuelve → Vigente; si vuelve con vencimiento posterior al guardado es deuda nueva y el Mes de
  Origen se reinicia, si no se conserva, Luis 24 dic); páginas sin clave, sin datos y con cuerpo vacío se eliminan; cada carga
  aplicada se anota en «Registro de cargas semanales» (`hub/datos/registro.py`) y se avisa si se saltan semanas;
  los que ya no vienen sin estar pagados no se tocan (solo pasan a «Expirados» al mes 7, Luis 17 dic); prioridad por mes desde el Mes de Origen
  (1-2 Baja, 3-4 Media, 5-6 Alta) y del mes 7 en adelante «Expirados». La base de expirados (cartera
  jurídica, mensual) y la propiedad oculta «No Resuelto» siguen sin definir: no inventarlas.
- Lo más sencillo posible: pocos datos (lo pidió Luis). Desde v0.1.2 (8 dic 2026, pedido por Annatar) hay
  filtros a la vista (Cliente, Sucursal, Estatus jurídico, Apartado, Servicio) y el panel lateral del cliente
  con pestañas, igual que Prospección del HUB de servicios (CSS `.st-key-panel-cliente` / `pestana_*`).
- **Reglas del semáforo** (`hub/datos/reglas.py`): PRELIMINARES, pendientes de confirmar con
  Jurídico/Cobranza. Cambiarlas solo ahí.
- **Versiones:** cada commit lleva versión con etiqueta anotada (`git tag -a vX.Y.Z`) y la versión
  al inicio del mensaje (`v0.1.1: …`). Antes de desplegar cambios visibles, actualizar `NOVEDADES`
  y `NOVEDADES_VERSION` en `hub/version.py` (Novedades, Mejorado, Corregido).

## Pendientes

1. Propiedad **Sucursal** en «Estatus Clientes Cobranza»: llegará con la carga semanal del archivo
   de antigüedad de saldos. Mientras, la lista de la sucursal solo muestra cobranza jurídica (por `Zona`).
2. Confirmar con Jurídico la regla de "dar o no dar servicio" por estatus.
3. Guía corta para la sucursal de qué significa cada estatus.
4. Bloquear dependencias con hashes (`requirements.lock`) como en el HUB de servicios.
