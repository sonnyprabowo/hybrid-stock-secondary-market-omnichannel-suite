import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

class InvalidSignature(Exception):
    """Raised when an Ed25519 signature fails verification."""


_ED25519_P = (1 << 255) - 19
_ED25519_L = (1 << 252) + 27742317777372353535851937790883648493
_ED25519_D = (-121665 * pow(121666, _ED25519_P - 2, _ED25519_P)) % _ED25519_P
_ED25519_I = pow(2, (_ED25519_P - 1) // 4, _ED25519_P)
_ED25519_NEUTRAL = (0, 1, 1, 0)


def _ed_xrecover(y: int) -> int:
    p = _ED25519_P
    xx = ((y * y - 1) * pow(_ED25519_D * y * y + 1, p - 2, p)) % p
    x = pow(xx, (p + 3) // 8, p)
    if (x * x - xx) % p != 0:
        x = (x * _ED25519_I) % p
    if x % 2 != 0:
        x = p - x
    return x


_ED25519_BY = (4 * pow(5, _ED25519_P - 2, _ED25519_P)) % _ED25519_P
_ED25519_BX = _ed_xrecover(_ED25519_BY)
_ED25519_B = (_ED25519_BX, _ED25519_BY, 1, (_ED25519_BX * _ED25519_BY) % _ED25519_P)


def _ed_point_add(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    p = _ED25519_P
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % p
    b = ((y1 + x1) * (y2 + x2)) % p
    c = (2 * _ED25519_D * t1 * t2) % p
    d = (2 * z1 * z2) % p
    e = (b - a) % p
    f = (d - c) % p
    g = (d + c) % p
    h = (b + a) % p
    return ((e * f) % p, (g * h) % p, (f * g) % p, (e * h) % p)


def _ed_scalarmult(pt: tuple[int, int, int, int], scalar: int) -> tuple[int, int, int, int]:
    acc = _ED25519_NEUTRAL
    cur = pt
    k = scalar
    while k > 0:
        if k & 1:
            acc = _ed_point_add(acc, cur)
        cur = _ed_point_add(cur, cur)
        k >>= 1
    return acc


def _ed_encode_point(pt: tuple[int, int, int, int]) -> bytes:
    p = _ED25519_P
    x, y, z, _ = pt
    z_inv = pow(z, p - 2, p)
    xp = (x * z_inv) % p
    yp = (y * z_inv) % p
    return (yp | ((xp & 1) << 255)).to_bytes(32, "little")


def _ed_decode_point(raw: bytes) -> tuple[int, int, int, int]:
    if len(raw) != 32:
        raise ValueError("Ed25519 point encoding must be 32 bytes")
    p = _ED25519_P
    y = int.from_bytes(raw, "little") & ((1 << 255) - 1)
    if y >= p:
        raise ValueError("Ed25519 y-coordinate out of range")
    sign_bit = raw[31] >> 7
    u = (y * y - 1) % p
    v = (_ED25519_D * y * y + 1) % p
    v3 = (v * v * v) % p
    v7 = (v3 * v3 * v) % p
    x = (u * v3 * pow((u * v7) % p, (p - 5) // 8, p)) % p
    if (v * x * x - u) % p != 0:
        if (v * x * x + u) % p == 0:
            x = (x * _ED25519_I) % p
        else:
            raise ValueError("Ed25519 point is not on curve")
    if x == 0 and sign_bit == 1:
        raise ValueError("Ed25519 non-canonical zero sign bit")
    if (x & 1) != sign_bit:
        x = p - x
    return (x, y, 1, (x * y) % p)


def _ed_points_equal(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> bool:
    p = _ED25519_P
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return (x1 * z2 - x2 * z1) % p == 0 and (y1 * z2 - y2 * z1) % p == 0


class Ed25519PublicKey:
    """Pure-Python RFC 8032 Ed25519 public key."""

    def __init__(self, raw: bytes, point: tuple[int, int, int, int]) -> None:
        self._raw = raw
        self._point = point

    @classmethod
    def from_public_bytes(cls, data: bytes) -> "Ed25519PublicKey":
        raw = bytes(data)
        point = _ed_decode_point(raw)
        return cls(raw, point)

    def public_bytes_raw(self) -> bytes:
        return self._raw

    def verify(self, signature: bytes, data: bytes) -> None:
        sig = bytes(signature)
        if len(sig) != 64:
            raise InvalidSignature("Ed25519 signature must be 64 bytes")
        r_bytes = sig[:32]
        s = int.from_bytes(sig[32:], "little")
        if s >= _ED25519_L:
            raise InvalidSignature("Ed25519 scalar S out of range")
        try:
            r_pt = _ed_decode_point(r_bytes)
        except ValueError as exc:
            raise InvalidSignature("Invalid Ed25519 R point") from exc
        k = int.from_bytes(hashlib.sha512(r_bytes + self._raw + data).digest(), "little") % _ED25519_L
        lhs = _ed_scalarmult(_ED25519_B, s)
        rhs = _ed_point_add(r_pt, _ed_scalarmult(self._point, k))
        if not _ed_points_equal(_ed_scalarmult(lhs, 8), _ed_scalarmult(rhs, 8)):
            raise InvalidSignature("Ed25519 signature verification failed")


class Ed25519PrivateKey:
    """Pure-Python RFC 8032 Ed25519 private key."""

    def __init__(self, seed: bytes) -> None:
        if len(seed) != 32:
            raise ValueError("Ed25519 private key seed must be 32 bytes")
        self._seed = seed
        digest = hashlib.sha512(seed).digest()
        scalar = int.from_bytes(digest[:32], "little")
        scalar &= (1 << 254) - 8
        scalar |= 1 << 254
        self._scalar = scalar
        self._prefix = digest[32:]
        pub_pt = _ed_scalarmult(_ED25519_B, scalar)
        self._public_bytes = _ed_encode_point(pub_pt)
        self._public_key = Ed25519PublicKey(self._public_bytes, pub_pt)

    @classmethod
    def generate(cls) -> "Ed25519PrivateKey":
        return cls(os.urandom(32))

    @classmethod
    def from_private_bytes(cls, data: bytes) -> "Ed25519PrivateKey":
        return cls(bytes(data))

    def public_key(self) -> Ed25519PublicKey:
        return self._public_key

    def sign(self, data: bytes) -> bytes:
        r = int.from_bytes(hashlib.sha512(self._prefix + data).digest(), "little") % _ED25519_L
        r_bytes = _ed_encode_point(_ed_scalarmult(_ED25519_B, r))
        k = (
            int.from_bytes(hashlib.sha512(r_bytes + self._public_bytes + data).digest(), "little")
            % _ED25519_L
        )
        s = (r + k * self._scalar) % _ED25519_L
        return r_bytes + s.to_bytes(32, "little")

REPO_ROOT = Path(__file__).resolve().parent.parent
SIGNED_UPDATES_TF = REPO_ROOT / "infra" / "aws" / "signed_updates_cdn.tf"
AWS_VARS_TF = REPO_ROOT / "infra" / "aws" / "variables.tf"
AWS_OUTS_TF = REPO_ROOT / "infra" / "aws" / "outputs.tf"


def canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    """Serialize manifest payload (excluding signature) deterministically for Ed25519."""
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sign_manifest(manifest_payload: dict[str, Any], private_key: Ed25519PrivateKey) -> dict[str, Any]:
    """Attach a cosign-compatible Ed25519 signature over the canonical manifest."""
    signed = dict(manifest_payload)
    signed.setdefault("signature_alg", "ed25519-cosign-v1")
    sig_bytes = private_key.sign(canonical_manifest_bytes(signed))
    signed["signature"] = base64.b64encode(sig_bytes).decode("ascii")
    return signed


def _is_supported_schema_version(version: Any) -> bool:
    if not isinstance(version, str):
        return False
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        return False
    major = int(match.group(1))
    return major == 1


def verify_and_install_update(
    manifest: dict[str, Any],
    installer_bytes: bytes,
    public_key: Ed25519PublicKey,
    target_path: Path,
) -> tuple[int, str]:
    """Verify schema_version, Ed25519 signature, and SHA-256 digest before atomic install."""
    if not _is_supported_schema_version(manifest.get("schema_version")):
        return (1, "rejected: missing or unsupported schema_version")

    sig_b64 = manifest.get("signature")
    expected_sha256 = manifest.get("sha256")
    if not isinstance(sig_b64, str) or not isinstance(expected_sha256, str):
        return (1, "rejected: missing signature or sha256")

    try:
        sig_bytes = base64.b64decode(sig_b64, validate=True)
    except Exception:
        return (2, "rejected: malformed base64 signature")

    try:
        public_key.verify(sig_bytes, canonical_manifest_bytes(manifest))
    except InvalidSignature:
        return (2, "rejected: invalid Ed25519 signature")

    actual_sha256 = hashlib.sha256(installer_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha256.lower(), expected_sha256.lower()):
        return (3, "rejected: SHA-256 digest mismatch")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".updater-", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(installer_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return (0, f"installed {manifest.get('version', 'unknown')} ({actual_sha256})")


class TestSignedUpdatesIaC(unittest.TestCase):
    def test_signed_updates_cdn_tf_exists(self) -> None:
        self.assertTrue(SIGNED_UPDATES_TF.is_file(), f"Missing {SIGNED_UPDATES_TF}")

    def test_terraform_fmt_tofu_fmt_and_tflint(self) -> None:
        self.assertTrue(SIGNED_UPDATES_TF.is_file(), f"Missing {SIGNED_UPDATES_TF}")
        fmt_ran = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            fmt_ran = True
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", str(SIGNED_UPDATES_TF)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                fmt_proc.returncode,
                0,
                f"terraform fmt -check failed:\n{fmt_proc.stdout}\n{fmt_proc.stderr}",
            )

        tofu_bin = shutil.which("tofu")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        if tofu_bin:
            fmt_ran = True
            tofu_fmt_proc = subprocess.run(
                [tofu_bin, "fmt", "-check", SIGNED_UPDATES_TF.name],
                cwd=str(SIGNED_UPDATES_TF.parent),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_fmt_proc.returncode,
                0,
                f"tofu fmt -check failed:\n{tofu_fmt_proc.stdout}\n{tofu_fmt_proc.stderr}",
            )
        elif wsl_bin:
            fmt_ran = True
            tofu_fmt_proc = subprocess.run(
                [
                    wsl_bin,
                    "--cd",
                    str(SIGNED_UPDATES_TF.parent),
                    "tofu",
                    "fmt",
                    "-check",
                    SIGNED_UPDATES_TF.name,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_fmt_proc.returncode,
                0,
                f"wsl tofu fmt -check failed:\n{tofu_fmt_proc.stdout}\n{tofu_fmt_proc.stderr}",
            )

        self.assertTrue(fmt_ran, "Neither terraform nor tofu CLI is installed to verify HCL formatting")

        tflint_bin = shutil.which("tflint")
        tflint_args = [
            f"--filter={SIGNED_UPDATES_TF.name}",
            "--disable-rule=terraform_required_version",
            "--disable-rule=terraform_required_providers",
        ]
        if tflint_bin:
            tflint_proc = subprocess.run(
                [tflint_bin, *tflint_args],
                cwd=str(SIGNED_UPDATES_TF.parent),
                capture_output=True,
                text=True,
                check=False,
            )
        elif wsl_bin:
            tflint_proc = subprocess.run(
                [wsl_bin, "--cd", str(SIGNED_UPDATES_TF.parent), "tflint", *tflint_args],
                capture_output=True,
                text=True,
                check=False,
            )
        else:
            self.fail("tflint CLI must be installed natively or via wsl on Windows")
        self.assertEqual(
            tflint_proc.returncode,
            0,
            f"tflint failed:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
        )

    def test_aws_root_coexistence_and_security_controls(self) -> None:
        content = SIGNED_UPDATES_TF.read_text(encoding="utf-8")
        aws_vars = AWS_VARS_TF.read_text(encoding="utf-8")
        aws_outs = AWS_OUTS_TF.read_text(encoding="utf-8")

        # Shared infra/aws root coexistence: must not collide with global_accelerator.tf provider/terraform blocks
        self.assertNotRegex(content, r"(?m)^\s*terraform\s*\{")
        self.assertNotRegex(content, r'(?m)^\s*provider\s+"aws"')
        self.assertNotRegex(content, r'(?m)^\s*variable\s+"')
        self.assertNotRegex(content, r'(?m)^\s*output\s+"')
        self.assertIn("aws_primary_region", aws_vars)
        self.assertIn("aws_failover_region", aws_vars)

        # CloudFront OAC + distribution + HTTPS/TLS + WAF + tags
        self.assertIn("aws_cloudfront_origin_access_control", content)
        self.assertRegex(content, r'signing_behavior\s*=\s*"always"')
        self.assertRegex(content, r'signing_protocol\s*=\s*"sigv4"')
        self.assertIn("aws_cloudfront_distribution", content)
        self.assertIn("updates.example.com", content)
        self.assertRegex(content, r"aliases\s*=\s*\[var\.updater_domain_name\]")
        self.assertRegex(content, r'viewer_protocol_policy\s*=\s*"redirect-to-https"')
        self.assertRegex(content, r'minimum_protocol_version\s*=\s*"TLSv1\.(?:2_2021|3_2025)"')
        self.assertRegex(content, r"web_acl_id\s*=\s*var\.updater_waf_web_acl_arn\b")
        self.assertIn("aws_cloudfront_response_headers_policy", content)
        self.assertIn("strict_transport_security", content)
        self.assertIn("content_type_options", content)
        self.assertRegex(content, r'app\s*=\s*"hybrid-stock-omnichannel-suite"')
        self.assertRegex(content, r'component\s*=\s*"signed-updates"')

        # S3 primary + failover CRR + KMS + public access block + lifecycle (180d installers/, preserve manifests/)
        self.assertIn("provider = aws.failover", content)
        self.assertIn("aws_s3_bucket_replication_configuration", content)
        self.assertIn("aws_s3_bucket_versioning", content)
        self.assertRegex(content, r"enable_key_rotation\s*=\s*true\b")
        self.assertIn("aws_s3_bucket_public_access_block", content)
        for pblock_attr in (
            "block_public_acls",
            "block_public_policy",
            "ignore_public_acls",
            "restrict_public_buckets",
        ):
            self.assertRegex(content, rf"{pblock_attr}\s*=\s*true\b")
        self.assertIn("aws_s3_bucket_lifecycle_configuration", content)
        self.assertRegex(content, r'prefix\s*=\s*"installers/"')
        self.assertIn("manifests/", content)
        self.assertRegex(
            aws_vars,
            r'variable\s+"updater_noncurrent_expire_days"[\s\S]*?default\s*=\s*180\b',
        )
        self.assertIn("updater_distribution_id", aws_outs)
        self.assertIn("aws_s3_bucket_policy", content)
        self.assertIn("s3:GetObject", content)
        self.assertIn("cloudfront.amazonaws.com", content)
        self.assertIn("AWS:SourceArn", content)


class TestSignedUpdaterVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self.private_key = Ed25519PrivateKey.generate()
        self.public_key = self.private_key.public_key()
        self.installer_bytes = b"HYBRID-STOCK-DESKTOP-BINARY-v1.0.0-" + (b"\x42" * 256)
        self.installer_sha256 = hashlib.sha256(self.installer_bytes).hexdigest()

    def test_rfc8032_section_7_1_vector_1(self) -> None:
        secret = bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
        )
        expected_pub = bytes.fromhex(
            "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
        )
        expected_sig = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        )
        priv = Ed25519PrivateKey.from_private_bytes(secret)
        pub = priv.public_key()
        self.assertEqual(pub.public_bytes_raw(), expected_pub)
        sig = priv.sign(b"")
        self.assertEqual(sig, expected_sig)
        pub.verify(sig, b"")
        pub_reloaded = Ed25519PublicKey.from_public_bytes(expected_pub)
        pub_reloaded.verify(expected_sig, b"")

    def test_normal_valid_signed_release_installs_atomically(self) -> None:
        manifest = sign_manifest(
            {
                "schema_version": "1.0.0",
                "version": "1.0.0",
                "status": "active",
                "artifact_url": "https://updates.example.com/installers/desktop-1.0.0.bin",
                "sha256": self.installer_sha256,
            },
            self.private_key,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "desktop-client.bin"
            code, msg = verify_and_install_update(
                manifest, self.installer_bytes, self.public_key, target
            )
            self.assertEqual(code, 0, msg)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), self.installer_bytes)

    def test_edge_additive_schema_v1_1_and_deprecated_rollback_manifest(self) -> None:
        # EXT-09: additive schema_version 1.1.0 with extra unknown fields
        additive_manifest = sign_manifest(
            {
                "schema_version": "1.1.0",
                "version": "1.1.0",
                "status": "active",
                "artifact_url": "https://updates.example.com/installers/desktop-1.1.0.bin",
                "sha256": self.installer_sha256,
                "release_channel": "stable",
                "delta_hint": {"enabled": True},
            },
            self.private_key,
        )
        # Deprecated prior release retains valid signature metadata for rollback verification
        deprecated_manifest = sign_manifest(
            {
                "schema_version": "1.0.0",
                "version": "0.9.9",
                "status": "deprecated",
                "artifact_url": "https://updates.example.com/installers/desktop-0.9.9.bin",
                "sha256": self.installer_sha256,
            },
            self.private_key,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            target_add = Path(tmpdir) / "desktop-1.1.0.bin"
            code_add, msg_add = verify_and_install_update(
                additive_manifest, self.installer_bytes, self.public_key, target_add
            )
            self.assertEqual(code_add, 0, msg_add)
            self.assertEqual(target_add.read_bytes(), self.installer_bytes)

            target_dep = Path(tmpdir) / "desktop-0.9.9.bin"
            code_dep, msg_dep = verify_and_install_update(
                deprecated_manifest, self.installer_bytes, self.public_key, target_dep
            )
            self.assertEqual(code_dep, 0, msg_dep)
            self.assertEqual(target_dep.read_bytes(), self.installer_bytes)

    def test_adversarial_tampered_binary_forged_sig_and_bad_schema_zero_mutation(self) -> None:
        valid_manifest = sign_manifest(
            {
                "schema_version": "1.0.0",
                "version": "1.0.0",
                "status": "active",
                "artifact_url": "https://updates.example.com/installers/desktop-1.0.0.bin",
                "sha256": self.installer_sha256,
            },
            self.private_key,
        )
        sentinel_bytes = b"EXISTING-TRUSTED-DESKTOP-BINARY"

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "desktop-client.bin"
            target.write_bytes(sentinel_bytes)

            # 1-byte tampered binary
            tampered_bin = bytearray(self.installer_bytes)
            tampered_bin[10] ^= 0x01
            code, _ = verify_and_install_update(
                valid_manifest, bytes(tampered_bin), self.public_key, target
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(target.read_bytes(), sentinel_bytes)

            # Forged Ed25519 signature from attacker key
            attacker_key = Ed25519PrivateKey.generate()
            forged_manifest = sign_manifest(
                {
                    "schema_version": "1.0.0",
                    "version": "1.0.0",
                    "status": "active",
                    "artifact_url": "https://updates.example.com/installers/desktop-1.0.0.bin",
                    "sha256": self.installer_sha256,
                },
                attacker_key,
            )
            code, _ = verify_and_install_update(
                forged_manifest, self.installer_bytes, self.public_key, target
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(target.read_bytes(), sentinel_bytes)

            # Tampered manifest JSON after signing
            tampered_manifest = dict(valid_manifest)
            tampered_manifest["artifact_url"] = "https://updates.example.com/installers/evil.bin"
            code, _ = verify_and_install_update(
                tampered_manifest, self.installer_bytes, self.public_key, target
            )
            self.assertNotEqual(code, 0)
            self.assertEqual(target.read_bytes(), sentinel_bytes)

            # Missing or downgraded schema_version
            for bad_ver in (None, "0.9.0", "2.0.0"):
                bad_schema_manifest = dict(valid_manifest)
                if bad_ver is None:
                    bad_schema_manifest.pop("schema_version", None)
                else:
                    bad_schema_manifest["schema_version"] = bad_ver
                code, _ = verify_and_install_update(
                    bad_schema_manifest, self.installer_bytes, self.public_key, target
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(target.read_bytes(), sentinel_bytes)


if __name__ == "__main__":
    unittest.main()
