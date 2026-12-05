use risk_fix_sequencer::{
    decode_fix44, FixSide, HsmPkcs11Signer, OperatorRole, OrderRequest, RiskCircuitBreaker,
    DEFAULT_HEARTBEAT_TIMEOUT_MS,
};

fn main() {
    let signer = HsmPkcs11Signer::new(
        0,
        "onprem-risk-core-key-01",
        b"ephemeral-smoke-test-key".to_vec(),
    );
    let mut breaker =
        RiskCircuitBreaker::new(signer, DEFAULT_HEARTBEAT_TIMEOUT_MS).expect("valid deadline");

    let order = OrderRequest {
        schema_version: "1.0.0".to_string(),
        cl_ord_id: "smoke-ord-001".to_string(),
        account_id: "acct-smoke-001".to_string(),
        symbol: "ACME".to_string(),
        side: FixSide::Buy,
        quantity: 100,
        limit_price_micros: 142_500_000,
    };

    let accepted = breaker.submit_order(&order).expect("armed order accepted");
    let decoded = decode_fix44(&accepted.fix_frame).expect("valid FIX 4.4 frame");
    println!(
        "accepted seq={} symbol={} sig={}",
        accepted.account_seq_id,
        decoded.get(&55).map(String::as_str).unwrap_or(""),
        accepted.hsm_signature
    );

    let trip_env = breaker.inject_link_loss("smoke-watchdog", "LINK_SEVERANCE_DRILL");
    println!(
        "tripped event={} worm_mode={} retention_months={}",
        trip_env.event_type, trip_env.worm_mode, trip_env.retention_months
    );

    let reset_env = breaker
        .reset(
            "op-mfa-001",
            OperatorRole::RiskPlatformOperator,
            "fido2-sha256-0123456789abcdef",
            true,
        )
        .expect("authorized MFA operator reset");
    println!(
        "reset event={} actor={} sig={}",
        reset_env.event_type, reset_env.actor_id, reset_env.hsm_signature
    );
}
