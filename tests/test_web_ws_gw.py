"""Live WSL Go + HTTP/RFC6455 integration tests for app/web-ws-gw (TASK-012)."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import time
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
GO_DIR = REPO_ROOT / "app" / "web-ws-gw"


def to_wsl_path(win_path: pathlib.Path) -> str:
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


class TestWebWsGateway(unittest.TestCase):
    """3+2+1 verification suite for Go Web WSS & Idempotent REST Gateway."""

    def test_01_pure_stdlib_gomod_and_required_files(self) -> None:
        required = [
            "go.mod",
            "go.sum",
            "cmd/server/main.go",
            "idempotency.go",
            "gateway.go",
            "ws.go",
            "gateway_test.go",
        ]
        for rel in required:
            self.assertTrue((GO_DIR / rel).is_file(), f"Missing {rel}")

        gomod_text = (GO_DIR / "go.mod").read_text(encoding="utf-8")
        self.assertIn("module example.com/hybrid-stock-omnichannel-suite/app/web-ws-gw", gomod_text)
        self.assertNotIn("require (", gomod_text)
        self.assertNotIn("require ", gomod_text)

    def test_02_wsl_go_test_passes(self) -> None:
        go_bin = shutil.which("go")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        if go_bin:
            proc = subprocess.run(
                [go_bin, "test", "-v", "./..."],
                cwd=str(GO_DIR),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        elif wsl_bin:
            wsl_dir = to_wsl_path(GO_DIR)
            proc = subprocess.run(
                [wsl_bin, "bash", "-lc", f"cd '{wsl_dir}' && go test -v ./..."],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        else:
            self.fail("go CLI must be installed natively or via WSL")
        self.assertEqual(
            proc.returncode,
            0,
            f"go test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("PASS", proc.stdout)
        self.assertNotIn("SKIP", proc.stdout)

    def test_03_live_server_rest_idempotency_and_ws_quotes(self) -> None:
        go_bin = shutil.which("go")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        port = find_free_port()
        if go_bin:
            proc = subprocess.Popen(
                [go_bin, "run", "./cmd/server"],
                cwd=str(GO_DIR),
                env={**os.environ, "WEB_WS_GW_ADDR": f"127.0.0.1:{port}"},
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        elif wsl_bin:
            wsl_dir = to_wsl_path(GO_DIR)
            proc = subprocess.Popen(
                [wsl_bin, "bash", "-lc", f"cd '{wsl_dir}' && WEB_WS_GW_ADDR=127.0.0.1:{port} go run ./cmd/server"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        else:
            self.fail("go CLI must be installed natively or via WSL")
        try:
            deadline = time.monotonic() + 30.0
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    out, err = proc.communicate(timeout=5)
                    self.fail(f"Go server exited early ({proc.returncode}): {out}\n{err}")
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.0)
                    conn.request("GET", "/healthz")
                    resp = conn.getresponse()
                    resp.read()
                    conn.close()
                    if resp.status == 200:
                        ready = True
                        break
                except OSError:
                    time.sleep(0.2)
            self.assertTrue(ready, "Timed out waiting for live web-ws-gw server /healthz")

            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer live-oidc-jwt-token-001",
                "Idempotency-Key": "live-idem-acme-001",
            }
            body = json.dumps(
                {
                    "schema_version": "1.1.0",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 25,
                    "limit_price_micros": 142500000,
                    "additive_note": "ignored-safely",
                }
            )
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
            conn.request("POST", "/v1/orders", body=body, headers=headers)
            r1 = conn.getresponse()
            d1 = json.loads(r1.read().decode("utf-8"))
            self.assertEqual(r1.status, 201)

            # Retry identical payload -> identical order_id
            conn.request("POST", "/v1/orders", body=body, headers=headers)
            r2 = conn.getresponse()
            d2 = json.loads(r2.read().decode("utf-8"))
            self.assertEqual(r2.status, 201)
            self.assertEqual(d1["order_id"], d2["order_id"])

            # Conflicting payload -> 409 ERR_IDEMPOTENCY_CONFLICT
            bad_body = json.dumps(
                {
                    "schema_version": "1.0.0",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 99,
                    "limit_price_micros": 142500000,
                }
            )
            conn.request("POST", "/v1/orders", body=bad_body, headers=headers)
            r3 = conn.getresponse()
            raw3 = r3.read().decode("utf-8")
            self.assertEqual(r3.status, 409)
            self.assertIn("ERR_IDEMPOTENCY_CONFLICT", raw3)

            # INV-07 UI layout injection -> 400 ERR_LEDGER_LAYOUT_FORBIDDEN
            layout_headers = dict(headers)
            layout_headers["Idempotency-Key"] = "live-idem-layout-001"
            layout_body = json.dumps(
                {
                    "schema_version": "1.0.0",
                    "symbol": "NOVA",
                    "side": "SELL",
                    "quantity": 10,
                    "limit_price_micros": 5000000,
                    "ui_layout": {"cols": 3},
                }
            )
            conn.request("POST", "/v1/orders", body=layout_body, headers=layout_headers)
            r4 = conn.getresponse()
            raw4 = r4.read().decode("utf-8")
            self.assertEqual(r4.status, 400)
            self.assertIn("ERR_LEDGER_LAYOUT_FORBIDDEN", raw4)

            # Metrics -> zero PII
            conn.request("GET", "/metrics")
            rm = conn.getresponse()
            metrics_txt = rm.read().decode("utf-8")
            self.assertEqual(rm.status, 200)
            self.assertIn("order_api_requests_total", metrics_txt)
            self.assertNotIn("account_id=", metrics_txt)
            conn.close()

            # Live RFC 6455 WebSocket quote check
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as ws:
                handshake = (
                    f"GET /ws/quotes HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {ws_key}\r\n"
                    f"Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode("ascii")
                ws.sendall(handshake)
                buf = b""
                while b"\r\n\r\n" not in buf:
                    chunk = ws.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                hdr_part, rest = buf.split(b"\r\n\r\n", 1)
                hdr_str = hdr_part.decode("ascii")
                self.assertIn("101 Switching Protocols", hdr_str)
                expected_accept = base64.b64encode(
                    hashlib.sha1((ws_key + "258EAFA5-E914-47FA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                self.assertIn(expected_accept, hdr_str)

                while len(rest) < 2:
                    rest += ws.recv(4096)
                opcode = rest[0] & 0x0F
                self.assertEqual(opcode, 0x01)
                plen = rest[1] & 0x7F
                idx = 2
                if plen == 126:
                    while len(rest) < 4:
                        rest += ws.recv(4096)
                    plen = struct.unpack("!H", rest[2:4])[0]
                    idx = 4
                while len(rest) < idx + plen:
                    rest += ws.recv(4096)
                quote = json.loads(rest[idx : idx + plen].decode("utf-8"))
                self.assertIn(quote["symbol"], {"ACME", "NOVA", "GLOB", "VRTX-SIM"})
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
