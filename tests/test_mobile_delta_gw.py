"""E2E and unit verification tests for the Go Mobile Delta-WS & ResumeFromSeq Gateway (TASK-011)."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
GW_DIR = REPO_ROOT / "app" / "mobile-delta-gw"


def to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    posix = resolved.as_posix()
    if os.name != "nt" or ":" not in posix:
        return posix
    drive, rest = posix.split(":", 1)
    return f"/mnt/{drive.lower()}{rest}"


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def ws_connect(host: str, port: int, path: str, headers: dict[str, str]) -> tuple[socket.socket, bytearray]:
    sock = socket.create_connection((host, port), timeout=5.0)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req_lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
    ]
    for k, v in headers.items():
        req_lines.append(f"{k}: {v}")
    req_lines.append("\r\n")
    sock.sendall("\r\n".join(req_lines).encode("ascii"))

    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError("WebSocket handshake closed unexpectedly")
        buf += chunk

    header_bytes, leftover = buf.split(b"\r\n\r\n", 1)
    header_block = header_bytes.decode("ascii", errors="replace")
    status_line = header_block.splitlines()[0]
    if "101" not in status_line:
        sock.close()
        raise RuntimeError(f"Expected 101 Switching Protocols, got: {status_line}")

    expected_accept = base64.b64encode(
        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
    ).decode("ascii")
    if expected_accept not in header_block:
        sock.close()
        raise RuntimeError("Invalid Sec-WebSocket-Accept header")
    return sock, bytearray(leftover)


def ws_recv_text(sock: socket.socket, rx_buf: bytearray) -> str:
    def read_exact(n: int) -> bytes:
        while len(rx_buf) < n:
            chunk = sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket connection closed")
            rx_buf.extend(chunk)
        data = bytes(rx_buf[:n])
        del rx_buf[:n]
        return data

    b1, b2 = read_exact(2)
    opcode = b1 & 0x0F
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", read_exact(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(8))[0]
    payload = read_exact(length)
    if opcode != 0x1:
        raise RuntimeError(f"Expected text frame (0x1), got 0x{opcode:x}")
    return payload.decode("utf-8")


class TestMobileDeltaGateway(unittest.TestCase):
    """3 Normal + 2 Edge + 1 Adversarial tests against the real Go mobile-delta-gw."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = find_free_port()
        cls.go_bin = shutil.which("go")
        cls.wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        cls.tmp_dir = None
        cls.bin_native = None
        cls.bin_wsl = None
        cls.server_proc = None

        if cls.go_bin:
            cls.tmp_dir = tempfile.TemporaryDirectory()
            exe_name = "mobile-delta-gw-test-bin.exe" if os.name == "nt" else "mobile-delta-gw-test-bin"
            cls.bin_native = Path(cls.tmp_dir.name) / exe_name
            build_proc = subprocess.run(
                [cls.go_bin, "build", "-o", str(cls.bin_native), "./cmd/server"],
                cwd=str(GW_DIR),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if build_proc.returncode != 0:
                cls.tmp_dir.cleanup()
                cls.tmp_dir = None
                raise AssertionError(f"Go build failed:\n{build_proc.stdout}\n{build_proc.stderr}")

            cls.server_proc = subprocess.Popen(
                [str(cls.bin_native)],
                cwd=str(GW_DIR),
                env={**os.environ, "PORT": str(cls.port), "MAX_QUEUE": "10000"},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif cls.wsl_bin:
            wsl_gw_dir = to_wsl_path(GW_DIR)
            cls.bin_wsl = "/tmp/mobile-delta-gw-test-bin"
            build_proc = subprocess.run(
                [cls.wsl_bin, "bash", "-lc", f"cd '{wsl_gw_dir}' && go build -o {cls.bin_wsl} ./cmd/server"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if build_proc.returncode != 0:
                raise AssertionError(f"Go build failed:\n{build_proc.stdout}\n{build_proc.stderr}")

            cls.server_proc = subprocess.Popen(
                [
                    cls.wsl_bin,
                    "bash",
                    "-lc",
                    f"PORT={cls.port} MAX_QUEUE=10000 {cls.bin_wsl}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            raise AssertionError("go CLI must be installed natively or via WSL")

        deadline = time.time() + 10.0
        ready = False
        while time.time() < deadline:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=1.0)
                conn.request("GET", "/healthz")
                resp = conn.getresponse()
                resp.read()
                conn.close()
                if resp.status == 200:
                    ready = True
                    break
            except OSError:
                time.sleep(0.1)
        if not ready:
            cls.tearDownClass()
            raise RuntimeError("mobile-delta-gw failed to start within 10s")

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "server_proc", None) is not None:
            cls.server_proc.terminate()
            try:
                cls.server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                cls.server_proc.kill()
                cls.server_proc.wait(timeout=3)
            cls.server_proc = None
        if getattr(cls, "tmp_dir", None) is not None:
            cls.tmp_dir.cleanup()
            cls.tmp_dir = None
        if getattr(cls, "bin_wsl", None) and getattr(cls, "wsl_bin", None):
            subprocess.run(
                [cls.wsl_bin, "bash", "-lc", f"rm -f {cls.bin_wsl}"],
                capture_output=True,
                timeout=10,
            )
            cls.bin_wsl = None

    def _valid_headers(self) -> dict[str, str]:
        return {
            "X-Firebase-AppCheck-Digest": "sha256-py-attest-digest-001",
            "X-Firebase-AppCheck-Provider": "play_integrity",
            "Content-Type": "application/json",
        }

    # Normal 1: Go stdlib test suite + BOOK_DELTA >= 75% bandwidth reduction
    def test_normal_01_go_suite_and_book_delta_bandwidth(self) -> None:
        if self.go_bin:
            proc = subprocess.run(
                [self.go_bin, "test", "-v", "./..."],
                cwd=str(GW_DIR),
                capture_output=True,
                text=True,
                timeout=60,
            )
        elif self.wsl_bin:
            wsl_gw_dir = to_wsl_path(GW_DIR)
            proc = subprocess.run(
                [self.wsl_bin, "bash", "-lc", f"cd '{wsl_gw_dir}' && go test -v ./..."],
                capture_output=True,
                text=True,
                timeout=60,
            )
        else:
            self.fail("go CLI must be installed natively or via WSL")
        self.assertEqual(proc.returncode, 0, msg=f"go test failed:\n{proc.stdout}\n{proc.stderr}")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        conn.request("GET", "/v1/book/delta?symbol=ACME&seq=1042", headers=self._valid_headers())
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200, msg=body)
        data = json.loads(body)
        self.assertEqual(data["frame_type"], "BOOK_DELTA")
        self.assertEqual(data["symbol"], "ACME")
        reduction = (1.0 - data["delta_bytes"] / data["snapshot_bytes"]) * 100.0
        self.assertGreaterEqual(reduction, 75.0)

    # Normal 2: Live RFC 6455 WebSocket + ResumeFromSeq gap replay with 0 missed fills
    def test_normal_02_live_ws_resume_from_seq(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        for qty in (10, 20, 30, 40):
            payload = json.dumps({"symbol": "NOVA", "side": "BUY", "quantity": qty, "price_micros": 142500000})
            conn.request("POST", "/v1/events/publish?account_id=acct-live-ws", body=payload, headers=self._valid_headers())
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 200)
        conn.close()

        sock, rx_buf = ws_connect(
            "127.0.0.1",
            self.port,
            "/ws/delta?account_id=acct-live-ws&last_seen_seq=1",
            {
                "X-Firebase-AppCheck-Digest": "sha256-py-attest-digest-001",
                "X-Firebase-AppCheck-Provider": "app_attest",
            },
        )
        try:
            seqs = []
            for _ in range(3):
                frame = json.loads(ws_recv_text(sock, rx_buf))
                seqs.append(frame["account_seq_id"])
            self.assertEqual(seqs, [2, 3, 4])
        finally:
            sock.close()

    # Normal 3: /healthz and zero-PII /metrics Prometheus exposition
    def test_normal_03_healthz_and_metrics(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        conn.request("GET", "/healthz")
        h_resp = conn.getresponse()
        h_data = json.loads(h_resp.read().decode("utf-8"))
        self.assertEqual(h_resp.status, 200)
        self.assertEqual(h_data["status"], "ok")

        conn.request("GET", "/metrics")
        m_resp = conn.getresponse()
        m_text = m_resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(m_resp.status, 200)
        self.assertIn("mobile_delta_queue_depth", m_text)
        self.assertIn("mobile_delta_frames_sent_total", m_text)

    # Edge 1: FCM 503 fault injection keeps /healthz 200 OK with degraded_dependencies=["fcm"]
    def test_edge_01_fcm_503_graceful_degradation(self) -> None:
        fault_port = find_free_port()
        if self.go_bin and self.bin_native is not None:
            proc = subprocess.Popen(
                [str(self.bin_native)],
                cwd=str(GW_DIR),
                env={**os.environ, "PORT": str(fault_port), "FCM_FAULT_503": "true"},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif self.wsl_bin and self.bin_wsl is not None:
            proc = subprocess.Popen(
                [
                    self.wsl_bin,
                    "bash",
                    "-lc",
                    f"PORT={fault_port} FCM_FAULT_503=true {self.bin_wsl}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            self.fail("go CLI must be installed natively or via WSL")
        try:
            deadline = time.time() + 8.0
            while time.time() < deadline:
                try:
                    c = http.client.HTTPConnection("127.0.0.1", fault_port, timeout=1.0)
                    c.request("GET", "/healthz")
                    r = c.getresponse()
                    r.read()
                    c.close()
                    if r.status == 200:
                        break
                except OSError:
                    time.sleep(0.1)

            c = http.client.HTTPConnection("127.0.0.1", fault_port, timeout=5.0)
            payload = json.dumps({"symbol": "GLOB", "side": "SELL", "quantity": 50, "price_micros": 99000000})
            c.request("POST", "/v1/events/publish?account_id=acct-fcm-e2e", body=payload, headers=self._valid_headers())
            pub_r = c.getresponse()
            pub_r.read()
            self.assertEqual(pub_r.status, 200)

            c.request("GET", "/healthz")
            h_r = c.getresponse()
            h_data = json.loads(h_r.read().decode("utf-8"))
            c.close()
            self.assertEqual(h_r.status, 200)
            self.assertIn("fcm", h_data.get("degraded_dependencies", []))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    # Edge 2: Oversized payload > 64 KiB rejected with 413 ERR_PAYLOAD_TOO_LARGE
    def test_edge_02_payload_cap_413(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        oversized = b"X" * (64 * 1024 + 64)
        conn.request("POST", "/v1/events/publish?account_id=acct-big", body=oversized, headers=self._valid_headers())
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 413)
        self.assertIn("ERR_PAYLOAD_TOO_LARGE", body)

    # Adversarial 1: Unattested mobile client rejected with 401 ERR_ATTEST_FAIL
    def test_adversarial_01_missing_app_check_401(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        conn.request("GET", "/v1/fills/resume?account_id=acct-unauth&last_seen_seq=0")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 401)
        self.assertIn("ERR_ATTEST_FAIL", body)


if __name__ == "__main__":
    unittest.main()
