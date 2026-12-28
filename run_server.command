#!/bin/bash
cd "$(dirname "$0")" || exit 1
source ./_setup.sh

while true; do
    venv/bin/python bot.py
    code=$?

    if [ "$code" -eq 2 ]; then
        # Telegram не принял токен — перезапуск не поможет
        echo ""
        read -r -p "Нажмите Enter, чтобы закрыть окно..."
        exit 1
    fi

    echo ""
    echo "[!] Бот остановился. Перезапуск через 5 секунд..."
    echo "    Чтобы выключить бота полностью — просто закройте это окно."
    sleep 5
done
