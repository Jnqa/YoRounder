# Telegram-бот для создания видеокружков

Нужен Python 3.11+. FFmpeg ставить не нужно: он идёт вместе с зависимостями (`imageio-ffmpeg`).

## Установка

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Запуск

Задайте токен, полученный у BotFather, и запустите бота:

```powershell
$env:BOT_TOKEN = "ваш_токен_от_BotFather"
.\.venv\Scripts\python.exe bot.py
```

## Docker

Скопируйте `.env.example` в `.env` и укажите BOT-токен.
Затем запустите бота:

```powershell
docker compose up -d --build
```

Остановить бота:

```powershell
docker compose down
```

Чтобы отправить кружки из папки `input`, выполните однократную обработку:

```powershell
docker compose run --rm sender
```


---
# Mac

Подробная инструкция для пользователя — в файле [Инструкция.md](Инструкция.md).

Кратко: установить Python с python.org, снять карантин (`xattr -dr com.apple.quarantine <папка>`),
запустить `run_server.command` (бот) или `run.command` (отправка из `input`).
Токен и ID спросят при первом запуске и сохранят в `.env`.

Команды бота: `/start`, `/id` (показывает Telegram ID).
