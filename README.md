# phonon-wyoming-tts

> **Unofficial.** Not affiliated with, endorsed by or supported by Gradium (Phonon) or the authors of
> [xn-ptts](https://github.com/gradium-ai/xn-ptts). **No model weights and no voices are included**: you download
> them yourself under their own licence (see [Model licences](#model-licences)).

A container image of `ptts-openai-server`, the speech server of Gradium's
[xn-ptts](https://github.com/gradium-ai/xn-ptts), set up as a local text-to-speech service for
[Home Assistant](https://www.home-assistant.io/) with the [Phonon](https://gradium.ai/phonon) models:

- **Wyoming** on port 10200, for Home Assistant's Wyoming integration (and any other Wyoming client), with text
  sent in pieces (`synthesize-start` / `-chunk` / `-stop`) as Home Assistant streams an agent's answer;
- an **OpenAI-style HTTP API** on port 10201: `POST /v1/audio/speech`, `GET /v1/audio/voices`, `GET /v1/models`,
  `GET /health`;
- **streams raw audio while it generates**: the first audio leaves after a few hundredths of a second, before
  the sentence is finished;
- **one generation at a time** (`PTTS_MAX_CONCURRENT_REQUESTS=1`): Wyoming requests wait for their turn, an HTTP
  request that arrives while the server is busy gets `429` with the code `server_busy` right away;
- CPU only, q8 weights, offline at runtime, runs as a non-root user with a read-only root file system.

The server code is upstream's, unmodified. This repository adds a pinned, repeatable build (source commit and
archive sha256, base images by digest, Debian packages from a fixed snapshot), licence notices in the image, a CI
smoke test against a public model, and signed release images.

## Model licences

Read this first. The image contains no weights; the licence of the model you mount applies to you:

- **Phonon 40m** (`gradium/phonon-40m-de`, `-en`, `-fr`, `-es`, `-pt`, `-multilingual`): **CC BY-NC 4.0**, gated
  on Hugging Face. Non-commercial use only. Accept the terms on the model page, then download it with your own
  token. Do not redistribute the weights, and keep that in mind for anything you publish that was spoken by the
  model.
- **Phonon 31m** (`gradium/phonon-31m-en`): Apache 2.0, public. English only.
- **Voices** (`gradium/phonon-voices`): see the catalog's model card.

Details on everything that is in the image: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Image

```
ghcr.io/pburkhalter/phonon-wyoming-tts:<version>
```

linux/amd64, built for **x86-64-v3** (AVX2 and FMA: Intel Haswell and later, AMD Excavator/Zen and later). The quantized kernels are
chosen at compile time and q8 needs AVX2 for its fast ones; a CPU without AVX2 cannot run this image. Pin it by
digest; each release lists the digest and how to check the signature ([Verify](#verify-a-release)).

## Quick start

### 1. Download a model and voices (once)

With the [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli) and your own token, after
accepting the model's terms. Pass the token only through the environment; it is not needed at runtime.

```sh
export HF_TOKEN=...   # yours, read-only is enough; never put it into a compose file or an image
hf download gradium/phonon-40m-de --revision 79cfc7b47fcfc0b666657b981eb366415023a862 \
  --local-dir ./phonon/model --exclude model.safetensors    # q8 uses model.q8.gguf, not the full weights
hf download gradium/phonon-voices --revision 0ee17205f254b5abc43b266c8a0f215565c352f7 \
  --local-dir ./phonon/voices --include voices.jsonl 'voices/2A2fFf8SkDEJ8nzx.safetensors'
```

The model folder needs `config.json`, `tokenizer.json`, `model.q8.gguf` and `default-voice.safetensors`. A fixed
revision keeps the result repeatable.

The server reads voices from a JSONL catalog (`PTTS_VOICE_CATALOG`, default `/voices/voices.jsonl`), one
`{"name", "filename"}` object per line, `filename` relative to the catalog. Either mount the downloaded catalog
folder as it is (the server serves the voices of `PTTS_LANG` whose files are present), or write your own short
catalog next to the voice files:

```
{"name": "Nele", "filename": "2A2fFf8SkDEJ8nzx.safetensors"}
{"name": "default", "filename": "2A2fFf8SkDEJ8nzx.safetensors"}
```

A line named `default` replaces the checkpoint's built-in voice, so every request without a voice (HTTP without
`voice`, `voice: "default"`, Wyoming without a voice) speaks that one. Without a catalog
(`PTTS_VOICE_CATALOG=`) only the checkpoint's own voice `default` is served.

### 2. Run it

```yaml
services:
  tts:
    image: ghcr.io/pburkhalter/phonon-wyoming-tts:2.0.0@sha256:<digest of the release>
    restart: unless-stopped
    init: true
    read_only: true
    tmpfs: ["/tmp:size=64m,mode=1777"]
    security_opt: ["no-new-privileges:true"]
    cap_drop: [ALL]
    cpus: 2
    mem_limit: 1g
    environment:
      PTTS_LANG: de
      PTTS_OPENAI_VOICES: Nele       # optional: OpenAI voice names (alloy, nova, ...) over HTTP speak as Nele
    ports:
      - "192.168.1.10:10200:10200"   # Wyoming, on your LAN address only (no authentication, see SECURITY.md)
      - "127.0.0.1:10201:10201"      # HTTP, local only (or on an internal network)
    volumes:
      - ./phonon/model:/model:ro
      - ./phonon/voices:/voices:ro
    healthcheck:
      test: ["CMD", "bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/10201 && printf 'GET /health HTTP/1.0\\r\\n\\r\\n' >&3 && grep -q ok <&3"]
      interval: 30s
      start_period: 60s
```

The image has neither curl nor Python, hence the bash `/dev/tcp` health check.
It runs as uid/gid 568; the mounted model and voices must be readable for that user.

### 3. Home Assistant

Settings → Devices & services → Add integration → **Wyoming Protocol**, host and port 10200. The voices appear
in the voice assistant's text-to-speech settings; switching voices there needs no restart.

### HTTP

```sh
curl -s http://127.0.0.1:10201/v1/audio/speech -H 'Content-Type: application/json' \
  -d '{"model": "tts-1", "input": "Guten Abend.", "voice": "default", "response_format": "wav"}' -o out.wav
```

| Field | |
|---|---|
| `input` | up to 4096 characters |
| `voice` | a listed voice (case-insensitive) or `default`; with `PTTS_OPENAI_VOICES` also OpenAI's names (`alloy`, `nova`, ...); missing = `default`; unknown = 400 with the list |
| `response_format` | `mp3` (default), `opus`, `wav`, `pcm` (16-bit mono 24 kHz); `flac`, `aac` = 400 |
| `speed` | only `1.0` (the model has no rate control); anything else = 400, unless `PTTS_IGNORE_SPEED` is set |
| `model`, `instructions`, `stream_format` | accepted, no effect |

The response is always streamed (chunked) while it is generated. Errors use OpenAI's error shape. A busy server
answers `429` `server_busy`; retry after the running generation.

## Configuration

Set in the image, change only when your layout differs:

| Variable | Image default | |
|---|---|---|
| `PTTS_MODEL` | `/model` | a checkpoint folder (or `hf://owner/name@revision`, which needs network and `HF_HUB_OFFLINE=0`) |
| `PTTS_VOICE_CATALOG` | `/voices/voices.jsonl` | the voice catalog; empty = only the checkpoint's voice |
| `PTTS_LANG` | `de` | how text is normalized (numbers, abbreviations); set it to your model's language |
| `PTTS_QUANT` | `q8` | weight quantization on the CPU |
| `PTTS_WYOMING_ADDR` | `0.0.0.0:10200` | Wyoming listener |
| `PTTS_ADDR` | `0.0.0.0:10201` | HTTP listener |
| `HF_HUB_OFFLINE` | `1` | never contact Hugging Face at runtime |

Optional:

| Variable | Default | |
|---|---|---|
| `PTTS_OPENAI_VOICES` | off | accept OpenAI's voice names over HTTP as this voice (or `default`) |
| `PTTS_VOICE_ALIAS` | off | more names, `ALIAS=VOICE,...` |
| `PTTS_GAIN_DB` | `0` | louder or quieter in dB, with a limiter (HTTP and Wyoming) |
| `PTTS_MAX_CONCURRENT_REQUESTS` | `1` | generations at the same time; more only slows each down on 2 CPUs |
| `PTTS_IGNORE_SPEED` | off | accept a `speed` other than 1 and ignore it |
| `PTTS_TEMPERATURE`, `PTTS_SEED` | `0.3`, fixed | variation of the voice |

`ptts-openai-server --help` (as the container command) lists every option.

## Performance

Phonon 40m (German), q8, 2 CPUs of a Zen 4 desktop processor, measured over Wyoming, median of 5 runs after a
warm-up:

| | first audio | done | audio |
|---|---:|---:|---:|
| one word ("Ja.") | 0.03 s | 0.13 s | 1.3 s |
| one sentence | 0.04 s | 0.29 s | 2.8 s |
| four sentences | 0.06 s | 1.13 s | 11.0 s |

Real-time factor about 0.1; about 245 MiB of memory while running; ready about 0.2 s after the start.

Wyoming text in pieces: the server speaks a piece once it ends a sentence followed by white space (or a line
break) and has at least 20 characters; shorter text waits for `synthesize-stop`.

## Verify a release

Every release image is signed keyless with [cosign](https://github.com/sigstore/cosign) by this repository's
release workflow, and carries a build provenance attestation and an SBOM:

```sh
cosign verify ghcr.io/pburkhalter/phonon-wyoming-tts@sha256:<digest> \
  --certificate-identity https://github.com/pburkhalter/phonon-wyoming-tts/.github/workflows/release.yml@refs/tags/v<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

## Build it yourself

```sh
docker buildx build --platform linux/amd64 -t phonon-wyoming-tts:dev .
```

The Rust build takes a few minutes. `--build-arg BUILD_JOBS=3` limits the parallel compile jobs (to leave CPU to
other services on a small server). To move to a newer upstream: set `PTTS_COMMIT` and the sha256 of
`https://codeload.github.com/gradium-ai/xn-ptts/tar.gz/<commit>` as `PTTS_SHA256` in the Dockerfile, update the
base image digests and `DEBIAN_SNAPSHOT` if needed, and let CI run the smoke test.

## Tests

- `python -m unittest discover -s tests -t .`: the smoke test's Wyoming and HTTP helpers against a fake server.
- `tests/run_image.sh <image>`: downloads the public Phonon 31m English checkpoint (Apache 2.0) at a fixed
  revision with sha256 checks, runs the image with the hardening above and runs `tests/smoke.py` against it:
  health, models, voices, Wyoming in one piece and in pieces, HTTP in every format, the 400 answers, and the
  one-generation limit (HTTP 429 while busy, Wyoming waits). No audio is written anywhere.

CI runs both on every push and pull request, and again before a release is pushed.

## Licence

MIT for this repository ([LICENSE](LICENSE)). The image contains third-party software under its own licences
([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Model weights and voices are not part of either.
