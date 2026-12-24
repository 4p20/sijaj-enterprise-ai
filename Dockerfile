# Stage 1: Build offline-first React + Vite + @fontsource SPA
FROM node:20-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Production Python 3.11 FastAPI Control Plane + Worker Download Portal
FROM python:3.11-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SIYAJ_DATA_DIR=/tmp/sijaj_data \
    PORT=7700

COPY gateway/requirements.txt /app/gateway/requirements.txt
RUN pip install --no-cache-dir -r /app/gateway/requirements.txt

COPY gateway/ /app/gateway/
COPY worker/ /app/worker/
COPY scripts/ /app/scripts/
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

EXPOSE 7700

CMD ["sh", "-c", "uvicorn gateway.app.main:app --host 0.0.0.0 --port ${PORT:-7700}"]
