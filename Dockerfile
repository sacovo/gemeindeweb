FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/venv UV_COMPILE_BYTECODE=1 PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
ARG UV_SYNC_ARGS=""
RUN uv sync --frozen $UV_SYNC_ARGS
COPY . .
RUN SECRET_KEY=build python manage.py collectstatic --noinput \
 && useradd --create-home app
USER app
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "3"]
