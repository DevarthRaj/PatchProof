FROM python:3.11-slim-bookworm

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    REPLAY=0

COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY app/ app/
COPY demo_site/ demo_site/
COPY templates/ templates/
COPY static/ static/
COPY vendor/ vendor/
COPY cache/accessible-university.json cache/accessible-university.json

RUN useradd --create-home patchproof && mkdir -p data && chown -R patchproof:patchproof data cache
USER patchproof
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-10000}\""]
