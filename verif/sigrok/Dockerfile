FROM debian:trixie-slim

ARG DECODERS_COMMIT=71f451443029322d57376214c330b518efd84f88
ARG DECODERS_SHA256=a2fa2d6675775d64c43575febaf02c498a977c8bdc4a8dd3c7e5c87d1c5d7887

RUN apt-get update && \
    apt-get install -y --no-install-recommends sigrok-cli curl ca-certificates && \
    curl -fsSL "https://github.com/sigrokproject/libsigrokdecode/archive/${DECODERS_COMMIT}.tar.gz" -o /tmp/srd.tar.gz && \
    echo "${DECODERS_SHA256}  /tmp/srd.tar.gz" | sha256sum -c - && \
    mkdir -p /opt/libsigrokdecode && \
    tar -xzf /tmp/srd.tar.gz --strip-components=1 -C /opt/libsigrokdecode "libsigrokdecode-${DECODERS_COMMIT}/decoders" && \
    rm -f /tmp/srd.tar.gz && \
    apt-get purge -y --auto-remove curl ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Without a UTF-8 locale the decoder edid fails on its list of makers, and goes on without their names.
ENV SIGROKDECODE_DIR=/opt/libsigrokdecode/decoders LANG=C.UTF-8

ENTRYPOINT ["sigrok-cli"]
