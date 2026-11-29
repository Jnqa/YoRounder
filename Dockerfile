FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Зависимости отдельным слоем: пересобираются только при изменении requirements.txt
# (ffmpeg отдельно ставить не нужно — он идёт внутри imageio-ffmpeg)
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY common.py encoder.py bot.py sender.py ./

# Обычный пользователь вместо root; input/archive/temp создаём заранее
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/input /app/archive /app/temp \
    && chown -R app:app /app
USER app

# По умолчанию — бот (режим «сервер»). Отправку из input запускает сервис sender из compose.
CMD ["python", "bot.py"]
