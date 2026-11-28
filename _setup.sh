#!/bin/bash
# Общая подготовка для run.command и run_server.command (подключается через source).
# Ищет подходящий Python (3.11+), создаёт окружение venv и ставит зависимости.

fail() {
    echo ""
    echo "[ОШИБКА] $1"
    echo ""
    read -r -p "Нажмите Enter, чтобы закрыть окно..."
    exit 1
}

py_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

PY=""
for cand in \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /usr/bin/python3
do
    [ -x "$cand" ] || continue
    # Заглушку /usr/bin/python3 не трогаем, если не стоят Command Line Tools (иначе всплывёт окно установки Xcode)
    if [ "$cand" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if py_ok "$cand"; then
        PY="$cand"
        break
    fi
done

if [ -z "$PY" ]; then
    fail "Не найден Python версии 3.11 или новее.
Скачайте и установите его (обычный установщик, везде «Продолжить»):
https://www.python.org/downloads/macos/
После установки запустите этот файл снова."
fi

if [ ! -x "venv/bin/python" ] || ! cmp -s requirements.txt venv/.requirements.installed; then
    echo "Первая настройка, это займёт 1–2 минуты. Нужен интернет..."
    if [ ! -x "venv/bin/python" ]; then
        rm -rf venv
        "$PY" -m venv venv || fail "Не удалось создать окружение Python."
    fi
    venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt \
        || fail "Не удалось установить компоненты. Проверьте интернет и запустите файл снова."
    cp requirements.txt venv/.requirements.installed
    echo "Готово."
    echo ""
fi
