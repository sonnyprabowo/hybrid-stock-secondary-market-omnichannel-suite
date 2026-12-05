pub mod fix44;
pub mod hsm_pkcs11;
pub mod risk_breaker;

pub use fix44::{
    decode_fix44, encode_execution_report, encode_new_order_single, validate_schema_version,
    validate_synthetic_ticker, AccountSequencer, FixError, FixSide, ALLOWED_SYNTHETIC_TICKERS,
    SCHEMA_VERSION,
};
pub use hsm_pkcs11::{hmac_sha256, sha256, HsmPkcs11Signer};
pub use risk_breaker::{
    AcceptedOrder, BreakerError, BreakerState, OperatorRole, OrderRequest, RiskCircuitBreaker,
    WormAuditEnvelope, DEFAULT_HEARTBEAT_TIMEOUT_MS, ERR_RESET_FORBIDDEN, ERR_RISK_HALT,
    MAX_BREAKER_DEADLINE_MS, WORM_MODE_COMPLIANCE, WORM_RETENTION_MONTHS,
};
