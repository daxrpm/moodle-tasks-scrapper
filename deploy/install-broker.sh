#!/usr/bin/env bash
# Instala el broker de Moodle como servicio endurecido del usuario `moodle`.
#
#   sudo deploy/install-broker.sh <repo-o-bundle> <commit-de-40-caracteres> [--reconfigure]
#
# Clona el origen en un directorio de root, comprueba que el commit es exactamente
# el indicado e instala desde esa copia, no desde una carpeta que el agente pueda
# modificar. Los secretos se piden por teclado (sin eco) y nunca se imprimen.
set -euo pipefail

AGENT_USER="${AGENT_USER:-daxrpm}"
SVC_USER=moodle
PREFIX="${PREFIX:-/opt/moodle-broker}"
ETC="${ETC:-/etc/moodle-broker}"
STATE="${STATE:-/var/lib/moodle-broker}"
SPOOL="${SPOOL:-/var/spool/moodle-broker}"
PORT="${BROKER_PORT:-18765}"
MOODLE_URL="${MOODLE_URL:-https://aulasvirtuales.epn.edu.ec}"
JOBS_ENV="${JOBS_ENV:-/home/${AGENT_USER}/.config/moodle-tasks/jobs.env}"
# TEST_MODE=1: solo para probar el script sin root (omite usuarios, permisos y systemd).
TEST_MODE="${TEST_MODE:-0}"

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

