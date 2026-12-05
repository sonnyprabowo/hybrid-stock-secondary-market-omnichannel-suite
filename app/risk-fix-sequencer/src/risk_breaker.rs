use std::fmt;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::fix44::{
    encode_new_order_single, validate_schema_version, validate_synthetic_ticker, AccountSequencer,
    FixError, FixSide, SCHEMA_VERSION,
};
use crate::hsm_pkcs11::HsmPkcs11Signer;

pub const DEFAULT_HEARTBEAT_TIMEOUT_MS: u64 = 2500;
pub const MAX_BREAKER_DEADLINE_MS: u64 = 5000;
pub const WORM_MODE_COMPLIANCE: &str = "COMPLIANCE";
pub const WORM_RETENTION_MONTHS: u32 = 84;
pub const ERR_RISK_HALT: &str = "ERR_RISK_HALT";
pub const ERR_RESET_FORBIDDEN: &str = "ERR_RESET_FORBIDDEN";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BreakerState {
    Armed,
    Tripped,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OperatorRole {
    RiskPlatformOperator,
    Trader,
    ReadOnlyAuditor,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WormAuditEnvelope {
    pub schema_version: String,
    pub worm_mode: String,
    pub retention_months: u32,
    pub event_type: String,
    pub actor_id: String,
    pub account_seq_id: u64,
    pub hsm_signature: String,
    pub reason: String,
    pub tripped_at_unix_ns: u128,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OrderRequest {
    pub schema_version: String,
    pub cl_ord_id: String,
    pub account_id: String,
    pub symbol: String,
    pub side: FixSide,
    pub quantity: u64,
    pub limit_price_micros: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AcceptedOrder {
    pub account_seq_id: u64,
    pub fix_frame: Vec<u8>,
    pub hsm_signature: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BreakerError {
    InvalidConfig(String),
    RiskHalt {
        http_status: u16,
        code: &'static str,
        reason: String,
    },
    ResetForbidden {
        http_status: u16,
        code: &'static str,
        reason: String,
    },
    Contract(FixError),
}

impl fmt::Display for BreakerError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            BreakerError::InvalidConfig(msg) => write!(f, "Invalid breaker config: {msg}"),
            BreakerError::RiskHalt {
                http_status,
                code,
                reason,
            } => write!(f, "{http_status} {code}: {reason}"),
            BreakerError::ResetForbidden {
                http_status,
                code,
                reason,
            } => write!(f, "{http_status} {code}: {reason}"),
            BreakerError::Contract(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for BreakerError {}

impl From<FixError> for BreakerError {
    fn from(value: FixError) -> Self {
        BreakerError::Contract(value)
    }
}

fn unix_ns_now() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
}

pub struct RiskCircuitBreaker {
    signer: HsmPkcs11Signer,
    heartbeat_timeout: Duration,
    last_heartbeat: Instant,
    state: BreakerState,
    sequencer: AccountSequencer,
    audit_seq: u64,
    worm_ledger: Vec<WormAuditEnvelope>,
}

impl RiskCircuitBreaker {
    pub fn new(signer: HsmPkcs11Signer, heartbeat_timeout_ms: u64) -> Result<Self, BreakerError> {
        if heartbeat_timeout_ms == 0 || heartbeat_timeout_ms >= MAX_BREAKER_DEADLINE_MS {
            return Err(BreakerError::InvalidConfig(format!(
                "heartbeat_timeout_ms must be in 1..{MAX_BREAKER_DEADLINE_MS}, got {heartbeat_timeout_ms}"
            )));
        }
        Ok(Self {
            signer,
            heartbeat_timeout: Duration::from_millis(heartbeat_timeout_ms),
            last_heartbeat: Instant::now(),
            state: BreakerState::Armed,
            sequencer: AccountSequencer::new(),
            audit_seq: 0,
            worm_ledger: Vec::new(),
        })
    }

    pub fn state(&self) -> BreakerState {
        self.state
    }

    pub fn heartbeat_timeout_ms(&self) -> u64 {
        self.heartbeat_timeout.as_millis() as u64
    }

    pub fn worm_ledger(&self) -> &[WormAuditEnvelope] {
        &self.worm_ledger
    }

    pub fn heartbeat(&mut self) {
        if self.state == BreakerState::Armed {
            self.last_heartbeat = Instant::now();
        }
    }

    fn emit_worm_event(&mut self, event_type: &str, actor_id: &str, reason: &str) -> WormAuditEnvelope {
        self.audit_seq = self.audit_seq.saturating_add(1);
        let ts = unix_ns_now();
        let canonical = format!(
            "{SCHEMA_VERSION}|{WORM_MODE_COMPLIANCE}|{WORM_RETENTION_MONTHS}|{event_type}|{actor_id}|{}|{reason}|{ts}",
            self.audit_seq
        );
        let sig = self.signer.sign(canonical.as_bytes());
        let env = WormAuditEnvelope {
            schema_version: SCHEMA_VERSION.to_string(),
            worm_mode: WORM_MODE_COMPLIANCE.to_string(),
            retention_months: WORM_RETENTION_MONTHS,
            event_type: event_type.to_string(),
            actor_id: actor_id.to_string(),
            account_seq_id: self.audit_seq,
            hsm_signature: sig,
            reason: reason.to_string(),
            tripped_at_unix_ns: ts,
        };
        self.worm_ledger.push(env.clone());
        env
    }

    pub fn inject_link_loss(&mut self, actor_id: &str, reason: &str) -> WormAuditEnvelope {
        self.state = BreakerState::Tripped;
        self.emit_worm_event("RISK_BREAKER_TRIP", actor_id, reason)
    }

    pub fn check_deadline(&mut self) -> Result<(), BreakerError> {
        if self.state == BreakerState::Armed && self.last_heartbeat.elapsed() >= self.heartbeat_timeout {
            self.state = BreakerState::Tripped;
            self.emit_worm_event(
                "RISK_BREAKER_TRIP",
                "risk-watchdog",
                "HEARTBEAT_TIMEOUT_FAIL_CLOSED",
            );
        }
        if self.state == BreakerState::Tripped {
            return Err(BreakerError::RiskHalt {
                http_status: 503,
                code: ERR_RISK_HALT,
                reason: "On-premises risk circuit breaker is TRIPPED (fail-closed)".into(),
            });
        }
        Ok(())
    }

    pub fn submit_order(&mut self, order: &OrderRequest) -> Result<AcceptedOrder, BreakerError> {
        self.check_deadline()?;
        validate_schema_version(&order.schema_version)?;
        validate_synthetic_ticker(&order.symbol)?;

        let seq_id = self.sequencer.next_seq(&order.account_id)?;
        let fix_frame = encode_new_order_single(
            &order.cl_ord_id,
            &order.account_id,
            &order.symbol,
            order.side,
            order.quantity,
            order.limit_price_micros,
            seq_id,
        )?;
        let hsm_signature = self.signer.sign(&fix_frame);
        Ok(AcceptedOrder {
            account_seq_id: seq_id,
            fix_frame,
            hsm_signature,
        })
    }

    pub fn reset(
        &mut self,
        actor_id: &str,
        role: OperatorRole,
        mfa_challenge_digest: &str,
        mfa_verified: bool,
    ) -> Result<WormAuditEnvelope, BreakerError> {
        if actor_id.is_empty() {
            return Err(BreakerError::ResetForbidden {
                http_status: 403,
                code: ERR_RESET_FORBIDDEN,
                reason: "actor_id is required".into(),
            });
        }
        if role != OperatorRole::RiskPlatformOperator {
            return Err(BreakerError::ResetForbidden {
                http_status: 403,
                code: ERR_RESET_FORBIDDEN,
                reason: "Reset strictly restricted to RISK_PLATFORM_OPERATOR".into(),
            });
        }
        if !mfa_verified || !is_valid_mfa_digest(mfa_challenge_digest) {
            return Err(BreakerError::ResetForbidden {
                http_status: 403,
                code: ERR_RESET_FORBIDDEN,
                reason: "Verified hardware-backed MFA assertion is required".into(),
            });
        }

        self.state = BreakerState::Armed;
        self.last_heartbeat = Instant::now();
        Ok(self.emit_worm_event(
            "RISK_BREAKER_RESET",
            actor_id,
            "HARDWARE_MFA_OPERATOR_RESET",
        ))
    }
}

fn is_valid_mfa_digest(digest: &str) -> bool {
    digest.len() >= 16
        && (digest.starts_with("fido2-") || digest.starts_with("yubikey-") || digest.starts_with("webauthn-"))
        && digest.is_ascii()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::thread;

    fn test_signer() -> HsmPkcs11Signer {
        HsmPkcs11Signer::new(0, "test-key", b"unit-test-secret".to_vec())
    }

    #[test]
    fn test_deadline_config_rejects_ge_5000ms() {
        assert!(RiskCircuitBreaker::new(test_signer(), 4999).is_ok());
        assert!(RiskCircuitBreaker::new(test_signer(), 5000).is_err());
        assert!(RiskCircuitBreaker::new(test_signer(), 0).is_err());
    }

    #[test]
    fn test_real_clock_trip_and_mfa_operator_reset() {
        let mut breaker = RiskCircuitBreaker::new(test_signer(), 80).unwrap();
        let req = OrderRequest {
            schema_version: "1.0.0".into(),
            cl_ord_id: "ord-1".into(),
            account_id: "acct-1".into(),
            symbol: "ACME".into(),
            side: FixSide::Buy,
            quantity: 100,
            limit_price_micros: 142_500_000,
        };
        let ok = breaker.submit_order(&req).unwrap();
        assert_eq!(ok.account_seq_id, 1);

        thread::sleep(Duration::from_millis(120));
        let err = breaker.submit_order(&req).unwrap_err();
        assert!(matches!(
            err,
            BreakerError::RiskHalt {
                http_status: 503,
                code: ERR_RISK_HALT,
                ..
            }
        ));
        assert_eq!(breaker.state(), BreakerState::Tripped);
        assert_eq!(breaker.worm_ledger().last().unwrap().retention_months, 84);
        assert_eq!(breaker.worm_ledger().last().unwrap().worm_mode, "COMPLIANCE");

        let denied = breaker
            .reset(
                "trader-1",
                OperatorRole::Trader,
                "fido2-sha256-0123456789abcdef",
                true,
            )
            .unwrap_err();
        assert!(matches!(
            denied,
            BreakerError::ResetForbidden {
                http_status: 403,
                code: ERR_RESET_FORBIDDEN,
                ..
            }
        ));
        assert_eq!(breaker.state(), BreakerState::Tripped);

        let reset_env = breaker
            .reset(
                "op-mfa-001",
                OperatorRole::RiskPlatformOperator,
                "fido2-sha256-0123456789abcdef",
                true,
            )
            .unwrap();
        assert_eq!(reset_env.event_type, "RISK_BREAKER_RESET");
        assert_eq!(reset_env.retention_months, 84);
        assert_eq!(breaker.state(), BreakerState::Armed);
    }
}
