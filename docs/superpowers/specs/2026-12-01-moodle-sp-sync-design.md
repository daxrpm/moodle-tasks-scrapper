# Moodle EPN: broker MCP, sincronización con Super Productivity y avisos

Fecha: 2026-12-01. Estado: diseño aprobado en chat (incluida la barrera de entrega «A»); spec pendiente de revisión.

## 1. Objetivo

Sin intervención y sin LLM:

- Cada tarea o cuestionario pendiente aparece en Super Productivity (SP), en la carpeta `EPN`, en el proyecto de su materia, con título, fecha límite y notas.
- Cuando Moodle confirma la entrega, la tarea se completa en SP.
- Si algo no está entregado, llega un mensaje por Telegram 60 y 10 minutos antes del cierre.

Para el agente de OpenClaw:

- Leer todo lo necesario de las aulas: cursos, materiales, actividades, foros, mensajes, calificaciones, calendario y archivos.
- Preparar entregas de tareas que **solo se ejecutan si Dax las aprueba** por un canal que el agente no controla.

**Fuera de alcance:** responder cuestionarios, publicar en foros, enviar mensajes en Moodle, recordatorios nativos de SP.

## 2. Arquitectura

```
dax.dev
 usuario daxrpm                              usuario moodle (servicio systemd)
 ┌───────────────────────────────┐          ┌──────────────────────────────┐
 │ OpenClaw (agente) ────────────┼─MCP/HTTP►│ broker MCP 127.0.0.1         │──► Moodle
 │ cron "moodle-sync"    */30 ───┼─────────►│  token de Moodle             │
 │   └─► MCP SP (stdio) ─► Nextcloud        │  bot de aprobación ──────────┼──► Telegram (Dax)
 │ cron "moodle-avisos"  * * * ──┼─────────►│                              │
 └───────────────────────────────┘          └──────────────────────────────┘
          │  /var/spool/moodle-broker/{inbox,outbox}  │
          └───────────────────────────────────────────┘
```

Solo el broker conoce el token de Moodle. Los demás piden datos al broker.

| Repo | Cambio |
|---|---|
| `moodle-tasks-scrapper` (Python) | Broker, sincronizador, avisos, correcciones, instalación |
| `superproductivity-mcp-offline` (TypeScript) | Fecha límite y proyectos en carpetas |

Módulos de `moodle_tasks/`, cada uno probado por separado:

| Módulo | Responsabilidad | Depende de |
|---|---|---|
| `client.py` | API de Moodle, subida y descarga | — |
| `activities.py` | Moodle → `Activity` (tipo, id, curso, título, fecha límite, entregada, admite entrega) | `client` |
| `broker/server.py` | Herramientas MCP y autenticación | `activities`, `files`, `approvals` |
| `broker/files.py` | Bandejas de entrada y salida, copias congeladas | — |
| `broker/approvals.py` | Ciclo de una solicitud y ejecución de la entrega | `client`, `telegram`, `files` |
| `broker/telegram.py` | Bot de aprobación (Bot API) | — |
| `state.py` | Estado en JSON: candado, escritura atómica | — |
| `mcp_client.py` | Cliente MCP (stdio para SP, HTTP para el broker) | SDK `mcp` |
| `sp.py` | Operaciones de SP que usa el sincronizador | `mcp_client` |
| `sync.py` | Compara `Activity` con estado y aplica cambios | `state`, `sp`, `mcp_client` |
| `remind.py` | Decide, verifica y redacta avisos | `state`, `mcp_client` |

Dependencia nueva: el SDK oficial `mcp` (PyPI, 2.3.0 al escribir esto), para servidor y cliente. La lectura y las salidas ICS, JSON y CalDAV siguen con la librería estándar. `requires-python >= 3.11`.

`remind` no llama nunca a SP.

## 3. Sincronización

### 3.1 Qué entra

