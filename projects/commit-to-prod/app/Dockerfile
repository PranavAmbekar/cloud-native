# syntax=docker/dockerfile:1.7
# ---- build: install dependencies into a virtualenv ----
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
COPY requirements.txt .
RUN /venv/bin/pip install -r requirements.txt

# ---- runtime: small image, non-root user, no build tools ----
FROM python:3.12-slim
ARG APP_VERSION=dev
ARG GIT_SHA=dev
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src \
    APP_VERSION=$APP_VERSION GIT_SHA=$GIT_SHA
LABEL org.opencontainers.image.source="https://github.com/PranavAmbekar/cloud-native" \
      org.opencontainers.image.revision=$GIT_SHA \
      org.opencontainers.image.version=$APP_VERSION
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /venv /venv
COPY src /app/src
USER 10001
EXPOSE 8080
# --timeout-graceful-shutdown bounds the drain; it must be shorter than
# terminationGracePeriodSeconds minus the preStop sleep in the chart.
CMD ["uvicorn", "aipulse.main:app", "--host", "0.0.0.0", "--port", "8080", \
     "--no-access-log", "--timeout-graceful-shutdown", "20"]
