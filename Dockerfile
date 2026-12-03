# SHOWREEL REFEITORIO — imagem Docker
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/app/data \
    APP_TIMEZONE=Europe/Lisbon \
    TZ=Europe/Lisbon

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY main.py .
COPY server ./server
COPY static ./static

# Base de dados SQLite, chave de sessão e cópias dos PDFs ficam aqui (volume persistente)
RUN mkdir -p /app/data
VOLUME ["/app/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)" || exit 1

CMD ["python", "main.py", "--host", "0.0.0.0", "--port", "8000"]