- Solo `assign` y `quiz`.
- Entra una actividad **no entregada** cuya fecha límite sea posterior a `ahora - 7 días`.
- Sin fecha límite: entra solo si el curso no ha terminado (`enddate` 0 o futura).
- Entra **cuando abre**: una actividad con fecha de apertura futura no se crea hasta que llegue (decidido por Dax el 2026-12-01; la sincronización corre cada 30 min, así que aparece en menos de media hora). Sin fecha de apertura entra de inmediato. La fecha de apertura va en las notas. `is_open` en `activities.py` aplica esta regla.
- Lo ya entregado que nunca estuvo en SP no se crea.
- Lo que ya está en SP se sigue revisando mientras Moodle lo devuelva y no esté completado. Lo completado se vuelve a revisar solo si su fecha límite es futura.

### 3.2 Fecha límite

- `assign`: `extensionduedate` si es mayor que 0; si no, el evento de calendario `due` del usuario; si no, `duedate`.
- `quiz`: el evento de calendario `close` del usuario; si no, `timeclose`.

### 3.3 Entregada

| Caso | Entregada cuando |
|---|---|
| `assign` individual | `submission.status == "submitted"` o está calificada |
| `assign` en grupo | `teamsubmission.status == "submitted"` o está calificada |
| `assign` sin entrega en línea (`nosubmissions`) | Está calificada. No genera avisos |
| `quiz` | Existe al menos un intento terminado |

Un borrador o una entrega reabierta no cuenta. Si una consulta falla, el estado es **desconocido**: no se completa ni se reabre nada.

### 3.4 Proyecto por materia

Orden de resolución:

1. `projectId` guardado en el estado, si el proyecto aún existe.
2. Título definido en `courses.toml` para el id del curso.
3. Proyecto de la carpeta `EPN` con el mismo título (sin distinguir mayúsculas).
4. Crear el proyecto dentro de `EPN`.

`courses.toml` (en el servidor, fuera de git):

```toml
folder = "EPN"
ignore = []                  # ids de cursos que no se sincronizan

[projects]
# "<id del curso>" = "Compu Distribuida"
```

`moodle-tasks courses` lista id y nombre para llenar el archivo. La carpeta `EPN` debe existir; si falta, es un error.

### 3.5 Contenido y actualizaciones

- `title`: nombre de la actividad.
- `deadlineWithTime`: fecha límite. No se usa `dueDay` ni `dueWithTime` (la agenda es del usuario).
- `notes`:

```
<descripción en texto plano, máximo 4000 caracteres>

---
Materia: <curso>
Abre: <fecha, si existe>
Enlace: <url>
ID Moodle: assign-123
```

Después de crear, el sincronizador solo cambia:

| Cambio en Moodle | Acción en SP |
|---|---|
| Fecha límite distinta | Actualizar o quitar la fecha límite |
| Pasa a entregada | Completar |
| Deja de estar entregada | Reabrir, solo si la completó el sincronizador |

Título y notas no se sobrescriben. Una casilla marcada a mano no se revierte. Si la actividad desaparece de Moodle, SP no se toca y sus avisos paran.

### 3.6 Sin duplicados

- Estado en `~/.local/state/moodle-tasks/state.json`, por `uid`: `spTaskId`, `projectId`, `deadline`, `completedBySync`, `gone` (ya no está en SP), `removed` (ya no está en Moodle; solo si su curso se leyó bien), `reminders`.
- Antes de crear, buscar en SP la línea exacta `ID Moodle: <uid>` (estado `any`, con subtareas). Si existe, adoptarla.
- Guardar el estado tras cada escritura correcta.
- Si SP responde `NOT_FOUND` (borrada o archivada), marcar `gone` y no recrear. Los avisos siguen mientras no esté entregada.
- La fecha límite se guarda en el estado aunque falle la escritura en SP.
- SP se consulta solo cuando hay algo que cambiar; entre escrituras hay una pausa de 1 s (por los HTTP 429 vistos en Nextcloud).

## 4. Avisos

Cada minuto, para cada actividad del estado que admita entrega, tenga fecha límite y siga en Moodle:

