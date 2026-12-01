FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    cdparanoia libcdio-dev libcdio-paranoia-dev libcdio-cdda-dev \
    gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-ugly \
    python3 python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
    gcc libc6-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*
COPY probe.py /app/probe.py
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/app/probe.py"]
