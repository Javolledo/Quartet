FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        g++ \
        git \
        iproute2 \
        iputils-arping \
        iputils-ping \
        iverilog \
        kmod \
        python3 \
        python3-dev \
        python3-venv \
        util-linux && \
    rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir \
        cocotb==2.1.0 \
        python-sat==1.9.dev28 \
        yowasp-yosys==0.64.0.0.post1131

ENV PATH="/opt/venv/bin:${PATH}"
WORKDIR /work
