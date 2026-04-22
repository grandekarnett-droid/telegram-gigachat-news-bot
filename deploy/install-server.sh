#!/usr/bin/env bash
# Запуск на сервере из корня проекта:  bash deploy/install-server.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Установите Python 3.10+: sudo apt install python3 python3-venv"
  exit 1
fi
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install --no-cache-dir -r requirements.txt
echo "Готово. Создайте .env из .env.example, затем см. DEPLOY.txt (systemd)."
