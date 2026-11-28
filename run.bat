@echo off
chcp 65001 > nul
cd /d "%~dp0"

:: Если папка venv еще не создана — ставим окружение и зависимости
if not exist "venv" (
    echo [1/3] Создание виртуального окружения Python...
    python -m venv venv
    
    echo [2/3] Установка необходимых библиотек...
    call venv\Scripts\activate.bat
    python -m pip install --upgrade pip
    pip install -r requirements.txt
) else (
    call venv\Scripts\activate.bat
)

echo [3/3] Запуск скрипта...
python sender.py

echo.
echo Работа завершена.
pause
