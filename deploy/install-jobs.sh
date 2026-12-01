#!/usr/bin/env bash
# Instala los comandos `moodle-tasks` (sp-sync, remind) para el usuario que corre OpenClaw.
# No necesita sudo y no toca ningún secreto de Moodle: solo la clave local del broker.
#
#   deploy/install-jobs.sh <repo-o-bundle> <commit-de-40-caracteres>
set -euo pipefail

BROKER_PORT="${BROKER_PORT:-18765}"
HOME_DIR="${HOME:?}"
DEST="${DEST:-$HOME_DIR/moodle-tasks}"
CONF="${CONF:-$HOME_DIR/.config/moodle-tasks}"
STATE_DIR="${STATE_DIR:-$HOME_DIR/.local/state/moodle-tasks}"
SP_DIR="${SP_DIR:-$HOME_DIR/superproductivity-mcp-offline}"

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $# -eq 2 ]] || die "uso: $0 <repo-o-bundle> <commit>"
SRC=$1
COMMIT=$2
[[ $COMMIT =~ ^[0-9a-f]{40}$ ]] || die "el commit debe ser un hash completo de 40 caracteres"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git clone --quiet "$SRC" "$WORK/src"
git -C "$WORK/src" -c advice.detachedHead=false checkout --quiet "$COMMIT"
[[ $(git -C "$WORK/src" rev-parse HEAD) == "$COMMIT" ]] || die "el commit no coincide"

mkdir -p "$DEST" "$CONF" "$STATE_DIR"
chmod 0700 "$CONF" "$STATE_DIR"
rm -rf "$DEST/src"
mkdir -p "$DEST/src"
cp -r "$WORK/src/moodle_tasks" "$DEST/src/moodle_tasks"
find "$DEST/src" -name '__pycache__' -prune -exec rm -rf {} +
python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install --quiet --require-hashes --no-deps -r "$WORK/src/deploy/requirements.txt"

if [[ ! -f $CONF/jobs.env ]]; then
  KEY=$("$DEST/venv/bin/python" -c 'import secrets; print(secrets.token_hex(32))')
  umask 077
  cat >"$CONF/jobs.env" <<EOF
BROKER_URL=http://127.0.0.1:${BROKER_PORT}/mcp
BROKER_BEARER_TOKEN=${KEY}
SP_MCP_DIST=${SP_DIR}/dist/main.js
SP_ENV_FILE=${SP_DIR}/.env
STATE_PATH=${STATE_DIR}/state.json
COURSES_TOML=${CONF}/courses.toml
MOODLE_URL=https://aulasvirtuales.epn.edu.ec
EOF
  echo "Creado $CONF/jobs.env (clave nueva del broker)."
else
  echo "$CONF/jobs.env ya existe; no se toca."
fi
chmod 0600 "$CONF/jobs.env"

if [[ ! -f $CONF/courses.toml ]]; then
  printf 'folder = "EPN"\ntimezone = "America/Guayaquil"\nignore = []\n\n[projects]\n' >"$CONF/courses.toml"
  echo "Creado $CONF/courses.toml (edítalo para mapear cursos a proyectos existentes)."
fi

cat >"$DEST/run" <<'EOF'
#!/bin/sh
# Lanza moodle-tasks con la configuración de jobs.env. Salida: contrato de OpenClaw.
set -a
. "$HOME/.config/moodle-tasks/jobs.env"
set +a
export PYTHONPATH="$HOME/moodle-tasks/src" PYTHONDONTWRITEBYTECODE=1
exec "$HOME/moodle-tasks/venv/bin/python" -m moodle_tasks "$@"
EOF
chmod 0755 "$DEST/run"
echo "Instalado en $DEST (commit $COMMIT). Prueba: $DEST/run remind --test"
