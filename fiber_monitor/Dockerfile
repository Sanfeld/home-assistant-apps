# https://contributors.home-assistant.io/apps/guides/dockerfile/
ARG BUILD_FROM=ghcr.io/home-assistant/base:3.23
FROM ${BUILD_FROM}

ARG SPEEDTEST_VERSION=1.2.0

# Python from Alpine, paho-mqtt 2.x from PyPI (Alpine only ships 1.6).
# ping from iputils gives the summary line we parse (rtt min/avg/max/mdev).
RUN apk add --no-cache python3 py3-pip iputils curl \
    && pip3 install --no-cache-dir --break-system-packages "paho-mqtt>=2.0,<3" \
    && python3 -c "import paho.mqtt.client as m; m.CallbackAPIVersion"

# Official Ookla Speedtest CLI (static binary, works on Alpine)
RUN case "$(apk --print-arch)" in \
        x86_64)  ST_ARCH="x86_64" ;; \
        aarch64) ST_ARCH="aarch64" ;; \
        *) echo "Unsupported arch: $(apk --print-arch)" && exit 1 ;; \
    esac \
    && curl -fsSL -o /tmp/speedtest.tgz \
       "https://install.speedtest.net/app/cli/ookla-speedtest-${SPEEDTEST_VERSION}-linux-${ST_ARCH}.tgz" \
    && tar -xzf /tmp/speedtest.tgz -C /usr/local/bin speedtest \
    && chmod +x /usr/local/bin/speedtest \
    && rm /tmp/speedtest.tgz

COPY app /app

CMD ["python3", "-u", "/app/monitor.py"]

LABEL \
    io.hass.type="app" \
    org.opencontainers.image.title="Home Assistant App: Fiber Line Monitor" \
    org.opencontainers.image.description="Speed tests, latency and packet-loss tracking, public IP change tracking, and an outage log for your internet line." \
    org.opencontainers.image.source="https://github.com/Sanfeld/home-assistant-apps" \
    org.opencontainers.image.licenses="MIT"
