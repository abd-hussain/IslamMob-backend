# The production server in one image. It holds no secret and none of your settings: those are the host's
# environment variables. How to run it: docs/hosting.md
ARG RUNTIME=production
FROM python:3.14-slim AS production

ENV ISLAMMOB_ENVIRONMENT=production \
    ISLAMMOB_FILES_DIR=/data/files \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/islammob
# Read page counts with the distribution's PDF tools, without a viewer.
RUN apt-get update && apt-get install -y --no-install-recommends qpdf \
    && rm -rf /var/lib/apt/lists/*
# The server runs as its own user. A disk mounted at /data must belong to it (number 10001).
RUN useradd --system --uid 10001 --no-create-home islammob \
    && mkdir -p /data/files && chown -R islammob /data
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && python -m pip uninstall -y --disable-pip-version-check pip
COPY app app
COPY migrations migrations
USER islammob

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s CMD ["python", "-m", "app.serve", "--check"]
CMD ["python", "-m", "app.serve"]

# A fresh Fly volume hides the image's /data. Only this variant starts with permission to fix its owner.
FROM production AS fly
USER root
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s CMD ["python", "-I", "-S", "/srv/islammob/app/volume.py", "--check"]
ENTRYPOINT ["python", "-I", "-S", "/srv/islammob/app/volume.py"]

FROM ${RUNTIME}
