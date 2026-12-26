FROM python:3.13-slim
# For PDF issues (WeasyPrint)
RUN apt-get update && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/venv UV_COMPILE_BYTECODE=1 PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
ARG UV_SYNC_ARGS=""
RUN uv sync --frozen $UV_SYNC_ARGS
ARG PII_MODEL=0
ENV PII_MODEL_DIR=/opt/pii-model
RUN if [ "$PII_MODEL" = 1 ]; then uv sync --frozen $UV_SYNC_ARGS --extra pii; fi
COPY . .
RUN if [ "$PII_MODEL" = 1 ]; then SECRET_KEY=build python manage.py pii_model fetch; fi
RUN SECRET_KEY=build python manage.py collectstatic --noinput \
 && useradd --create-home app \
 && install -d -o app -g app /media /private /view3d
USER app
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "3"]
