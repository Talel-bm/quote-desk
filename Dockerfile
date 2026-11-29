# QuoteDesk as one image (adapted from CoverageCheck's Step 10).
# Stage 1 builds the React app (Node only at build time). Stage 2 is the Python app: it
# builds the synthetic world and cleans it AT BUILD TIME, so boot does no generation
# (SPEC Step 3 / 10). uvicorn serves the API and web/dist on one port.

FROM node:26-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
# LightGBM needs the OpenMP runtime
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
# Hugging Face runs the container as uid 1000
RUN useradd -m -u 1000 user && mkdir /app && chown user:user /app
USER user
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    QUOTEDESK_DATA_DIR=/app/data/generated \
    LLM_PROVIDER=claude
# VERSIO[N]: the commit id written by deploy/space.py (a pattern, so a local build works)
COPY --chown=user .python-version pyproject.toml uv.lock README.md VERSIO[N] ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=user src ./src
RUN uv sync --frozen --no-dev
COPY --chown=user data/raw ./data/raw
COPY --chown=user policy ./policy
COPY --chown=user docs/policy ./docs/policy
COPY --chown=user evals ./evals
# the data the app reads: same seed, same world, every build
RUN uv run --no-sync quote-desk generate \
    && uv run --no-sync quote-desk clean \
    && uv run --no-sync quote-desk forge-train \
    && uv run --no-sync quote-desk onboard-quebec
COPY --chown=user --from=web /web/dist ./web/dist
ENV PATH=/app/.venv/bin:$PATH \
    HOST=0.0.0.0 \
    PORT=7860
EXPOSE 7860
CMD ["quote-desk", "serve"]
