# phonon-wyoming-tts: Phonon text to speech (ptts-openai-server, built from a pinned commit of
# gradium-ai/xn-ptts) as a Wyoming service for Home Assistant plus an OpenAI-style HTTP API. CPU only.
# No model weights and no voices are in this image: mount a checkpoint at /model and a voice catalog at
# /voices (see README.md).
#
# Pinned: both base images by digest, the source by commit and the sha256 of its archive, Rust crates by
# Cargo.lock (--locked), Debian packages through a fixed state of snapshot.debian.org, cargo-about by version
# (--locked).

# --- source: upstream code at the pinned commit, plus the build dependencies ---------------------------------
FROM rust:1-bookworm@sha256:ade39a710ef85f3506cffcfec3e8a24ba090badef1dff2fb798f71d878833fea AS source
ARG PTTS_COMMIT=5f9522b3e245846d312caaeb460d3dcae5d1a991
ARG PTTS_SHA256=02c0d44631c05f04d9ef6901ce9a2c78ffcc40c9982ead9f073d57a5b30e96e9
ARG DEBIAN_SNAPSHOT=20261115T000000Z
RUN set -eu; \
    sed -i -e "s|http://deb.debian.org/debian-security|http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
           -e "s|http://deb.debian.org/debian|http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
           /etc/apt/sources.list.d/debian.sources; \
    grep -q "snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Retries=5 update; \
    apt-get -o Acquire::Retries=5 install -y --no-install-recommends libopus-dev libmp3lame-dev pkg-config; \
    rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN set -eu; \
    curl -sSfL -o /tmp/src.tar.gz "https://codeload.github.com/gradium-ai/xn-ptts/tar.gz/${PTTS_COMMIT}"; \
    echo "${PTTS_SHA256}  /tmp/src.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/src.tar.gz --strip-components 1; rm /tmp/src.tar.gz; \
    rm -f .cargo/config.toml  # it pins target-cpu=native

# --- build: the server binary -----------------------------------------------------------------------------------
# x86-64-v3 (AVX2, FMA): xn picks its quantized kernels at compile time, and q8 needs AVX2 for its fast ones.
# Runs on every x86-64 CPU with AVX2 and FMA (Intel Haswell and later, AMD Excavator/Zen and later).
# Other architectures (a local test build on arm64, say) get the compiler's default; only amd64 is published.
# BUILD_JOBS limits the parallel compile jobs (empty = one per CPU).
FROM source AS build
ARG TARGETARCH
ARG BUILD_JOBS=
RUN if [ "${TARGETARCH:-amd64}" = amd64 ]; then export RUSTFLAGS="-C target-cpu=x86-64-v3"; fi; \
    cargo build --release --locked -p ptts-openai-server ${BUILD_JOBS:+--jobs "$BUILD_JOBS"} \
    && install -D target/release/ptts-openai-server /out/ptts-openai-server \
    && rm -rf target  # keeps the layer (and the CI cache) small

# --- notices: the licence texts of every crate linked into the binary (runs in parallel with build) -----------
# A crate under a licence not accepted in licenses/about.toml fails the build.
FROM source AS notices
ARG CARGO_ABOUT_VERSION=0.9.3
RUN cd / && cargo install --locked --features cli --version "${CARGO_ABOUT_VERSION}" cargo-about
COPY licenses/about.toml licenses/about.hbs /notices/
# --offline after the fetch: the licence texts come from the crate sources only, no other hosts are asked.
RUN mkdir -p /out && cargo fetch --locked \
    && cargo about generate --offline --locked --fail -c /notices/about.toml -m ptts-openai-server/Cargo.toml \
        -o /out/THIRD_PARTY_LICENSES.md /notices/about.hbs \
    && install -D -m 0644 LICENSE-MIT /out/xn-ptts/LICENSE-MIT \
    && install -D -m 0644 LICENSE-APACHE /out/xn-ptts/LICENSE-APACHE

# --- runtime ------------------------------------------------------------------------------------------------------
FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
ARG DEBIAN_SNAPSHOT=20261115T000000Z
RUN set -eu; \
    sed -i -e "s|http://deb.debian.org/debian-security|http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
           -e "s|http://deb.debian.org/debian|http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
           /etc/apt/sources.list.d/debian.sources; \
    grep -q "snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Retries=5 update; \
    apt-get -o Acquire::Retries=5 install -y --no-install-recommends libmp3lame0 libopus0; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /opt/phonon-wyoming-tts; \
    dpkg-query -W -f '${Package}=${Version}\n' | sort > /opt/phonon-wyoming-tts/dpkg-versions.txt
COPY --from=build /out/ptts-openai-server /usr/local/bin/ptts-openai-server
COPY --from=notices /out/ /usr/share/doc/phonon-wyoming-tts/
COPY LICENSE THIRD_PARTY_NOTICES.md /usr/share/doc/phonon-wyoming-tts/
COPY VERSION /opt/phonon-wyoming-tts/VERSION
RUN ptts-openai-server --help > /dev/null
# Runtime: no root, nothing written except /tmp; offline (local model and voice catalog).
ENV HOME=/tmp HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 \
    PTTS_MODEL=/model PTTS_LANG=de PTTS_QUANT=q8 PTTS_VOICE_CATALOG=/voices/voices.jsonl \
    PTTS_WYOMING_ADDR=0.0.0.0:10200 PTTS_ADDR=0.0.0.0:10201
USER 568:568
EXPOSE 10200 10201
LABEL org.opencontainers.image.title="phonon-wyoming-tts" \
      org.opencontainers.image.description="Phonon text to speech for Home Assistant (Wyoming) and an OpenAI-style HTTP API; no model weights included" \
      org.opencontainers.image.source="https://github.com/pburkhalter/phonon-wyoming-tts" \
      org.opencontainers.image.licenses="MIT AND (MIT OR Apache-2.0)"
ENTRYPOINT ["ptts-openai-server"]
