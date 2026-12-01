# Revisión — fase 3 (`feat/sync-avisos` contra `feat/broker-lectura`)

Fecha: 2026-12-01. Revisión en la misma sesión que escribió el código, sin segunda opinión independiente.

## Alcance
Sincronización con Super Productivity, avisos, estado local y comandos para OpenClaw. 187 tests; `uv build` correcto; los comandos se probaron con el broker real y la cuenta de Dax. **No** se ejecutó `sp-sync` contra el Nextcloud real.

## Hallazgos

| # | Severidad | Hallazgo | Estado |
|---|---|---|---|
| 1 | Alta | Con el broker caído no salía ningún aviso; el spec pide avisar «sin verificar» | Corregido, con test |
| 2 | Alta | Una actividad registrada pero nunca creada se creaba aunque ya estuviera entregada | Corregido, con test |
| 3 | Media | La verificación de avisos no tenía tope de tiempo (varios intentos de 15 s) | Corregido: 40 s, el resto se avisa sin verificar |
| 4 | Media | Los mensajes de error del proceso hijo (MCP de Super Productivity) ensuciaban stderr, que OpenClaw entrega | Corregido: se capturan y se cita la primera línea |
| 5 | Baja | `remind` reescribía el estado cada minuto sin cambios | Corregido: solo escribe si cambió |

## Riesgos abiertos
- Un `ResourceWarning` oculto en `McpSession` se detectó con `-W error`; el bucle y el archivo temporal se cierran ya.
- El texto de Moodle sigue siendo entrada no confiable: avisos y notas de Super Productivity lo llevan.
- `sp-sync` real está sin probar: la fase 5 lo hará en una carpeta de pruebas.
