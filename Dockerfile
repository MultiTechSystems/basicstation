FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Etc/UTC
ENV container=docker TERM=xterm LC_ALL=C.UTF-8 LANG=C.UTF-8

# Base packages
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        apt-utils locales sudo \
        git psmisc build-essential lcov curl netcat-openbsd \
        python3 python3-pip python3-setuptools python3-wheel python3-venv \
    && locale-gen en_US.UTF-8 \
    && apt-get clean && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/bin/python

# non-privileged user
RUN echo "nonprivuser ALL=(ALL) NOPASSWD:ALL" >> /etc/sudoers && \
    useradd --no-log-init --home-dir /home/nonprivuser --create-home --shell /bin/bash nonprivuser && \
    adduser nonprivuser sudo
USER nonprivuser
WORKDIR /home/nonprivuser

RUN pip3 install --user aiohttp websockets protobuf

# Copy source code
COPY --chown=nonprivuser:nonprivuser . /home/nonprivuser/basicstation
WORKDIR /home/nonprivuser/basicstation

# Build all test variants
RUN make platform=linux variant=testsim && \
    make platform=linux variant=testms && \
    make platform=linux variant=testsim1302 && \
    make platform=linux variant=testms1302

# Default: run all tests for all variants sequentially
# For parallel execution, use tools/run-docker-tests.sh which spawns separate containers
CMD ["bash", "-c", "cd regr-tests && \
  for runner in run-tests-core run-tests-tls-cups run-tests-updn run-tests-pps; do \
    for variant in testsim testms testsim1302 testms1302; do \
      echo \"=== Running $runner -V$variant ===\"; \
      ./$runner --nohw -V$variant || exit 1; \
    done; \
  done && echo '=== ALL TESTS PASSED ==='"]
