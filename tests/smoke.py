#!/usr/bin/env python3
"""End-to-end check of a running phonon-wyoming-tts server over Wyoming and HTTP. Standard library only.

    python3 tests/smoke.py --host 127.0.0.1 --wyoming-port 10200 --http-port 10201

Checks: /health, /v1/models and /v1/audio/voices; Wyoming describe, one synthesis in one piece and one with
text in pieces (synthesize-start/-chunk/-stop, as Home Assistant streams an agent's answer); HTTP speech in
mp3, opus, wav and pcm; the 400 answers (speed, unknown voice, unsupported format); and the one-generation
limit: while an HTTP generation runs, a second HTTP request gets 429 `server_busy` and a Wyoming request waits
and is then served. With --openai-alias it also checks that an OpenAI voice name (alloy) is accepted.

It writes no audio anywhere: it only counts bytes and reads the format headers. Timings (first audio, total)
are printed for information; they depend on the machine.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

SHORT = "Hello. This is a short test."
LONG = ("This is a longer test with several sentences. The server should start to send audio before the whole "
        "text is spoken. A second request that arrives meanwhile has to wait or is turned away. "
        "That is all for this check.")
WYOMING_VERSION = "1.8.0"


class CheckFailed(Exception):
    pass


# --- Wyoming -----------------------------------------------------------------------------------------------------

def encode_event(etype: str, data: dict | None = None, payload: bytes = b"") -> bytes:
    """One Wyoming event: a JSON header line, then the data JSON and the payload, as their lengths say."""
    header: dict = {"type": etype, "version": WYOMING_VERSION}
    body = b""
    if data:
        body = json.dumps(data, ensure_ascii=False).encode()
        header["data_length"] = len(body)
    if payload:
        header["payload_length"] = len(payload)
    return json.dumps(header).encode() + b"\n" + body + payload


def read_event(f) -> tuple[str | None, dict, bytes]:
    line = f.readline()
    if not line:
        return None, {}, b""
    header = json.loads(line)
    data = header.get("data") or {}
    if header.get("data_length"):
        data.update(json.loads(f.read(header["data_length"])))
    payload = f.read(header["payload_length"]) if header.get("payload_length") else b""
    return header["type"], data, payload


def describe(host: str, port: int, timeout: float = 10) -> dict:
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(encode_event("describe"))
        f = s.makefile("rb")
        while True:
            etype, data, _ = read_event(f)
            if etype is None:
                raise CheckFailed("Wyoming: connection closed before info")
            if etype == "info":
                return data


def synthesize(host: str, port: int, text: str, voice: str | None = None, streaming: bool = False,
               timeout: float = 120) -> dict:
    """One Wyoming request. Returns the times, the audio format and the audio length; never the audio."""
    voice_obj = {"voice": {"name": voice}} if voice else {}
    t0 = time.perf_counter()
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        f = s.makefile("rb")
        if streaming:
            s.sendall(encode_event("synthesize-start", voice_obj or None))
            for piece in re.findall(r"\S+\s*", text):  # word by word, like a language model's stream
                s.sendall(encode_event("synthesize-chunk", {"text": piece}))
            s.sendall(encode_event("synthesize", {"text": text, **voice_obj}))
            s.sendall(encode_event("synthesize-stop"))
        else:
            s.sendall(encode_event("synthesize", {"text": text, **voice_obj}))
        first, fmt, nbytes, events = None, None, 0, []
        while True:
            etype, data, payload = read_event(f)
            if etype is None:
                raise CheckFailed("Wyoming: connection closed during synthesis")
            events.append(etype)
            if etype == "error":
                raise CheckFailed("Wyoming error: %s" % data.get("text"))
            if etype == "audio-start":
                fmt = (data["rate"], data["width"], data["channels"])
            elif etype == "audio-chunk":
                if first is None:
                    first = time.perf_counter() - t0
                fmt = fmt or (data["rate"], data["width"], data["channels"])
                nbytes += len(payload)
            if (not streaming and etype == "audio-stop") or etype == "synthesize-stopped":
                break
    total = time.perf_counter() - t0
    if fmt is None or first is None or nbytes == 0:
        raise CheckFailed("Wyoming: no audio (events %s)" % events)
    rate, width, channels = fmt
    return {"first_s": first, "total_s": total, "audio_s": nbytes / (rate * width * channels), "rate": rate,
            "width": width, "channels": channels, "events": events}


# --- HTTP --------------------------------------------------------------------------------------------------------

def http(method: str, url: str, body: dict | None = None, timeout: float = 120) -> tuple[int, bytes, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "")


def audio_kind(body: bytes) -> str:
    """The container format from the first bytes (no decoding)."""
    if body[:4] == b"RIFF" and body[8:12] == b"WAVE":
        return "wav"
    if body[:4] == b"OggS":
        return "ogg"
    if body[:3] == b"ID3" or (len(body) > 1 and body[0] == 0xFF and body[1] & 0xE0 == 0xE0):
        return "mp3"
    return "raw"


def wait_health(base: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            code, body, _ = http("GET", base + "/health", timeout=5)
            if code == 200 and json.loads(body).get("status") == "ok":
                return
            last = "HTTP %d" % code
        except (OSError, ValueError) as e:
            last = str(e)
        time.sleep(0.5)
    raise CheckFailed("not healthy after %.0f s (%s)" % (seconds, last))


# --- checks ------------------------------------------------------------------------------------------------------

def run(args) -> list[str]:
    base = "http://%s:%d" % (args.host, args.http_port)
    speech = base + "/v1/audio/speech"
    failures: list[str] = []

    def check(name: str, fn) -> None:
        try:
            detail = fn()
            print("ok    %-28s %s" % (name, detail or ""), flush=True)
        except (CheckFailed, OSError, ValueError, KeyError) as e:
            print("FAIL  %-28s %s" % (name, e), flush=True)
            failures.append(name)

    wait_health(base, args.wait)

    def models():
        code, body, _ = http("GET", base + "/v1/models")
        if code != 200 or not json.loads(body).get("data"):
            raise CheckFailed("HTTP %d %s" % (code, body[:200]))
        return ", ".join(m.get("id", "?") for m in json.loads(body)["data"])

    def voices():
        code, body, _ = http("GET", base + "/v1/audio/voices")
        listed = json.loads(body).get("voices") if code == 200 else None
        if not listed:
            raise CheckFailed("HTTP %d %s" % (code, body[:200]))
        return ", ".join(listed)

    def wyoming_describe():
        info = describe(args.host, args.wyoming_port)
        programs = info.get("tts") or []
        names = [v["name"] for p in programs for v in p.get("voices", [])]
        if not programs or not names:
            raise CheckFailed("no TTS program or no voices: %s" % info)
        if not all(p.get("supports_synthesize_streaming") for p in programs):
            raise CheckFailed("synthesize streaming not announced")
        return "%s, voices %s" % (programs[0].get("name"), ", ".join(names))

    def wyoming_once():
        synthesize(args.host, args.wyoming_port, "Hi.", args.voice)  # warm-up
        r = synthesize(args.host, args.wyoming_port, SHORT, args.voice)
        if (r["width"], r["channels"]) != (2, 1):
            raise CheckFailed("format %s" % ((r["rate"], r["width"], r["channels"]),))
        return "first %.2f s, total %.2f s, %.1f s audio at %d Hz" % (
            r["first_s"], r["total_s"], r["audio_s"], r["rate"])

    def wyoming_pieces():
        r = synthesize(args.host, args.wyoming_port, LONG, args.voice, streaming=True)
        if r["events"][-1] != "synthesize-stopped":
            raise CheckFailed("no synthesize-stopped")
        return "first %.2f s, total %.2f s, %.1f s audio" % (r["first_s"], r["total_s"], r["audio_s"])

    def http_format(fmt: str, kind: str):
        def fn():
            body = {"model": "tts-1", "input": SHORT, "response_format": fmt}
            if args.voice:
                body["voice"] = args.voice
            code, data, ctype = http("POST", speech, body)
            if code != 200 or audio_kind(data) != kind or len(data) < 1000:
                raise CheckFailed("HTTP %d, %s, %d bytes, looks like %s" % (code, ctype, len(data), audio_kind(data)))
            return "%s, %d bytes" % (ctype, len(data))
        return fn

    def http_rejects(name: str, extra: dict):
        def fn():
            code, data, _ = http("POST", speech, {"model": "tts-1", "input": SHORT, **extra})
            if code != 400:
                raise CheckFailed("%s: HTTP %d instead of 400" % (name, code))
            return "400 (%s)" % json.loads(data)["error"]["message"][:60]
        return fn

    def openai_alias():
        code, data, _ = http("POST", speech, {"model": "tts-1", "input": SHORT, "voice": "alloy",
                                              "response_format": "wav"})
        if code != 200 or audio_kind(data) != "wav":
            raise CheckFailed("HTTP %d" % code)
        return "alloy -> 200"

    def one_at_a_time():
        """An HTTP generation holds the only slot: HTTP gets 429, Wyoming waits and is served afterwards."""
        started, done, result = threading.Event(), threading.Event(), {}

        def long_request():
            req = urllib.request.Request(speech, method="POST", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"model": "tts-1", "input": LONG * 3,
                                                          "response_format": "pcm"}).encode())
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    n = len(r.read(4096))
                    started.set()
                    while chunk := r.read(65536):
                        n += len(chunk)
                    result["bytes"] = n
            except Exception as e:  # noqa: BLE001
                result["error"] = str(e)
            finally:
                started.set()
                done.set()

        t = threading.Thread(target=long_request, daemon=True)
        t.start()
        if not started.wait(60) or "error" in result:
            raise CheckFailed("the long request did not start: %s" % result.get("error"))
        if done.is_set():
            raise CheckFailed("the long request ended before the check (make LONG longer)")
        code, data, _ = http("POST", speech, {"model": "tts-1", "input": SHORT})
        busy = code == 429 and json.loads(data)["error"]["code"] == "server_busy"
        w = synthesize(args.host, args.wyoming_port, SHORT, args.voice)  # waits for the slot
        long_done = done.is_set()
        t.join(120)
        if not busy:
            raise CheckFailed("second HTTP request: %d instead of 429 server_busy" % code)
        if not long_done:
            raise CheckFailed("Wyoming was served while the HTTP generation still ran")
        if "error" in result or not result.get("bytes"):
            raise CheckFailed("long request: %s" % result)
        return "HTTP 429 server_busy; Wyoming waited, served after %.2f s" % w["total_s"]

    check("http /v1/models", models)
    check("http /v1/audio/voices", voices)
    check("wyoming describe", wyoming_describe)
    check("wyoming synthesize", wyoming_once)
    check("wyoming text in pieces", wyoming_pieces)
    for fmt, kind in (("mp3", "mp3"), ("opus", "ogg"), ("wav", "wav"), ("pcm", "raw")):
        check("http speech %s" % fmt, http_format(fmt, kind))
    check("http rejects speed", http_rejects("speed 1.5", {"speed": 1.5}))
    check("http rejects unknown voice", http_rejects("unknown voice", {"voice": "no-such-voice"}))
    check("http rejects flac", http_rejects("flac", {"response_format": "flac"}))
    if args.openai_alias:
        check("http openai voice name", openai_alias)
    check("one generation at a time", one_at_a_time)
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--wyoming-port", type=int, default=10200)
    ap.add_argument("--http-port", type=int, default=10201)
    ap.add_argument("--voice", default=None, help="voice name; default: the server's default voice")
    ap.add_argument("--openai-alias", action="store_true", help="the server runs with PTTS_OPENAI_VOICES set")
    ap.add_argument("--wait", type=float, default=90, help="seconds to wait for /health")
    args = ap.parse_args(argv)
    try:
        failures = run(args)
    except CheckFailed as e:
        print("FAIL  %s" % e)
        return 1
    print("TOTAL: %s" % ("all checks passed" if not failures else "%d failed: %s" % (len(failures),
                                                                                    ", ".join(failures))))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
