FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libcdio19 libdiscid0 ca-certificates python3 python3-paho-mqtt python3-aiohttp python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-ugly && rm -rf /var/lib/apt/lists/*
COPY ma_observer.py read_diagnostics.py metadata_recovery.py production_config.py companion.py drive_discovery.py app.py webdav.py integrity.py concurrent_diagnostic.py scheduler.py disc_state.py disc_session.py dynamic_webdav.py metadata_diagnostic.py wav_metadata.py metadata_cache.py artwork.py opensubsonic.py /app/
COPY fallback.jpg /app/fallback.jpg
COPY LICENSE /app/LICENSE
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/app/app.py"]
