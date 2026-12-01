#!/usr/bin/env bash
# Crea (o recrea) los dos trabajos de OpenClaw: sincronización y avisos. Comandos
# deterministas, sin LLM. Por defecto quedan DESACTIVADOS; actívalos con --enable
# cuando el broker esté instalado.
#
#   deploy/openclaw-jobs.sh <id-de-chat-de-telegram> [--enable]
set -euo pipefail

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $# -ge 1 ]] || die "uso: $0 <id-de-chat-de-telegram> [--enable]"
CHAT=$1
[[ $CHAT =~ ^-?[0-9]+$ ]] || die "el id de chat debe ser numérico"
ENABLE=0
[[ ${2:-} == "--enable" ]] && ENABLE=1

RUN="${RUN:-$HOME/moodle-tasks/run}"
[[ -x $RUN ]] || die "no existe $RUN; ejecuta antes deploy/install-jobs.sh"
OPENCLAW="${OPENCLAW:-openclaw}"

job_id() { # nombre -> id (vacío si no existe)
  "$OPENCLAW" cron list --all 2>/dev/null | awk -v n="$1" '$2 == n || $3 == n {print $1; exit}'
}

create() { # nombre cron tiempo-límite descripción argv-json extra...
  local name=$1 cron=$2 limit=$3 desc=$4 argv=$5 old
  shift 5
  old=$(job_id "$name")
  [[ -z $old ]] || "$OPENCLAW" cron rm "$old" >/dev/null
  "$OPENCLAW" cron add --name "$name" --description "$desc" \
    --cron "$cron" --tz America/Guayaquil \
    --command-argv "$argv" --timeout-seconds "$limit" \
    --announce --channel telegram --to "$CHAT" \
    --declaration-key "$name" --disabled "$@" >/dev/null
}

create moodle-sync "*/30 * * * *" 600 \
  "Moodle -> Super Productivity (sin LLM). Silencioso salvo fallos." \
  "[\"$RUN\",\"sp-sync\"]"
create moodle-avisos "* * * * *" 60 \
  "Avisos de entrega a 60 y 10 min (sin LLM)." \
  "[\"$RUN\",\"remind\"]" --exact

if [[ $ENABLE == 1 ]]; then
  for name in moodle-sync moodle-avisos; do
    "$OPENCLAW" cron enable "$(job_id "$name")" >/dev/null
  done
  echo "Trabajos creados y activados."
else
  echo "Trabajos creados DESACTIVADOS. Actívalos con: $0 $CHAT --enable"
fi
