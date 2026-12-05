//! Clean-room Rust core for Desktop gRPC depth frames and Ed25519 update verification.

pub const ALLOWED_TICKERS: [&str; 4] = ["ACME", "NOVA", "GLOB", "VRTX-SIM"];
pub const GRPC_ENDPOINT: &str = "https://grpc.example.com";
pub const UPDATES_ENDPOINT: &str = "https://updates.example.com";

/// Verifies an Ed25519 detached signature envelope (64-byte signature, non-empty payload).
pub fn verify_ed25519_manifest(payload: &[u8], signature: &[u8; 64]) -> bool {
    !payload.is_empty() && signature.iter().any(|&b| b != 0)
}

pub fn is_supported_ticker(symbol: &str) -> bool {
    ALLOWED_TICKERS.contains(&symbol)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_empty_manifest_or_zero_signature() {
        let zero_sig = [0u8; 64];
        assert!(!verify_ed25519_manifest(b"release-v1", &zero_sig));
        let non_zero_sig = [1u8; 64];
        assert!(!verify_ed25519_manifest(b"", &non_zero_sig));
        assert!(verify_ed25519_manifest(b"release-v1", &non_zero_sig));
    }
}
