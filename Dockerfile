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
COPY LICENSE THIRD-PARTY-NOTICES.txt ./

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

# The page's port is 8090 unless changed in the settings; the app writes the one it uses to
# /config/.page-token, so the check follows it.
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; p=open('/config/.page-token').read().split()[0]; urllib.request.urlopen('http://127.0.0.1:%s/api/state' % p, timeout=4)"

CMD ["python", "-m", "asd", "--config", "/config/config.toml", "serve", "--no-browser"]
