FROM node:24-slim AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src src
COPY frontend/index.html frontend/vite.config.js frontend/tsconfig.json ./
RUN npm run build

FROM python:3.14-slim
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend backend
COPY scripts/manage_staff.py scripts/retention.py scripts/ai_report.py scripts/partner.py scripts/
COPY reference reference
COPY --from=web /build/dist frontend/dist
CMD ["python","-m","uvicorn","backend.main:app","--host","0.0.0.0","--port","8765","--no-access-log"]
