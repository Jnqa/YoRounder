#!/bin/bash
cd "$(dirname "$0")" || exit 1
source ./_setup.sh
venv/bin/python -c "import tkinter" || fail "Установите Python с python.org вместе с Tk."
venv/bin/python desktop.py || fail "Не получилось открыть YoRounder."
