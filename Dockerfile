# Astro Session Downloader as a container, for a NAS (Synology, QNAP, Unraid, TrueNAS) or any
# always-on Linux box. See docker/README.md.
#
#   docker build -t astro-session-downloader .
FROM python:3.12-slim

# tzdata: the schedule (08:00) and which night a frame belongs to follow TZ, so it must be right.
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY asd ./asd

# /config: settings, history and logs. /frames: where the frames go (your NAS share).
# The page listens on every address and takes changes from other computers: inside a container
# every visit comes through Docker's network. Publish the port only on your home network.
ENV ASD_HOST=0.0.0.0 \
    ASD_CHANGES_FROM_LAN=1 \
    ASD_CONTAINER=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Etc/UTC
VOLUME ["/config", "/frames"]
EXPOSE 8090

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/state', timeout=4)"

CMD ["python", "-m", "asd", "--config", "/config/config.toml", "serve", "--no-browser"]
