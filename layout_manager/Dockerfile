# https://contributors.home-assistant.io/apps/guides/dockerfile/
ARG BUILD_FROM=ghcr.io/home-assistant/base:3.23
FROM ${BUILD_FROM}

# Python and aiohttp straight from Alpine: no pip, nothing to compile
RUN apk add --no-cache python3 py3-aiohttp tzdata \
    && python3 -c "import aiohttp"

COPY app /app

CMD ["python3", "-u", "/app/main.py"]

LABEL \
    io.hass.type="app" \
    org.opencontainers.image.title="Home Assistant App: Layout Manager" \
    org.opencontainers.image.description="Backs up, tidies, groups and restores Home Assistant dashboards, sidebar and card resources." \
    org.opencontainers.image.source="https://github.com/Sanfeld/home-assistant-apps" \
    org.opencontainers.image.licenses="MIT"
