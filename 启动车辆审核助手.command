#!/bin/bash
set -e

cd "$(dirname "$0")"

PYTHON=".venv/bin/python"

if [ ! -x "$PYTHON" ]; then
  echo "首次启动：正在创建 Python 环境……"
  python3 -m venv .venv
  "$PYTHON" -m pip install --upgrade pip
  "$PYTHON" -m pip install -r requirements.txt
  "$PYTHON" -m playwright install chromium
fi

if ! "$PYTHON" -c "import playwright" >/dev/null 2>&1; then
  echo "正在安装运行依赖……"
  "$PYTHON" -m pip install -r requirements.txt
  "$PYTHON" -m playwright install chromium
fi

exec "$PYTHON" vehicle_audit_gui.py
