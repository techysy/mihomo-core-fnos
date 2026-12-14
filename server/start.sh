#!/usr/bin/env bash
# Mihomo Core — Standalone Server launcher (Linux / macOS)
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
export MIHOMO_DATA_DIR="${MIHOMO_DATA_DIR:-${HOME}/.mihomo-core}"
export MIHOMO_MANAGE_CORE="${MIHOMO_MANAGE_CORE:-1}"
export MIHOMO_INSTALL_CHANNEL="${MIHOMO_INSTALL_CHANNEL:-server}"
export MIHOMO_BIND_HOST="${MIHOMO_BIND_HOST:-0.0.0.0}"
export MIHOMO_ALLOW_LAN="${MIHOMO_ALLOW_LAN:-1}"
export MIHOMO_PROXY_PORT="${MIHOMO_PROXY_PORT:-7890}"
export MIHOMO_API_PORT="${MIHOMO_API_PORT:-9090}"
export MIHOMO_STATUS_PORT="${MIHOMO_STATUS_PORT:-9092}"

PID_FILE="${MIHOMO_DATA_DIR}/status.pid"
LOG_FILE="${MIHOMO_DATA_DIR}/mihomo.log"

command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 is required (>= 3.7)" >&2; exit 1; }
mkdir -p "${MIHOMO_DATA_DIR}"

cmd="${1:-run}"

case "${cmd}" in
  run|fg|foreground)
    exec python3 "${APP_DIR}/status_server.py" --manage-core
    ;;
  start)
    if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
      echo "mihomo-core is already running (pid $(cat "${PID_FILE}"))"
      exit 0
    fi
    nohup python3 "${APP_DIR}/status_server.py" --manage-core >>"${LOG_FILE}" 2>&1 &
    echo $! > "${PID_FILE}"
    echo "mihomo-core started (pid $!, status=http://127.0.0.1:${MIHOMO_STATUS_PORT})"
    ;;
  stop)
    if [ -f "${PID_FILE}" ]; then
      pid="$(cat "${PID_FILE}" | tr -dc '0-9')"
      if [ -n "${pid}" ] && kill -0 "${pid}" 2>/dev/null; then
        kill "${pid}" 2>/dev/null || true
        for _ in 1 2 3 4 5 6; do
          kill -0 "${pid}" 2>/dev/null || break
          sleep 1
        done
        kill -0 "${pid}" 2>/dev/null && kill -9 "${pid}" 2>/dev/null || true
      fi
      rm -f "${PID_FILE}"
    fi
    echo "mihomo-core stopped"
    ;;
  restart)
    "$0" stop
    sleep 1
    "$0" start
    ;;
  status)
    if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}" | tr -dc '0-9')" 2>/dev/null; then
      echo "running (pid $(cat "${PID_FILE}"))"
      python3 "${APP_DIR}/mihomoctl" --data-dir "${MIHOMO_DATA_DIR}" status || true
      exit 0
    fi
    echo "stopped"
    exit 1
    ;;
  ctl)
    shift
    exec python3 "${APP_DIR}/mihomoctl" --data-dir "${MIHOMO_DATA_DIR}" "$@"
    ;;
  *)
    echo "Usage: $0 {run|start|stop|restart|status|ctl <args>}"
    exit 2
    ;;
esac
