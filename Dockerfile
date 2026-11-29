FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
RUN pip install --no-cache-dir uv==0.11.28 && useradd --no-log-init --uid 1000 --create-home app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1 PATH=/app/.venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen
# ponytail: uid 1000 fits the first user on most Linux hosts; pass --user to docker compose run for another uid
USER app
