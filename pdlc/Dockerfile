FROM python:3.14-slim-bookworm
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
COPY --from=base-ui / /app/pdlc/base-ui
RUN install -d -o 1001 -g 1001 /app/outputs
ARG SOURCE_REVISION
ARG BASE_UI_REVISION=d138d38ea6aa9462979c638fbc79b126765bd751
LABEL org.opencontainers.image.source=https://github.com/FerrPOINT/gpt-researcher \
      org.opencontainers.image.revision=$SOURCE_REVISION pdlc.base-ui.revision=$BASE_UI_REVISION
USER 1001:1001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "pdlc.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--ws-max-size", "65536"]
