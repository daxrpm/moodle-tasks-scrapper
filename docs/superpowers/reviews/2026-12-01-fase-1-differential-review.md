# Revisión diferencial — fase 1 (`superproductivity-mcp`, `feat/deadline-folders` contra `main`)

Fecha: 2026-12-01. Revisión en la misma sesión que escribió el código, sin segunda opinión independiente.

## Alcance
- Repo mediano, estrategia enfocada: todo el diff de `src/`, llamadores directos y reducers equivalentes de upstream.
- Riesgo: medio (estado sincronizado y nueva superficie de escritura). Sin cambios en autenticación, cifrado, red ni dependencias.
- Código eliminado: `readProjectTree` (commit `4d3b18e`), sustituido por `readTree`; la exclusión de `MENU_TREE` en la reproducción (commit `0b77f1a`), sustituida por casos explícitos.
- Radio de impacto: `addProject` 1 llamador, `toProjectView` 4, `replayOperations` 1, `toTaskView` 3.

## Hallazgos

| # | Severidad | Hallazgo | Estado |
|---|---|---|---|
| 1 | Media | Las descripciones llamaban «due date» a la agenda; un agente podía no guardar la fecha límite | Corregido |
| 2 | Baja | Un nodo mal formado del árbol hacía fallar las lecturas de proyectos | Corregido, con test |
| 3 | Baja, ya existía | Formato dividido: un plazo «para hoy» puesto desde la app no se reproduce; queda avisado en `sp_sync_status` | Sin cambio |
| 4 | Baja, ya existía | Formato dividido: el borrado de proyectos no se reproduce y un `MP` posterior puede reenviar el nodo | Sin cambio |
| 5 | Baja, ya existía | `isoDay` acepta fechas inexistentes | Sin cambio |

## Escenarios de abuso considerados
- Quien puede escribir el archivo de sincronización ya controla todas las tareas; las operaciones nuevas no amplían ese poder.
- Las herramientas nuevas respetan `SP_MODE=read-only`: se registran junto al resto de escrituras.

## Dependencias (ya existía)
`npm audit --omit=dev` reporta 10 avisos: críticos `cross-spawn` y `proxy-addr`; altos `@modelcontextprotocol/sdk`, `body-parser`, `fast-uri` y `zod`. No se analizó su alcance real; este cambio no toca dependencias.

## Cobertura y límites
- 318 tests; cobertura de líneas 94,21 %, `menu-tree.ts` 100 %.
- No ejecutado al revisar: `npm run test:e2e` ni apertura del resultado en una app de Super Productivity.

## Después de la revisión (mismo día)
- Credencial real encontrada en un test del repo público; retirada, historial reescrito y rotada por Dax.
- Dependencias actualizadas (zod 4, vitest 5): `npm audit` sin avisos, 318 tests.
- `test:e2e` en dax.dev: 11 de 12. Falla `If-Match` porque Nextcloud repite el ETag en escrituras del mismo segundo; con la versión anterior pasó 12 de 12 en una ejecución.
- Desplegado en `9fcb2f6`; `doctor` sin fallos. Falta comprobarlo desde una app de Super Productivity.
