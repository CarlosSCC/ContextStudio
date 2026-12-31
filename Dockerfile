FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install dependencies first for optimal Docker layer caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy source and install project
COPY README.md ./
COPY src ./src
COPY templates ./templates
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"
ENV CONTEXTSTUDIO_CONFIG_PATH="/app/config.yaml"

EXPOSE 8080

CMD ["uvicorn", "contextstudio.main:app", "--host", "0.0.0.0", "--port", "8080"]
