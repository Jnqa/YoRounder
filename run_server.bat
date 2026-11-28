@echo off
chcp 65001 > nul
title Telegram Video-Note Bot Server
cd /d "%~dp0"

:: Проверяем или создаем виртуальное окружение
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

:loop
echo [3/3] Запуск Telegram-бота...
python bot.py

echo.
echo [!] Бот остановился или произошла ошибка. Перезапуск через 5 секунд...
echo Для полного закрытия закройте это окно или нажмите Ctrl+C.
timeout /t 5 /nobreak > nul
goto loop