1. Umbral: `10` si faltan 10 minutos o menos; `60` si faltan 60 o menos. Fuera de eso, o ya vencida, nada.
2. Si ese umbral ya se resolvió para esa fecha límite, nada.
3. Consultar la entrega al broker (timeout 15 s).
4. Entregada: no avisar. No entregada: avisar. Consulta fallida (incluido el broker caído): avisar con «no pude verificar la entrega».
5. Registrar el umbral resuelto. Resolver `10` resuelve también `60`.

Si cambia la fecha límite, los umbrales se rearman. Una tarea publicada con menos de 60 minutos recibe el aviso en cuanto una sincronización la registra. Marcar la tarea en SP no apaga el aviso.

Varios avisos en el mismo minuto van en un solo mensaje:

```
⏰ Faltan 60 min — sin entregar
Compu Distribuida: Deber 3
Cierra 23:59
<enlace>
```

El mensaje lleva solo materia y título (una línea, máximo 120 caracteres), hora y enlace del dominio de Moodle.

**Límite aceptado:** el umbral se registra al imprimir el mensaje. Si Telegram falla después, ese aviso no se reintenta; OpenClaw alerta del fallo de entrega.

## 5. Contrato de ejecución con OpenClaw

| Situación | stdout | stderr | Salida |
|---|---|---|---|
| Éxito sin nada que decir | `NO_REPLY` | vacío | 0 |
| Hay avisos | el mensaje | vacío | 0 |
| Fallo | vacío | una línea sin secretos | 1 |

OpenClaw entrega stderr si no hay stdout, así que en éxito no se escribe nada ahí; el stderr del proceso MCP de SP se captura (`SP_LOG_LEVEL=silent`). En un terminal, `--verbose` muestra el detalle.

- `moodle-sync`: `*/30 * * * *`, timeout 600 s.
- `moodle-avisos`: `* * * * *`, `--exact`, timeout 60 s.
- Ambos: comando por argv, zona `America/Guayaquil`, `--announce` al chat de Telegram del propietario.
- `state.py` bloquea solo durante lectura y escritura. Un segundo candado no bloqueante impide dos sincronizaciones a la vez.

## 6. Broker de Moodle

### 6.1 Acceso

- MCP por Streamable HTTP, solo en `127.0.0.1`, con token Bearer. OpenClaw lo registra en `mcp.servers` guardando la cabecera como secreto.
- El token de Moodle nunca aparece en resultados, errores ni registros.

### 6.2 Lectura

| Herramienta | Contenido |
|---|---|
| `moodle_courses` | Cursos matriculados |
| `moodle_pending` | Pendientes, fecha límite y estado de entrega |
| `moodle_activity` | Enunciado, adjuntos, entrega actual, retroalimentación |
| `moodle_course_contents` | Secciones y materiales |
| `moodle_forums` | Anuncios, discusiones y mensajes de foros |
| `moodle_messages` | Conversaciones y notificaciones, sin marcarlas como leídas |
| `moodle_grades` | Calificaciones |
| `moodle_calendar` | Eventos |
| `moodle_download_file` | Descarga un archivo a `outbox` |
| `moodle_activities`, `moodle_activity_status` | Datos estructurados para sincronización y avisos |

- El broker llama solo a una lista cerrada de funciones del servicio web. Las de escritura se usan únicamente dentro de la ejecución de una solicitud aprobada.
- Descarga: solo URLs `pluginfile.php` del origen de `MOODLE_URL`; sin redirecciones a otro origen; máximo 50 MB; nombre saneado.

### 6.3 Entregas

Herramientas del agente: `moodle_prepare_submission` (tarea, archivos de `inbox`, texto en línea, `final`) y `moodle_submission_request` (estado de una solicitud). **No existe ninguna herramienta que apruebe.** Solo `assign`.

