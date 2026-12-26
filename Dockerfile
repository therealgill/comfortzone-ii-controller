# ComfortZone II controller: cz2 (Perl, serial/TCP to the panel) + Python
# web UI, automation engine and optional MQTT bridge, in one container.
#
# cz2 is by Ron Isaacson, https://github.com/ronisaacson/cz2, MIT License. It does all the
# talking to the panel. It is downloaded here, not copied into this repository, and its LICENSE
# stays in the image at /opt/cz2/LICENSE. See THIRD_PARTY_NOTICES.md for the full credits.
FROM debian:bookworm-slim

LABEL org.opencontainers.image.title="ComfortZone II controller" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.description="Web UI, API and automation for a Carrier ComfortZone II panel. Includes cz2 by Ron Isaacson (MIT), https://github.com/ronisaacson/cz2"

ARG CZ2_REPO=https://github.com/ronisaacson/cz2
# Pinned to a known commit so rebuilds are reproducible. Update deliberately.
ARG CZ2_REF=82212f4928367f2f97a7d3462f7dc2ad7f9d80db

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git perl python3 python3-venv python3-pip \
      libdata-parsebinary-perl libdigest-crc-perl libio-termios-perl \
      libjson-perl libparams-validate-perl \
    && git clone "$CZ2_REPO" /opt/cz2 \
    && git -C /opt/cz2 checkout --quiet "$CZ2_REF" \
    && rm -rf /opt/cz2/.git \
    # Faster, more patient retries. Device 9 (outdoor/air handler, tables 9.x) only answers
    # about one request in four on this bus. The stock library waits for 5 unrelated frames and
    # sleeps 3 s before re-sending (a full status read took 100 s or more) and gives up after 5
    # tries. Retry after 2 frames and 0.3 s, up to 100 times. Fail the build if the library
    # changed and these edits no longer apply.
    && F=/opt/cz2/lib/Carrier/ComfortZoneII/Interface.pm \
    && [ "$(grep -c '^  for (1\.\.5) {$' "$F")" = 2 ] && grep -q '^      sleep 3;$' "$F" \
    && sed -i '0,/^  for (1\.\.5) {$/s//  for (1..2) {/; s/^  for (1\.\.5) {$/  for (1..100) {/; s/^      sleep 3;$/      select(undef,undef,undef,0.3);/' "$F" \
    && grep -q '^  for (1\.\.2) {$' "$F" && grep -q '^  for (1\.\.100) {$' "$F" && grep -q 'select(undef,undef,undef,0.3)' "$F" \
    && apt-get purge -y git && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

COPY app/ /srv/app/
COPY CHANGELOG.md LICENSE THIRD_PARTY_NOTICES.md /srv/

# Defaults to root so the serial device is readable. To run unprivileged, set
# `user: "99:100"` and `group_add` for the device's group in docker-compose.yml
# (see README). /data is owned by Unraid's nobody:users either way.
RUN mkdir -p /config /data && chown 99:100 /data && chmod 755 /data

ENV CZ2_BIN=/opt/cz2/cz2 \
    CONFIG_PATH=/config/config.yaml \
    STATE_PATH=/data/state.json \
    WEB_PORT=8080 \
    READ_ONLY=true

EXPOSE 8080
VOLUME ["/config", "/data"]
HEALTHCHECK --interval=60s --timeout=5s --start-period=120s --retries=3 \
  CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=4).status==200 else 1)"

CMD ["/opt/venv/bin/python", "-m", "app.main"]
