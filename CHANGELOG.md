# Changelog

All notable changes to this project. Versions follow [semantic versioning](https://semver.org/) for the image:
the server's behaviour, its configuration and the image layout.

## 2.1.0 (2027-01-02)

- `ptts-openai-server` from gradium-ai/xn-ptts commit `17250de1522f56e047f6ea9517011ab74c2481f8` (release 0.10.2, was 0.7.1).
  What changes for German speech: no click at the start of each chunk of a long text, more numbers and
  abbreviations read as words, `--` read as a pause, and the text of a Wyoming request is normalized as its
  voice's language.
- The server can now also serve speech-to-text upstream; this image does not configure it.

## 2.0.0 (2026-11-28)

First public release. The same server and configuration as the private 2.0.0 build it replaces.

- `ptts-openai-server` from gradium-ai/xn-ptts commit `5f9522b3e245846d312caaeb460d3dcae5d1a991` (release 0.7.1),
  built unmodified for x86-64-v3 from the archive checked by sha256; base images `rust:1-bookworm` and
  `debian:bookworm-slim` pinned by digest; Debian packages from snapshot.debian.org `20261115T000000Z`.
- Wyoming on port 10200, OpenAI-style HTTP on port 10201; Phonon defaults `PTTS_LANG=de`, `PTTS_QUANT=q8`, model
  from `/model`, voice catalog `/voices/voices.jsonl`, offline (`HF_HUB_OFFLINE=1`); uid/gid 568.
- Licence notices in `/usr/share/doc/phonon-wyoming-tts/`: every linked Rust crate with its licence text
  (cargo-about, the build fails on a licence that is not accepted), xn-ptts' licences, this repository's
  licence and third-party notices. No model weights and no voices.
- CI: unit tests, a smoke test of the image against the public Phonon 31m English checkpoint (Wyoming, HTTP, the
  one-generation limit), ruff, shellcheck, gitleaks; release images with provenance and SBOM, signed keyless
  with cosign.