1. **Validar:** la tarea admite entrega y edición; número, tamaño (máximo 50 MB por archivo) y tipos de archivo.
2. **Congelar:** abrir cada archivo de `inbox` sin seguir enlaces simbólicos, exigir archivo regular y copiarlo a un directorio privado; calcular SHA-256.
3. **Pedir aprobación** por el bot propio: primero los archivos, después el resumen con botones `Aprobar` y `Rechazar`. El resumen muestra materia, tarea, fecha límite, si es borrador o envío final, archivos con tamaño y hash, lo que se **reemplaza** en la entrega actual, si es de grupo, si está fuera de plazo y el texto de la declaración de autoría cuando exista. Si algún envío a Telegram falla, la solicitud falla.
4. **Decidir:** vale solo una pulsación del id de Telegram de Dax, en chat privado, con un identificador aleatorio de un solo uso. Caduca a los 15 minutos. Máximo 3 pendientes y una por tarea. Un reinicio del broker anula las pendientes.
5. **Revalidar:** si cambió la entrega actual o la fecha límite, o la tarea ya no admite entrega, abortar.
6. **Ejecutar** con las copias congeladas: subir, guardar y, si `final`, enviar para calificación (la declaración se acepta solo aquí).
7. **Confirmar:** leer el estado real y comunicarlo a Dax. Un fallo parcial se informa tal cual («borrador guardado, no enviado»); no hay reintento automático.

El registro del servicio guarda solicitud, tarea, hashes y decisión.

### 6.4 Aislamiento

| Elemento | Dueño y permisos |
|---|---|
| Código en `/opt/moodle-broker` | root; el usuario `moodle` solo lee |
| `/etc/moodle-broker/broker.env` (token de Moodle, token del bot, id de Dax, token Bearer) | root, 600; lo carga systemd |
| Staging en `/var/lib/moodle-broker` | `moodle`, 700 |
| `inbox` y `outbox` en `/var/spool/moodle-broker` | grupo `moodle-drop`; `daxrpm` escribe en `inbox` y lee `outbox` |

- Unidad systemd con `User=moodle`, `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome` y `PrivateTmp`.
- Dax instala con `sudo`, desde un clon limpio en un commit fijado y con dependencias fijadas (`uv.lock`). No se instala desde una carpeta que el agente pueda modificar.
- Dax crea el bot en BotFather, genera el token de Moodle y escribe ambos en `broker.env`.
- El token Bearer también está en el `.env` de `daxrpm`; solo permite lo que el broker permite.

## 7. Cambios en el MCP de Super Productivity

| Herramienta | Cambio |
|---|---|
| `sp_create_task` | Nuevos `deadlineDay` / `deadlineAt`, excluyentes. Van en la tarea de la operación `HA`, sin `autoPlanToday` |
| `sp_set_deadline` (nueva) | `taskId` + `deadlineDay` / `deadlineAt` / `clear`. Emite `HDL` o `HXD` |
| Vista de tarea | Expone `deadline` |
| `sp_create_project` | Nuevo `folder`: nombre de una carpeta existente; error si no existe. Emite el árbol con `MP` |
| Vista de proyecto | Expone `folder` |

- Los reducers replican a upstream: fecha y hora límite son excluyentes. Sin `autoPlanToday`, upstream no planifica en Hoy, así que el MCP tampoco.
- La reproducción de operaciones del formato dividido debe aplicar `HDL` y `HXD`.

## 8. Correcciones al código actual

- `collect.py` deja de inferir «completada» por ausencia en la línea de tiempo; usa las reglas 3.3.
- Los eventos de apertura y de calificación (`open`, `gradingdue`) no generan tareas.
- `ics.py` deja de usar la fecha de apertura como `DTSTART`.

Las salidas ICS, JSON y CalDAV se conservan.

## 9. Errores y seguridad

- Un curso que falla no detiene a los demás; la ejecución termina con salida 1.
- Un error de acceso a SP corta las escrituras de esa ejecución; la siguiente reintenta.
- Token de Moodle inválido: error con la instrucción de renovarlo.
- `MOODLE_URL` debe ser `https`.
- El texto de Moodle no es de confianza: lo leerá un agente sin sandbox ni aprobaciones. Los avisos y las solicitudes se envían como texto plano. La barrera protege las entregas, no el resto de lo que ese agente puede hacer.

**Riesgos que la barrera no cubre:**

