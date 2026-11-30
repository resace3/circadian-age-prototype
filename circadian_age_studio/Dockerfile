# Plain Python base (no build.yaml on purpose: see DOCS.md "Build notes").
ARG BUILD_FROM=python:3.12-slim-bookworm
FROM ${BUILD_FROM}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 CAS_DATA=/data CAS_HA_CONFIG=/homeassistant \
    CAS_VERSION=1.1.1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /app
COPY app/ /app/
COPY tests/ /app/tests/
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8099", "--workers", "1", "--no-access-log"]
