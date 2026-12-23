"""Runs the watcher against fake printers and a fake ntfy server on 127.0.0.1.

    /usr/bin/python3 -m unittest discover -s tests

No printer, account, Keychain entry or Claude call is involved.
"""
import hashlib, http.server, json, logging, os, re, shutil, socket, ssl, struct, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
TMP = Path(tempfile.mkdtemp(prefix="bambu-watch-test-"))
os.environ["BAMBU_WATCH_DATA"], os.environ["BAMBU_WATCH_LOG"] = str(TMP / "data"), str(TMP / "log")
sys.path.insert(0, str(HERE.parent))
import bambu_watch as bw

SERIAL, CODE = "01P00TEST000001", "12345678"
FRAME = (HERE / "fake-failure.jpg").read_bytes()


def setUpModule():
    subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
                    f"/CN={SERIAL}", "-keyout", str(TMP / "key"), "-out", str(TMP / "crt")], check=True, capture_output=True)


def tearDownModule():
    logging.shutdown()
    shutil.rmtree(TMP)


class TLSServer:
    def __init__(self, handler):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(TMP / "crt", TMP / "key")
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port, self.handler = self.sock.getsockname()[1], handler
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def serve(self, conn):
        try:
            with self.ctx.wrap_socket(conn, server_side=True) as tls:
                self.handler(tls)
        except (OSError, bw.WatchError):
            pass

    def close(self):
        self.sock.close()


class FakePrinter:
    def __init__(self):
        self.status = {"command": "push_status", "msg": 0, "gcode_state": "RUNNING", "mc_percent": 40, "layer_num": 120,
                       "total_layer_num": 300, "task_id": "1", "subtask_name": "bracket"}
        self.packets, self.camera_logins = [], 0
        self.mqtt, self.camera = TLSServer(self.do_mqtt), TLSServer(self.do_camera)

    def do_mqtt(self, s):
        report = bw.mqtt_string(f"device/{SERIAL}/report")
        while True:
            first, body = bw.mqtt_read(s)
            self.packets.append((first >> 4, body))
            if first >> 4 == 1:
                s.sendall(bytes([0x20, 2, 0, 0 if body.endswith(bw.mqtt_string("bblp") + bw.mqtt_string(CODE)) else 5]))
            elif first >> 4 == 8:
                s.sendall(bytes([0x90, 3]) + body[:2] + b"\0")
                # a delta first, as P1/A1 printers send
                s.sendall(bw.mqtt_packet(0x30, report + b'{"print":{"command":"push_status","msg":1,"nozzle_temper":220}}'))
            elif first >> 4 == 3:
                pad = {"filler": "x" * 20000}  # needs a multi-byte length
                s.sendall(bw.mqtt_packet(0x30, report + json.dumps({"print": {**self.status, **pad}}).encode()))

    def do_camera(self, s):
        login = bw.read_exact(s, 80)
        if login[48:].rstrip(b"\0") != CODE.encode():
            return
        self.camera_logins += 1
        for _ in range(3):
            s.sendall(struct.pack("<IIII", len(FRAME), 0, 1, 0) + FRAME)

    def close(self):
        self.mqtt.close(); self.camera.close()


class Ntfy(http.server.BaseHTTPRequestHandler):
    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), body))
        self.send_response(self.server.code); self.end_headers()

    def log_message(self, *a):
        pass


def verdict(kind):
    return {"verdict": kind if kind in ("ok", "unsure") else "failed",
            "failure": None if kind in ("ok", "unsure") else kind, "reason": "test"}


class PassTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(bw.DATA, ignore_errors=True)
        self.printer = FakePrinter()
        self.ntfy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ntfy)
        self.ntfy.got, self.ntfy.code = [], 200
        threading.Thread(target=self.ntfy.serve_forever, daemon=True).start()
        bw.save("config.json", {"alerts": "ntfy", "ntfy_server": f"http://127.0.0.1:{self.ntfy.server_port}",
                                "printers": {"p1s": {"ip": "127.0.0.1", "model": "p1s", "serial": SERIAL}}})
        self.judge = mock.Mock(return_value=verdict("ok"))
        self.secret = {"p1s": CODE, "ntfy-topic": "topic"}
        for p in (mock.patch.object(bw, "MQTT_PORT", self.printer.mqtt.port),
                  mock.patch.object(bw, "JPEG_PORT", self.printer.camera.port),
                  mock.patch.object(bw, "get_secret", lambda n: self.secret[n]),
                  mock.patch.object(bw, "judge", self.judge)):
            p.start(); self.addCleanup(p.stop)
        self.addCleanup(self.printer.close)
        self.addCleanup(self.ntfy.server_close)
        self.addCleanup(self.ntfy.shutdown)

    def run_with(self, *kinds):
        for k in kinds:
            self.judge.return_value = verdict(k)
            self.assertEqual(bw.run_once(), 0)
        return len(self.ntfy.got)

    def test_only_a_status_request_is_ever_published(self):
        self.run_with("spaghetti", "ok")
        sent = [b for t, b in self.printer.packets if t == 3]
        self.assertEqual(sent, [bw.mqtt_string(f"device/{SERIAL}/request") + bw.STATUS_REQUEST] * 2)
        self.assertEqual({t for t, _ in self.printer.packets}, {1, 8, 3})

    def test_no_camera_or_judge_unless_printing(self):
        for state in ("IDLE", "FINISH", "FAILED", "PAUSE", "PREPARE"):
            self.printer.status["gcode_state"] = state
            self.run_with("spaghetti")
        self.printer.status.update(gcode_state="RUNNING", layer_num=0)
        self.run_with("spaghetti")
        self.assertEqual((self.printer.camera_logins, self.judge.call_count), (0, 0))

    def test_alert_carries_frame_and_progress(self):
        self.assertEqual(self.run_with("spaghetti"), 1)
        path, headers, body = self.ntfy.got[0]
        self.assertEqual((path, body), ("/topic", FRAME))
        self.assertIn("layer 120/300, 40%", headers["Message"])
        self.assertEqual(self.judge.call_args[0][2], {"layer": 120, "layers": 300, "percent": 40})

    def test_same_failure_alerts_once(self):
        self.assertEqual(self.run_with("spaghetti", "spaghetti", "detached", "ok", "unsure", "spaghetti"), 1)
        self.assertEqual(self.judge.call_count, 6)  # exactly one call per frame

    def test_worse_failure_and_recovery_alert_again(self):
        self.assertEqual(self.run_with("corner_lifting", "corner_lifting"), 1)
        self.assertEqual(self.run_with("spaghetti"), 2)
        self.assertEqual(self.run_with("ok", "ok", "spaghetti"), 3)

    def test_new_print_alerts_again(self):
        self.run_with("spaghetti")
        self.printer.status["task_id"] = "2"
        self.assertEqual(self.run_with("spaghetti"), 2)
        self.printer.status["mc_percent"] = 5  # same file printed again
        self.assertEqual(self.run_with("spaghetti"), 3)

    def test_pause_keeps_alert_memory(self):
        self.run_with("spaghetti")
        self.printer.status["gcode_state"] = "PAUSE"
        self.run_with("ok")
        self.printer.status["gcode_state"] = "RUNNING"
        self.assertEqual(self.run_with("spaghetti"), 1)

    def test_undelivered_alert_is_retried(self):
        self.ntfy.code = 500
        self.judge.return_value = verdict("spaghetti")
        self.assertEqual(bw.run_once(), 1)
        self.ntfy.code = 200
        self.assertEqual(self.run_with("spaghetti"), 2)

    def test_only_last_frames_kept(self):
        with mock.patch.object(bw.time, "strftime", side_effect=[f"20260101-0000{i:02}" for i in range(8)]):
            paths = [bw.store_frame("p1s", FRAME, 5) for _ in range(8)]
        self.assertEqual(sorted((bw.DATA / "frames").iterdir()), paths[-5:])

    def test_wrong_code_and_wrong_printer(self):
        cfg = {"ip": "127.0.0.1", "model": "p1s", "serial": SERIAL}
        with self.assertRaisesRegex(bw.WatchError, "wrong access code"):
            bw.fetch_status(cfg, "nope")
        with self.assertRaisesRegex(bw.WatchError, "wrong access code"):
            bw.grab_jpeg(cfg, "nope")
        before = len(self.printer.packets)
        with self.assertRaisesRegex(bw.WatchError, "is not printer"):
            bw.fetch_status({**cfg, "serial": "03900OTHER"}, CODE)
        self.assertEqual(len(self.printer.packets), before)  # code never sent


