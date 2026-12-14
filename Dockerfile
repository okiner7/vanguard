FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VANGUARD_DOCKER=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py vanguard.py cardinal.py announcements.py first_setup.py handlers.py ./
COPY FunPayAPI/ ./FunPayAPI/
COPY Utils/ ./Utils/
COPY locales/ ./locales/
COPY tg_bot/ ./tg_bot/

VOLUME ["/app/configs", "/app/logs", "/app/storage", "/app/plugins"]

CMD ["python", "main.py"]
