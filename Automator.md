
Делаем приложение для запуска двойным кликом (Automator)

В macOS есть встроенная программа Automator — она позволяет превратить скрипт в обычное приложение .app, которое не требует chmod и запускается двойным кликом как любая программа на Mac.
Как собрать приложение (делается один раз):
1. Откройте на Mac стандартную программу Automator (через поиск Spotlight: Cmd + Пробел → Automator).
2. Нажмите Новый документ → выберите тип Программа (Application) → Выбрать.
3. В поиске действий слева найдите Запустить shell-скрипт (Run Shell Script) и перетащите его в правое окно.
4. В выпадающем списке Оболочка выберите /bin/bash.
5. Вставьте в окно следующий код (заменив путь на реальный путь к вашей папке, например ~/Desktop/tg_bot):

```bash
cd "$HOME/Desktop/YoRounder"

if [ ! -x "venv/bin/python" ]; then
    osascript -e 'display notification "Идет первичная настройка, подождите 1–2 минуты..." with title "Telegram Кружки"'
    rm -rf "venv"
    python3 -m venv venv
    venv/bin/python -m pip install --upgrade pip
    venv/bin/python -m pip install -r requirements.txt
fi

venv/bin/python sender.py
```

6. Нажмите Cmd + S и сохраните файл прямо в папку с ботом под названием Отправить кружки.app (или на Рабочий стол).
