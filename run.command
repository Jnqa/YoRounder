#!/bin/bash
cd "$(dirname "$0")" || exit 1
source ./_setup.sh

echo "Отправляю видео из папки input..."
echo ""
venv/bin/python sender.py

echo ""
echo "Работа завершена."
read -r -p "Нажмите Enter, чтобы закрыть окно..."