class ParseTest(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(bw.parse_verdict('```json\n{"verdict":"failed","failure":"weird","reason":"x"}\n```')["failure"], "other")
        self.assertIsNone(bw.parse_verdict('{"verdict":"ok","failure":"spaghetti"}')["failure"])
        broken = bw.parse_verdict('{"verdict": "failed", "failure": "spaghetti", "reason": "strands by the "Bambu Lab" logo"}')
        self.assertEqual((broken["verdict"], broken["failure"]), ("failed", "spaghetti"))
        self.assertIn("logo", broken["reason"])
        self.assertEqual(bw.parse_verdict('{"verdict":"ok","reason":"line\nbreak"} then {more}')["verdict"], "ok")
        for bad in ("no idea", '{"verdict":"maybe"}', "[1]"):
            with self.assertRaises(bw.WatchError):
                bw.parse_verdict(bad)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class RtspTest(unittest.TestCase):
    """An RTSP-over-TLS camera with digest login, like the H2D's."""

    def serve(self, s):
        f, udp, enc, nonce = s.makefile("rb"), None, None, "abc123"
        try:
            while True:
                request = f.readline().decode().strip()
                if not request:
                    return
                headers = {}
                while True:
                    line = f.readline().decode().strip()
                    if not line:
                        break
                    k, v = line.split(":", 1); headers[k.lower()] = v.strip()
                method, uri, _ = request.split()
                reply, extra, body = "200 OK", "", ""
                if method != "OPTIONS":
                    auth = dict(re.findall(r'(\w+)="([^"]*)"', headers.get("authorization", "")))
                    md5 = lambda x: hashlib.md5(x.encode()).hexdigest()
                    good = md5(f"{md5(f'bblp:cam:{CODE}')}:{nonce}:{md5(f'{method}:{uri}')}")
                    if auth.get("response") != good:
                        reply, extra = "401 Unauthorized", f'WWW-Authenticate: Digest realm="cam", nonce="{nonce}"\r\n'
                    elif method == "DESCRIBE":
                        body = ("v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=cam\r\nt=0 0\r\nm=video 0 RTP/AVP 96\r\n"
                                "a=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\na=control:track1\r\n")
                        extra = f"Content-Type: application/sdp\r\nContent-Base: {uri}/\r\n"
                    elif method == "SETUP":
                        extra = "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\nSession: 1\r\n"
                    elif method == "PLAY":
                        extra = "Session: 1\r\n"
                s.sendall(f"RTSP/1.0 {reply}\r\nCSeq: {headers['cseq']}\r\n{extra}Content-Length: {len(body)}\r\n\r\n{body}".encode())
                if method == "PLAY" and reply == "200 OK":
                    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); udp.bind(("127.0.0.1", 0)); udp.settimeout(10)
                    enc = subprocess.Popen(["ffmpeg", "-loglevel", "quiet", "-re", "-f", "lavfi", "-i", "testsrc=s=1920x1080:r=10",
                                            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-g", "5",
                                            "-pix_fmt", "yuv420p", "-bsf:v", "dump_extra", "-payload_type", "96", "-f", "rtp",
                                            f"rtp://127.0.0.1:{udp.getsockname()[1]}"], stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.addCleanup(lambda e=enc: (e.kill(), e.wait()))
                    while True:
                        p = udp.recv(65536)
                        s.sendall(b"$\0" + struct.pack(">H", len(p)) + p)
        finally:
            if enc: enc.kill(); enc.wait()
            if udp: udp.close()

    def test_frame_without_exposing_the_code(self):
        server = TLSServer(self.serve)
        self.addCleanup(server.close)
        real, seen = subprocess.run, []
        def spy(cmd, **kw):
            seen.append(" ".join(map(str, cmd)))
            return real(cmd, **kw)
        cfg = {"ip": "127.0.0.1", "model": "h2d", "serial": SERIAL}
        with mock.patch.object(bw, "RTSP_PORT", server.port), mock.patch.object(bw.subprocess, "run", spy):
            frame = bw.grab_frame(cfg, CODE, {})
            self.assertTrue(frame.startswith(b"\xff\xd8") and len(frame) > 5000)
            with self.assertRaises(bw.WatchError) as e:
                bw.grab_frame(cfg, "badcode9", {})
        self.assertNotIn(CODE, "".join(seen))
        self.assertNotIn("badcode9", str(e.exception) + "".join(seen))
        with self.assertRaisesRegex(bw.WatchError, "Liveview"):
            bw.grab_frame(cfg, CODE, {"ipcam": {"rtsp_url": "disable"}})


if __name__ == "__main__":
    unittest.main()
