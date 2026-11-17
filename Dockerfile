FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATHWAY_DATABASE=/app/deploy/demo.sqlite3 \
    PATHWAY_KNOWLEDGE_ADMIN_DATABASE=/tmp/knowledge-admin.sqlite3

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY pathway_generator ./pathway_generator
COPY data ./data
COPY deploy ./deploy

EXPOSE 10000
CMD ["sh", "-c", "uvicorn pathway_generator.app:app --host 0.0.0.0 --port ${PORT:-10000}"]
