#!/usr/bin/env bash
# Túnel de resolución: expone ESTE PC como SOCKS5 dentro de la VM por SSH inverso.
#
#   ./scripts/pc-proxy.sh start     # levanta SOCKS local + túnel a la VM
#   ./scripts/pc-proxy.sh status    # comprueba ambos y la IP de salida
#   ./scripts/pc-proxy.sh stop
#
# En la VM queda un proxy en 127.0.0.1:$PORT que sale por la IP de este PC.
# Sirve para probar bloqueos por IP; ojo: los CDN con token atado a IP
# (dood, mixdrop, streamwish) obligan a reproducir también por el túnel,
# así que NO ahorra ancho de banda en esos casos.
#
# Variables: KINORA_VM, KINORA_SSH_KEY, KINORA_PC_PROXY_PORT (10808),
#            KINORA_PC_PROXY_DIR (tmp), KINORA_PC_PROXY_PY (intérprete).
set -u

VM="${KINORA_VM:?define KINORA_VM (ej. ubuntu@tu-vm)}"
KEY="${KINORA_SSH_KEY:?define KINORA_SSH_KEY (ruta de tu clave SSH)}"
PORT="${KINORA_PC_PROXY_PORT:-10808}"
DIR="${KINORA_PC_PROXY_DIR:-${TMPDIR:-/tmp}/kinora-pc-proxy}"
SOCKS_PID="$DIR/socks.pid"
SSH_PID="$DIR/ssh.pid"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# En Windows `python3` suele ser el alias de la Store (falla); se valida que arranque.
py() {
  if [ -n "${KINORA_PC_PROXY_PY:-}" ]; then echo "$KINORA_PC_PROXY_PY"; return; fi
  local cand
  for cand in python python3 py; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys' >/dev/null 2>&1; then
      echo "$cand"
      return
    fi
  done
  echo python
}

alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

status() {
  alive "$SOCKS_PID" && echo "socks5  OK  pid $(cat "$SOCKS_PID") (127.0.0.1:$PORT)" || echo "socks5  --  detenido"
  alive "$SSH_PID" && echo "túnel   OK  pid $(cat "$SSH_PID") (VM:$PORT)" || echo "túnel   --  detenido"
  local ip
  ip=$(ssh -i "$KEY" -o StrictHostKeyChecking=no -o ConnectTimeout=8 "$VM" \
        "curl -sS -m 10 -x socks5h://127.0.0.1:$PORT https://api.ipify.org" 2>/dev/null)
  echo "salida  ${ip:-sin respuesta}"
}

start() {
  mkdir -p "$DIR"
  if alive "$SOCKS_PID"; then
    echo "socks5 ya estaba arriba (pid $(cat "$SOCKS_PID"))"
  else
    KINORA_PC_PROXY_PORT="$PORT" "$(py)" "$ROOT/scripts/pc_socks5.py" >"$DIR/socks.log" 2>&1 &
    echo $! >"$SOCKS_PID"
    sleep 1
  fi
  if alive "$SSH_PID"; then
    echo "túnel ya estaba arriba (pid $(cat "$SSH_PID"))"
  else
    ssh -i "$KEY" -o StrictHostKeyChecking=no -o ExitOnForwardFailure=yes \
      -o ServerAliveInterval=20 -N -R "$PORT:127.0.0.1:$PORT" "$VM" >"$DIR/ssh.log" 2>&1 &
    echo $! >"$SSH_PID"
    sleep 2
  fi
  status
}

stop() {
  for file in "$SSH_PID" "$SOCKS_PID"; do
    if alive "$file"; then
      pid=$(cat "$file")
      kill "$pid" 2>/dev/null
      echo "detenido pid $pid"
    fi
    rm -f "$file"
  done
  # La VM no debe quedar escuchando el puerto si el túnel murió mal.
  ssh -i "$KEY" -o StrictHostKeyChecking=no -o ConnectTimeout=8 "$VM" \
    "ss -ltn 2>/dev/null | grep -q ':$PORT ' && echo 'aviso: la VM aún escucha $PORT'" 2>/dev/null
  echo "listo"
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "uso: $0 {start|stop|status}" >&2; exit 2 ;;
esac
