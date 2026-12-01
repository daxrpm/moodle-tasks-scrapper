# Revisión — fase 4 (`feat/entregas` contra `feat/sync-avisos`)

Fecha: 2026-12-01. Revisión de seguridad en la misma sesión que escribió el código, sin segunda opinión independiente. La fase escribe en Moodle: se trató como riesgo alto.

## Alcance
Bandeja de entrada, subida de archivos, bot de aprobación, solicitudes y dos herramientas. 253 tests; el binario real arranca con las entregas activas y sin el token del bot en los registros. **Ninguna prueba envió algo a Moodle o a Telegram reales.**

## Barrera: qué se comprobó
- Sin ninguna herramienta que apruebe: se prueba el conjunto de nombres de herramientas.
- Solo decide el id del dueño, en chat privado, con código de un solo uso y antes de 15 minutos; otros usuarios, chats, códigos o mensajes no cambian nada.
- Se sube la copia congelada, no el original (el original se modifica en una prueba tras preparar).
- Se revalida la entrega y la fecha límite antes de escribir; los avisos de Moodle (que no son excepciones) cuentan como fallo.
- Las dos únicas funciones de escritura están en una lista cerrada que solo usa `Approvals`.

## Hallazgos

| # | Severidad | Hallazgo | Estado |
|---|---|---|---|
| 1 | Alta | Un texto en línea largo mostraba solo 300 caracteres: el resto podía aprobarse sin verlo | Corregido: se adjunta completo |
| 2 | Media | Una carpeta abierta como archivo lanzaba un error interno en lugar de rechazarse | Corregido, con test |
| 3 | Media | Un texto vacío se podía preparar | Corregido, con test |
| 4 | Baja | Los errores HTTP de Telegram no se cerraban | Corregido |

## Riesgos abiertos
- El agente puede preparar solicitudes repetidas y saturar a Dax de mensajes; el límite es de 3 pendientes a la vez.
- Sin verificar con la EPN (3.8.3): el texto en línea con `itemid` 0 y los avisos de Moodle ante entregas con intento previo.
- Sin verificar con Telegram: que `editMessageText` sin teclado retire los botones.
- El agente puede leer lo que él mismo dejó en la bandeja y los resultados de las herramientas de lectura; la barrera protege las entregas, no esa información.
- Un usuario con `sudo` o `libvirt` en el servidor puede saltarse el aislamiento (spec, sección 9).