[[ $TEST_MODE == 1 || $EUID -eq 0 ]] || die "ejecuta con sudo"
[[ $# -ge 2 ]] || die "uso: sudo $0 <repo-o-bundle> <commit> [--reconfigure]"
SRC=$1
COMMIT=$2
RECONFIGURE=0
[[ ${3:-} == "--reconfigure" ]] && RECONFIGURE=1
[[ $COMMIT =~ ^[0-9a-f]{40}$ ]] || die "el commit debe ser un hash completo de 40 caracteres"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

say "==> Copiando y verificando el código"
git clone --quiet "$SRC" "$WORK/src"
git -C "$WORK/src" -c advice.detachedHead=false checkout --quiet "$COMMIT"
[[ $(git -C "$WORK/src" rev-parse HEAD) == "$COMMIT" ]] || die "el commit no coincide"
say "    commit $COMMIT"

say "==> Usuario, carpetas y permisos"
if [[ $TEST_MODE != 1 ]]; then
  id -u "$SVC_USER" >/dev/null 2>&1 \
    || useradd --system --user-group --home-dir "$STATE" --no-create-home \
         --shell /usr/sbin/nologin "$SVC_USER"
  install -d -m 0755 -o root -g root "$PREFIX" "$ETC" "$SPOOL"
  install -d -m 0700 -o "$SVC_USER" -g "$SVC_USER" "$STATE" "$STATE/staging"
  install -d -m 0750 -o "$AGENT_USER" -g "$AGENT_USER" "$SPOOL/inbox"
  install -d -m 0750 -o "$SVC_USER" -g "$SVC_USER" "$SPOOL/outbox"
  # ACL en vez de grupos: sirven sin reiniciar la sesión del agente.
  setfacl -m "u:${SVC_USER}:rx" -d -m "u:${SVC_USER}:rx" "$SPOOL/inbox"
  setfacl -m "u:${AGENT_USER}:rx" -d -m "u:${AGENT_USER}:rx" "$SPOOL/outbox"
else
  mkdir -p "$PREFIX" "$ETC" "$STATE/staging" "$SPOOL/inbox" "$SPOOL/outbox"
fi

say "==> Entorno de Python con dependencias fijadas por hash"
rm -rf "$PREFIX/src"
mkdir -p "$PREFIX/src"
cp -r "$WORK/src/moodle_tasks" "$PREFIX/src/moodle_tasks"
find "$PREFIX/src" -name '__pycache__' -prune -exec rm -rf {} +
python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --require-hashes --no-deps \
  -r "$WORK/src/deploy/requirements.txt"
if [[ $TEST_MODE != 1 ]]; then
  chown -R root:root "$PREFIX"
  chmod -R go-w "$PREFIX"
fi

if [[ $RECONFIGURE == 1 || ! -f $ETC/broker.env ]]; then
  say "==> Configuración (los secretos no se muestran)"
  [[ -t 0 ]] || die "hace falta una terminal para escribir los secretos"
  BEARER=$(sed -n 's/^BROKER_BEARER_TOKEN=//p' "$JOBS_ENV" 2>/dev/null | head -n1 || true)
  [[ $BEARER =~ ^[0-9a-f]{64}$ ]] \
    || die "no encuentro una clave válida en $JOBS_ENV; ejecuta antes deploy/install-jobs.sh"
  read -rsp "Token de Moodle (32 caracteres hexadecimales): " MOODLE_TOKEN; echo
  [[ $MOODLE_TOKEN =~ ^[0-9a-f]{32}$ ]] || die "el token de Moodle no tiene el formato esperado"
  read -rsp "Token del bot de aprobación de entregas (Enter para omitir las entregas): " BOT_TOKEN; echo
  EXTRA=""
  if [[ -n $BOT_TOKEN ]]; then
    [[ $BOT_TOKEN =~ ^[0-9]{6,}:[A-Za-z0-9_-]{30,}$ ]] || die "el token del bot no tiene el formato esperado"
    read -rp "Tu id numérico de Telegram: " OWNER_ID
    [[ $OWNER_ID =~ ^[0-9]+$ ]] || die "el id de Telegram debe ser numérico"
    EXTRA=$(printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_OWNER_ID=%s\nBROKER_INBOX=%s\nBROKER_STAGING=%s\n' \
      "$BOT_TOKEN" "$OWNER_ID" "$SPOOL/inbox" "$STATE/staging")
  fi
  TMP_ENV=$(mktemp)
  chmod 0600 "$TMP_ENV"
  {
    printf 'MOODLE_URL=%s\nMOODLE_TOKEN=%s\nBROKER_BEARER_TOKEN=%s\n' "$MOODLE_URL" "$MOODLE_TOKEN" "$BEARER"
    printf 'BROKER_PORT=%s\nBROKER_OUTBOX=%s\n' "$PORT" "$SPOOL/outbox"
    [[ -n $EXTRA ]] && printf '%s\n' "$EXTRA"
  } >"$TMP_ENV"
  if [[ $TEST_MODE == 1 ]]; then mv "$TMP_ENV" "$ETC/broker.env"
  else install -m 0600 -o root -g root "$TMP_ENV" "$ETC/broker.env"; rm -f "$TMP_ENV"; fi
else
  say "==> $ETC/broker.env ya existe; no se toca (usa --reconfigure para cambiarlo)"
fi

if [[ $TEST_MODE == 1 ]]; then
  say "TEST_MODE: instalación de prueba completa en $PREFIX"
  exit 0
fi

say "==> Servicio"
if ! systemctl is-active --quiet moodle-broker && ss -ltnH "sport = :${PORT}" | grep -q .; then
  die "el puerto ${PORT} ya lo usa otro servicio; define BROKER_PORT con uno libre"
fi
install -m 0644 -o root -g root "$WORK/src/deploy/moodle-broker.service" /etc/systemd/system/moodle-broker.service
systemctl daemon-reload
systemctl enable moodle-broker >/dev/null 2>&1
systemctl restart moodle-broker

code=000
for _ in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/mcp" || true)
  [[ $code == 401 ]] && break
  sleep 1
done
[[ $code == 401 ]] || { journalctl -u moodle-broker -n 20 --no-pager >&2; die "el broker no responde (HTTP $code)"; }

say "==> Comprobaciones de aislamiento"
FAILED=0
check() { # descripción comando...
  local msg=$1
  shift
  if "$@"; then printf '  ok    %s\n' "$msg"; else printf '  FALLA %s\n' "$msg"; FAILED=1; fi
}
# runuser en vez de sudo -u: no depende del sudo del sistema (en Ubuntu 25.10 es sudo-rs)
# y se fija la umask del agente, que es la que tendrán los archivos que deje de verdad.
as_agent() { runuser -u "$AGENT_USER" -- "$@"; }
as_svc() { runuser -u "$SVC_USER" -- "$@"; }
check "el agente no puede leer broker.env" as_agent test ! -r "$ETC/broker.env"
check "el agente no puede modificar el código" \
  as_agent test ! -w "$PREFIX/src/moodle_tasks/broker/approvals.py"
check "el agente no ve la copia congelada" as_agent test ! -r "$STATE/staging"
check "el agente puede dejar archivos en la bandeja de entrada" \
  as_agent sh -c "umask 0022 && touch '$SPOOL/inbox/.probe'"
check "el broker lee lo que deja el agente" as_svc test -r "$SPOOL/inbox/.probe"
rm -f "$SPOOL/inbox/.probe"
check "el agente puede entrar en la bandeja de salida" as_agent test -x "$SPOOL/outbox"
[[ $FAILED == 0 ]] || die "alguna comprobación falló; revisa los permisos antes de usar el broker"

say ""
say "Broker instalado y activo en 127.0.0.1:${PORT} (systemctl status moodle-broker)."
say "Siguiente paso: avisa al asistente para activar los trabajos de OpenClaw."