| Riesgo | Mitigación |
|---|---|
| `daxrpm` está en `sudo` (con contraseña) y en `libvirt`, que permite llegar a root | Fuera de este trabajo: correr OpenClaw con un usuario sin esos grupos |
| El agente puede actuar en la laptop emparejada, con su navegador y sus archivos | No dejar el token ni la contraseña de Moodle en la laptop tras las pruebas |
| El agente puede preparar un archivo equivocado o malicioso | Dax lo recibe y lo revisa antes de aprobar |
| El agente puede alterar el estado o los jobs de avisos | Sin mitigación; corren como `daxrpm` |

## 10. Pruebas y aceptación

- Python: `pytest` (dependencia de desarrollo vía `uv`), con Moodle, Telegram y MCP falsos y reloj fijo.
- Pruebas adversas del broker: aprobación de otro usuario, solicitud caducada o reutilizada, enlace simbólico en `inbox`, archivo modificado tras preparar, estado de Moodle cambiado, URL de descarga ajena, ausencia de herramientas de aprobación.
- MCP de SP: `npm run verify` y `npm run test:e2e`.

Aceptación, en orden:

1. `sp-sync --dry-run` contra la cuenta real; Dax compara al menos tres actividades con la web.
2. Sincronización contra una carpeta de pruebas de Nextcloud.
3. Producción; dos ejecuciones seguidas no crean duplicados.
4. La fecha límite y la carpeta se ven en SP en escritorio y móvil.
5. `remind --test` entrega un mensaje de ejemplo en Telegram.
6. En el servidor, `daxrpm` sin `sudo` no puede leer `broker.env`, el staging ni modificar `/opt/moodle-broker`.
7. Una solicitud rechazada y una caducada no cambian nada en Moodle.
8. Una entrega real en una tarea elegida por Dax, aprobada por Dax. Ninguna prueba automática entrega en la cuenta real.

## 11. Fases

Cada fase tiene su propio plan y deja algo utilizable.

| Fase | Resultado |
|---|---|
| 1 | MCP de SP con fecha límite y carpetas |
| 2 | Correcciones y broker de solo lectura |
| 3 | Sincronización y avisos |
| 4 | Entregas con aprobación |
| 5 | Instalación en `dax.dev` y aceptación |

La instalación de cada fase puede adelantarse en cuanto su código esté verificado.

## 12. Por verificar

### Comprobado con la cuenta real (2026-12-01)

- Moodle 3.8.3+; 382 funciones en el servicio móvil; descarga y subida habilitadas.
- De la lista cerrada solo falta `mod_quiz_get_user_quiz_attempts`; se usa `mod_quiz_get_user_attempts`.
- Existen `mod_assign_save_submission` y `mod_assign_submit_for_grading` (fase 4).
- Las 11 herramientas del broker respondieron sin errores: 5 cursos, 45 actividades.
- Las tareas aún no abiertas no tienen evento de calendario ni salen en la línea de tiempo; su fecha viene de `duedate`.
- `moodle_activities` tarda unos 18 s.
- En la línea de tiempo, `instance` es el id del módulo del curso: se empareja por id de evento.

- Fase 3, con el broker real: `courses` lista los 5 cursos; `sp-sync --dry-run` propone solo crear el proyecto «Ingeniería de Software II» en `EPN` y la tarea «Prueba 1»; `remind` sin estado imprime `NO_REPLY`; un fallo del MCP de Super Productivity termina con una sola línea en stderr y código 1.

### Pendiente

- Funciones que la EPN habilita en el servicio móvil, incluida la subida de archivos.
- Función de intentos disponible: `mod_quiz_get_user_quiz_attempts` o `mod_quiz_get_user_attempts`.
- Que las prórrogas y excepciones aparezcan en los eventos de calendario.
- API actual del SDK `mcp` para Streamable HTTP con autenticación Bearer.
- Cómo guarda OpenClaw como secreto la cabecera de un MCP HTTP.
- Que todos los dispositivos de Dax tengan una versión de SP con fecha límite y carpetas.
- Cómo retiene OpenClaw el historial de un job que corre cada minuto.

**Límite aceptado:** con el servidor o el Gateway apagados no hay sincronización ni avisos.
