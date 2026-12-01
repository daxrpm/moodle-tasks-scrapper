# Revisión — fase 2 (`feat/broker-lectura` contra `main`)

Fecha: 2026-12-01. Revisión de seguridad y correctitud en la misma sesión que escribió el código, sin segunda opinión independiente.

## Alcance
- Superficie nueva: servidor MCP HTTP local, token Bearer, descarga de archivos, llamadas a Moodle.
- Comprobado con el binario real: 401 sin Bearer, escucha solo en `127.0.0.1`, 11 herramientas, tokens ausentes de los registros.

## Hallazgos

| # | Severidad | Hallazgo | Estado |
|---|---|---|---|
| 1 | Alta | Un registro de nota con -1 contaba como entregada | Corregido, con test |
| 2 | Media | Los timeouts no se trataban como error de Moodle | Corregido, con test |
| 3 | Media | Un fallo de cuestionarios ocultaba las tareas | Corregido, con test |
| 4 | Media | Con umask 077 las descargas quedaban ilegibles para el agente | Corregido, con test |
| 5 | Media | Una descarga cortada se aceptaba | Corregido, con test |
| 6 | Baja | Nombres largos con tildes hacían fallar la descarga | Corregido, con test |
| 7 | Baja | `moodle_activity` consulta todas las actividades para mostrar una | Corregido, con test |

## Prueba con la cuenta real
- Las 11 herramientas respondieron; secretos ausentes de los registros.
- Encontrado y corregido: el exportador duplicaba la actividad que salía en la línea de tiempo.

## Riesgos abiertos
- Todo el texto de Moodle llega a un agente: es entrada no confiable (inyección de instrucciones).
- El token de Moodle no tiene alcances: la lista cerrada limita al broker, no al token.
- Sin verificar: prórrogas, excepciones y eventos de grupo (no había ningún caso en la cuenta).
