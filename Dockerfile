# syntax=docker/dockerfile:1
# Production image: multi-stage, slim Python base, pinned anker-solix-api
# version (see pyproject.toml / requirements.txt), non-root user,
# HEALTHCHECK against the token-authenticated API health endpoint.
# No secrets are baked in: everything secret comes from .env at run time.
# Runtime data lives in /app/data (chmod 700). Note: the library's auth
# cache defaults to its package location with a tmpdir fallback; in this
# non-root image the writable fallback applies, so the login-token cache
# is ephemeral to the container and the poller re-authenticates on
# restart. The cache is never committed or logged either way.

FROM python:3.13-slim AS builder

# git is required ONLY at build time, to install anker-solix-api from its
# git tag (no PyPI package exists; upstream states none is planned).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY pyproject.toml requirements.txt README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --prefix=/install .

FROM python:3.13-slim AS runtime

# Explicit container-scoped opt-in: the API binds all interfaces INSIDE
# the container so the published port works. The bare-install default is
# localhost-only (127.0.0.1); see docs/configuration.md. The container
# boundary + published-port mapping is what controls exposure here.
ENV API_HOST=0.0.0.0
ENV PYTHONUNBUFFERED=1
ENV PATH=/usr/local/bin:$PATH

RUN useradd --system --uid 10001 --home-dir /app \
        --shell /usr/sbin/nologin solix2nut \
    && mkdir -p /app/data \
    && chown solix2nut:solix2nut /app/data \
    && chmod 700 /app/data

COPY --from=builder /install /usr/local

USER solix2nut
WORKDIR /app
VOLUME ["/app/data"]
EXPOSE 8080

# The API requires the bearer token on every endpoint, including /health,
# so the check reads API_TOKEN from the container env. With no token
# configured the check reports unhealthy by design: set API_TOKEN in
# .env before relying on the health status.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request; req=urllib.request.Request('http://127.0.0.1:8080/health', headers={'Authorization': 'Bearer ' + os.environ.get('API_TOKEN','')}); urllib.request.urlopen(req, timeout=5)"

# Runs the poller + read-only HTTP API (incl. MCP over Streamable HTTP)
# in one process. The stdio MCP server is a separate invocation
# (see README); it is not started by this image.
CMD ["solix2nut", "run"]
