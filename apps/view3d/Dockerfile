# Prepares the data of the 3D view. Never runs on the web server, see README.
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends gdal-bin chromium && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/venv PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 HOME=/tmp
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups --group view3d
RUN useradd --uid 1000 app
USER app
ENTRYPOINT ["python", "manage.py"]
