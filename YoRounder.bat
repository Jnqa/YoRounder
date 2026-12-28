@echo off
chcp 65001 > nul
cd /d "%~dp0"
if exist "dist\YoRounder.exe" (
    start "" "dist\YoRounder.exe"
    exit /b
)
if not exist "venv\Scripts\python.exe" python -m venv venv
if not exist "venv\Scripts\python.exe" goto error
venv\Scripts\python.exe -c "import aiogram, imageio_ffmpeg, dotenv, tkinter, tkinterdnd2, PIL" 2>nul
if errorlevel 1 venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto error
venv\Scripts\python.exe desktop.py
if not errorlevel 1 exit /b
:error
echo Установите Python 3.12 с python.org и проверьте подключение к интернету.
pause
