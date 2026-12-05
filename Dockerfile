# Container image for the Flask service (api/app.py).
FROM python:3.11-slim

# psycopg2-binary ships wheels, but keep build tooling minimal + reproducible.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install deps first so the layer caches across code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# gunicorn serves the WSGI app; 3 workers is fine for this service.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "120", "api.app:app"]
