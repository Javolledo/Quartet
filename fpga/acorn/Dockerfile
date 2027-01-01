# Open place-and-route for the Artix-7: nextpnr-xilinx (final release of that line) and Project X-Ray.
# Used by build.sh. Works on arm64 and amd64.
FROM debian:trixie-slim
ARG NEXTPNR_TAG=0.9.8
ARG PRJXRAY_COMMIT=5b7b4ce06e7e3c15cc8eea73ad9d31f39bfe7f48
ARG JOBS=4
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential git ca-certificates cmake pkg-config python3 python3-dev python3-venv pypy3 \
      libboost-filesystem-dev libboost-iostreams-dev libboost-thread-dev libboost-program-options-dev \
      libboost-system-dev libeigen3-dev zlib1g-dev && rm -rf /var/lib/apt/lists/*
# nextpnr-xilinx, with its copy of the X-Ray database
RUN git clone --depth 1 --branch ${NEXTPNR_TAG} https://github.com/openXC7/nextpnr-xilinx /opt/nextpnr-xilinx \
 && cd /opt/nextpnr-xilinx \
 && git submodule update --init --depth 1 xilinx/external/prjxray-db xilinx/external/nextpnr-xilinx-meta \
 && cmake -S . -B build -DARCH=xilinx -DBUILD_GUI=OFF -DBUILD_PYTHON=OFF -DCMAKE_BUILD_TYPE=Release \
 && cmake --build build --parallel ${JOBS}
# Device database of the part of the board
RUN cd /opt/nextpnr-xilinx && pypy3 xilinx/python/bbaexport.py --device xc7a200tfbg484-3 --bba /tmp/xc7a200t.bba \
 && build/bbasm -l /tmp/xc7a200t.bba /opt/xc7a200tfbg484.bin && rm /tmp/xc7a200t.bba
# FASM to frames to bitstream
RUN git clone https://github.com/openXC7/prjxray /opt/prjxray && cd /opt/prjxray \
 && git checkout ${PRJXRAY_COMMIT} && git submodule update --init --recursive \
 && cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
 && cmake --build build --parallel ${JOBS} --target xc7frames2bit \
 && python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir fasm pyyaml simplejson intervaltree
