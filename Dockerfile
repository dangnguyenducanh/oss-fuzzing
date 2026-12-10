# Reproducible environment: Debian + distro clang. The image holds the toolchain only; the smoke script fetches the
# pinned sources, builds the sanitizer flavour and fuzzes one harness for 30 s:
#   docker build -t oss-fuzzing-env --build-arg BASE=debian:latest .      (BASE defaults to debian:trixie)
#   docker run --rm --cpuset-cpus 8-12 --memory 4g oss-fuzzing-env
ARG BASE=debian:trixie
FROM ${BASE}
RUN apt-get update && apt-get install -y --no-install-recommends \
      clang llvm lld libclang-rt-dev cmake ninja-build zlib1g-dev git curl ca-certificates \
      python3 python3-yaml util-linux time \
    && apt-get clean
WORKDIR /work
COPY versions.env ./versions.env
COPY scripts ./scripts
COPY fuzz ./fuzz
COPY seeds ./seeds
COPY dict ./dict
# E=/usr: scripts/env.sh then picks /usr/bin/clang, the distro llvm-symbolizer, and so on; Debian has python3 but no `python`, hence PY.
ENV E=/usr CC=clang CXX=clang++ PY=python3 LLVM_SYMBOLIZER=/usr/bin/llvm-symbolizer
ENTRYPOINT ["bash", "scripts/docker_smoke.sh"]
