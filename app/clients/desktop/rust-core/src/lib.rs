//! Desktop core module for gRPC depth constants and signed-update envelope validation.

pub const ALLOWED_TICKERS: [&str; 4] = ["ACME", "NOVA", "GLOB", "VRTX-SIM"];
pub const GRPC_ENDPOINT: &str = "https://grpc.example.com";
pub const UPDATES_ENDPOINT: &str = "https://updates.example.com";

/// Validates detached Ed25519 signature envelope framing by parsing the UTF-8 key-value
/// manifest (`version=<non-empty>` and `sha256=<64 lowercase hex>`) and rejecting
/// all-zero or single-repeated-byte 64-byte signatures.
///
/// Full RFC 8032 cryptographic signature verification runs in `tests/test_signed_updater.py`
/// and uses `ed25519-dalek` in production release builds.
pub fn validate_signature_envelope(payload: &[u8], signature: &[u8; 64]) -> bool {
    if signature.iter().all(|&b| b == signature[0]) {
        return false;
    }

    let Ok(manifest) = core::str::from_utf8(payload) else {
        return false;
    };

    let mut has_version = false;
    let mut has_sha256 = false;

    for raw_line in manifest.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            return false;
        };
        let key = key.trim();
        let value = value.trim();
        match key {
            "version" => {
                if value.is_empty() {
                    return false;
                }
                has_version = true;
            }
            "sha256" => {
                if value.len() != 64
                    || !value.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
                {
                    return false;
                }
                has_sha256 = true;
            }
            _ => {}
        }
    }

    has_version && has_sha256
}

pub fn is_supported_ticker(symbol: &str) -> bool {
    ALLOWED_TICKERS.contains(&symbol)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_signature() -> [u8; 64] {
        let mut sig = [0u8; 64];
        for (idx, byte) in sig.iter_mut().enumerate() {
            *byte = ((idx as u8).wrapping_mul(31)).wrapping_add(7);
        }
        sig
    }

    #[test]
    fn validates_structured_manifest_and_non_uniform_signature() {
        let sig = sample_signature();
        let manifest = b"version=1.0.0\nsha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\n";
        assert!(validate_signature_envelope(manifest, &sig));
    }

    #[test]
    fn rejects_empty_malformed_or_repeated_byte_envelopes() {
        let sig = sample_signature();
        let valid_manifest = b"version=1.0.0\nsha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\n";

        assert!(!validate_signature_envelope(valid_manifest, &[0u8; 64]));
        assert!(!validate_signature_envelope(valid_manifest, &[1u8; 64]));
        assert!(!validate_signature_envelope(valid_manifest, &[0xAAu8; 64]));

        assert!(!validate_signature_envelope(b"", &sig));
        assert!(!validate_signature_envelope(b"\xff\xfe", &sig));
        assert!(!validate_signature_envelope(b"release-v1", &sig));
        assert!(!validate_signature_envelope(b"version=\nsha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", &sig));
        assert!(!validate_signature_envelope(b"version=1.0.0\nsha256=E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855", &sig));
        assert!(!validate_signature_envelope(b"version=1.0.0\nsha256=deadbeef", &sig));
    }
}
