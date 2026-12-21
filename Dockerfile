# Image of the API (`api` service of deploy/docker-compose.yml).

# Only the uv binary is taken from this image; it never reaches the final image.
FROM ghcr.io/astral-sh/uv:0.11.7@sha256:240fb85ab0f263ef12f492d8476aa3a2e4e1e333f7d67fbdd923d00a506a516a AS uv

# Build stage: installs the locked production dependencies and the package into a virtualenv.
FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so this layer is reused while only the source changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Final stage: the same base image, the virtualenv and nothing else (no uv, no build files).
# The image holds no configuration or secrets: the settings arrive as environment variables.
FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
RUN groupadd --system --gid 10001 atalaya \
    && useradd --system --uid 10001 --gid atalaya --no-create-home --shell /usr/sbin/nologin atalaya \
    && mkdir /data \
    && chown atalaya:atalaya /data
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER atalaya
EXPOSE 8000
# 0.0.0.0 is the container's own interface: the port is never published, only `web` reaches it.
# --no-access-log: the access log records request paths (BR-SEC-006).
CMD ["uvicorn", "atalaya_core.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
