#!/bin/bash
# Smoke test of an image against the public Phonon 31m English checkpoint (Apache 2.0), as CI runs it:
#
#   tests/run_image.sh phonon-wyoming-tts:ci
#
# 1. checks the image itself: no model weights or voices anywhere in it, the licence notices present, runs as
#    uid 568;
# 2. downloads config.json, tokenizer.json, model.q8.gguf and default-voice.safetensors of gradium/phonon-31m-en
#    at a fixed revision into $MODEL_DIR (default .cache/phonon-31m-en, kept for the next run) and checks their
#    sha256 (tests/phonon-31m-en.sha256);
# 3. starts the image with the hardening of the README (read-only root, tmpfs /tmp, no capabilities,
#    no-new-privileges, 2 CPUs, 1 GiB), English normalization, no voice catalog, OpenAI voice names on;
# 4. runs tests/smoke.py against it, prints the container's memory use and removes the container.
# No audio is written anywhere.
set -euo pipefail
IMAGE=${1:?usage: tests/run_image.sh <image>}
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
REVISION=92741c5b07d085ff840e26fea8ce43110b87852f
MODEL_DIR=${MODEL_DIR:-$ROOT/.cache/phonon-31m-en}
WY_PORT=${WY_PORT:-18200}
HTTP_PORT=${HTTP_PORT:-18201}
NAME=phonon-wyoming-tts-smoke-$$

sha256_check() {  # reads "sum  file" lines on stdin
  if command -v sha256sum > /dev/null; then sha256sum -c --quiet -; else shasum -a 256 -c --quiet -; fi
}

echo "== image: $IMAGE"
found=$(docker run --rm --user 0:0 --entrypoint bash "$IMAGE" -c \
  'find / -xdev \( -name "*.safetensors" -o -name "*.gguf" -o -name "voices.jsonl" -o -name "tokenizer.json" \) -print')
if [ -n "$found" ]; then
  echo "FAIL  the image contains model or voice files:" >&2
  echo "$found" >&2
  exit 1
fi
docker run --rm --entrypoint bash "$IMAGE" -c \
  'cd /usr/share/doc/phonon-wyoming-tts && test -s THIRD_PARTY_LICENSES.md && test -s THIRD_PARTY_NOTICES.md \
   && test -s LICENSE && test -s xn-ptts/LICENSE-MIT && test -s xn-ptts/LICENSE-APACHE \
   && grep -q "^- \[symphonia " THIRD_PARTY_LICENSES.md && test "$(id -u):$(id -g)" = 568:568'
echo "ok    no weights or voices in the image; licence notices present; runs as 568:568"

echo "== test checkpoint gradium/phonon-31m-en@${REVISION:0:8} -> $MODEL_DIR"
mkdir -p "$MODEL_DIR"
while read -r sum file; do
  if [ -f "$MODEL_DIR/$file" ] && echo "$sum  $MODEL_DIR/$file" | sha256_check 2> /dev/null; then
    continue
  fi
  curl -sSfL --retry 3 -o "$MODEL_DIR/$file.part" \
    "https://huggingface.co/gradium/phonon-31m-en/resolve/$REVISION/$file"
  echo "$sum  $MODEL_DIR/$file.part" | sha256_check
  mv "$MODEL_DIR/$file.part" "$MODEL_DIR/$file"
done < "$HERE/phonon-31m-en.sha256"
chmod -R a+rX "$MODEL_DIR"  # the server runs as uid 568

# shellcheck disable=SC2317,SC2329  # called by the EXIT trap (older shellcheck: SC2317)
cleanup() { docker rm -f "$NAME" > /dev/null 2>&1 || true; }
trap cleanup EXIT
docker run -d --name "$NAME" --init --read-only --tmpfs /tmp:size=64m,mode=1777 --cap-drop ALL \
  --security-opt no-new-privileges:true --cpus 2 --memory 1g --memory-swap 1g \
  -e PTTS_LANG=en -e PTTS_VOICE_CATALOG= -e PTTS_OPENAI_VOICES=default \
  -v "$MODEL_DIR:/model:ro" -p "127.0.0.1:$WY_PORT:10200" -p "127.0.0.1:$HTTP_PORT:10201" "$IMAGE" > /dev/null

status=0
python3 "$HERE/smoke.py" --host 127.0.0.1 --wyoming-port "$WY_PORT" --http-port "$HTTP_PORT" --openai-alias \
  || status=$?
docker stats --no-stream --format 'memory: {{.MemUsage}}' "$NAME" || true
if [ "$status" -ne 0 ]; then
  echo "== container log (last 60 lines)" >&2
  docker logs --tail 60 "$NAME" >&2 || true
fi
exit "$status"
