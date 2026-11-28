"""Unit tests of the smoke test's Wyoming and HTTP helpers against an in-process fake server (no Docker)."""
import io
import json
import socket
import threading
import unittest

from tests import smoke


class FakeWyoming:
    """Answers describe with one voice and every synthesis with two audio chunks of silence."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.received: list[list[str]] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.sock.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        seen: list[str] = []
        self.received.append(seen)
        with conn:
            f = conn.makefile("rb")
            while True:
                etype, data, _ = smoke.read_event(f)
                if etype is None:
                    return
                seen.append(etype)
                if etype == "describe":
                    conn.sendall(smoke.encode_event("info", {"tts": [{
                        "name": "Fake", "supports_synthesize_streaming": True,
                        "voices": [{"name": "default"}]}]}))
                elif etype == "synthesize" and "synthesize-start" not in seen:
                    self._audio(conn)
                    return
                elif etype == "synthesize-stop":
                    self._audio(conn)
                    conn.sendall(smoke.encode_event("synthesize-stopped"))
                    return

    def _audio(self, conn):
        if self.fail:
            conn.sendall(smoke.encode_event("error", {"text": "boom"}))
            return
        fmt = {"rate": 24000, "width": 2, "channels": 1}
        conn.sendall(smoke.encode_event("audio-start", fmt))
        for _ in range(2):
            conn.sendall(smoke.encode_event("audio-chunk", fmt, b"\0" * 4800))
        conn.sendall(smoke.encode_event("audio-stop"))


class EventFraming(unittest.TestCase):
    def test_round_trip_with_data_and_payload(self):
        raw = smoke.encode_event("audio-chunk", {"rate": 24000, "text": "ä"}, b"\x01\x02\x03")
        etype, data, payload = smoke.read_event(io.BytesIO(raw))
        self.assertEqual((etype, data, payload), ("audio-chunk", {"rate": 24000, "text": "ä"}, b"\x01\x02\x03"))
        header = json.loads(raw.split(b"\n", 1)[0])
        self.assertEqual(header["payload_length"], 3)

    def test_event_without_data(self):
        etype, data, payload = smoke.read_event(io.BytesIO(smoke.encode_event("describe")))
        self.assertEqual((etype, data, payload), ("describe", {}, b""))

    def test_end_of_stream(self):
        self.assertEqual(smoke.read_event(io.BytesIO(b"")), (None, {}, b""))


class AudioKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(smoke.audio_kind(b"RIFF\0\0\0\0WAVEfmt "), "wav")
        self.assertEqual(smoke.audio_kind(b"OggS\0\2"), "ogg")
        self.assertEqual(smoke.audio_kind(b"ID3\4\0"), "mp3")
        self.assertEqual(smoke.audio_kind(b"\xff\xfb\x90\x00"), "mp3")
        self.assertEqual(smoke.audio_kind(b"\0\0\1\0"), "raw")


class AgainstFakeServer(unittest.TestCase):
    def setUp(self):
        self.server = FakeWyoming()

    def tearDown(self):
        self.server.close()

    def test_describe(self):
        info = smoke.describe("127.0.0.1", self.server.port)
        self.assertEqual(info["tts"][0]["voices"][0]["name"], "default")

    def test_synthesize_in_one_piece(self):
        r = smoke.synthesize("127.0.0.1", self.server.port, "Hello.")
        self.assertAlmostEqual(r["audio_s"], 0.2)
        self.assertEqual(r["events"], ["audio-start", "audio-chunk", "audio-chunk", "audio-stop"])
        self.assertLessEqual(r["first_s"], r["total_s"])

    def test_synthesize_in_pieces_sends_start_chunks_stop(self):
        r = smoke.synthesize("127.0.0.1", self.server.port, "One two three.", streaming=True)
        self.assertEqual(r["events"][-1], "synthesize-stopped")
        sent = self.server.received[-1]
        self.assertEqual(sent[0], "synthesize-start")
        self.assertEqual(sent.count("synthesize-chunk"), 3)
        self.assertEqual(sent[-2:], ["synthesize", "synthesize-stop"])

    def test_error_event_fails_the_check(self):
        failing = FakeWyoming(fail=True)
        try:
            with self.assertRaisesRegex(smoke.CheckFailed, "boom"):
                smoke.synthesize("127.0.0.1", failing.port, "Hello.")
        finally:
            failing.close()


if __name__ == "__main__":
    unittest.main()
