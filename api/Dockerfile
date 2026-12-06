FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first: this layer is reused as long as requirements.txt does not change
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py models.py repository.py live.py ./

# Do not run as root
RUN useradd --create-home --uid 10001 api
USER api

# Cloud Run provides the port in $PORT (8080 by default); exec so uvicorn receives stop signals
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]