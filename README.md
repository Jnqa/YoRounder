# Telegram-бот для создания видеокружков

`run_server.bat` - запуск в классическом режиме: отправлеям видео боту, в ответ получаем кружок.
`run.bat` - обрабатывает и отправляет все видео из папки `input`. ID получателся прописывается в `.env`. 

> За автоочистку отвечает переменная `AUTOCLEAN` в `sender.py`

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

```.env:
BOT_TOKEN=123456789:AAH...
TARGET_CHAT_ID=твой_id
```

Затем запустите бота:

```powershell
docker compose up -d --build        # бот (режим «сервер»), перезапускается сам
docker compose logs -f bot          # посмотреть логи
docker compose run --rm sender      # отправить всё из ./input (после отправки видео уходят в ./archive)
docker compose down                 # остановить бота
```


---
# Mac

Подробная инструкция для пользователя — в файле [Инструкция.md](Инструкция.md).

Кратко: установить Python с python.org, снять карантин (`xattr -dr com.apple.quarantine <папка>`),
запустить `run_server.command` (бот) или `run.command` (отправка из `input`).
Токен и ID спросят при первом запуске и сохранят в `.env`.

Команды бота: `/start`, `/id` (показывает Telegram ID).
