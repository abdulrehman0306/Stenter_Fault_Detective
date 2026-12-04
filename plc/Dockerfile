# OpenPLC Runtime (v3) with the stenter program already compiled and set to start in RUN mode.
#
# Stage 1 (openplc_base): download OpenPLC at a fixed commit and run its own installer.
# This takes several minutes, but Docker keeps the result, so it only runs once.
FROM debian:trixie-20251020 AS openplc_base

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# A fixed commit, so every build gets exactly the same OpenPLC.
ARG OPENPLC_COMMIT=b5d41356dab4aeadca0dd7ca64ba542f870b595d
RUN git clone https://github.com/thiagoralves/OpenPLC_v3.git /workdir \
    && cd /workdir && git checkout ${OPENPLC_COMMIT}
WORKDIR /workdir
RUN ./install.sh docker

# Stage 2: add our PLC program and settings on top.
FROM openplc_base

# The Structured Text program goes where the OpenPLC web page would put an uploaded program.
COPY plc/program/stenter.st /workdir/webserver/st_files/stenter.st
COPY plc/configure_openplc.py /workdir/configure_openplc.py
COPY plc/speed_patch.py /workdir/speed_patch.py

# Let PLC_SPEED_FACTOR speed up the whole PLC in step with the twin (see speed_patch.py).
# Register the program and the twin as a Modbus slave device in OpenPLC's settings
# database, then compile the program (Structured Text -> C -> Linux program).
RUN cd /workdir/webserver \
    && ../.venv/bin/python3 ../speed_patch.py core \
    && ../.venv/bin/python3 ../configure_openplc.py \
    && ./scripts/compile_program.sh stenter.st

# 8080: OpenPLC web page, 502: OpenPLC's own Modbus TCP server (PLC tags for HMI and tests)
EXPOSE 8080 502
ENTRYPOINT ["./start_openplc.sh"]
