# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir "uv>=0.5,<1"
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Chromium for the application agent (Playwright). Set INSTALL_BROWSER=0 for images that
# never run browser automation, such as the beat scheduler.
ARG INSTALL_BROWSER=1
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN if [ "$INSTALL_BROWSER" = "1" ]; then \
      .venv/bin/playwright install --with-deps chromium && chmod -R a+rx /ms-playwright; fi

COPY . .
RUN uv sync --frozen --no-dev && useradd --create-home --uid 10001 app \
    && mkdir -p /app/data/uploads && chown -R app /app/data
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
