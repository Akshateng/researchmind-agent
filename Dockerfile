FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.js ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/home/app DATABASE_PATH=/home/app/researchmind.db
RUN useradd -m -u 1000 app
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock && pip check
COPY agents.py tools.py pipeline.py auth.py api.py ./
COPY --from=ui /ui/dist ./frontend/dist
USER app
EXPOSE 7860
CMD ["python","-m","uvicorn","api:app","--host","0.0.0.0","--port","7860","--no-access-log"]
