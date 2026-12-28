FROM node:24-bookworm-slim AS base-ui
ARG BASE_UI_REVISION=88e2b6cacb4f304a508849404a5514d1b6542146
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
RUN npm install --ignore-scripts --no-audit --no-fund --no-save postcss@8.5.31
RUN curl --fail --silent --show-error --location \
    "https://codeload.github.com/FerrPOINT/services-base/tar.gz/${BASE_UI_REVISION}" \
    | tar -xz --strip-components=3 "services-base-${BASE_UI_REVISION}/base-modules/ui"
RUN node scripts/export-ssr.mjs --out /base-ui

FROM python:3.14-slim-bookworm
ARG SOURCE_REVISION
LABEL org.opencontainers.image.revision=$SOURCE_REVISION
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates fonts-dejavu-core libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pdlc/requirements.lock /tmp/requirements.lock
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --require-hashes -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY backend/ backend/
COPY gpt_researcher/ gpt_researcher/
COPY frontend/index.html frontend/scripts.js frontend/styles.css frontend/
COPY frontend/static/ frontend/static/
COPY frontend/vendor/ frontend/vendor/
COPY pdlc/app.py pdlc/auth.py pdlc/pdlc.css pdlc/
COPY pdlc/templates/ pdlc/templates/
COPY --from=base-ui /base-ui /app/pdlc/base-ui
RUN install -d -o 1001 -g 1001 /app/outputs
USER 1001:1001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "pdlc.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--ws-max-size", "65536"]
