use desktop_grpc_gw::{
    frame_grpc_message, DesktopGrpcGateway, OrderIntent, ResumeFromSeq, DEFAULT_GRPC_PORT,
};

fn main() {
    let mut gw = DesktopGrpcGateway::default();
    assert_eq!(gw.port, DEFAULT_GRPC_PORT);

    let intent = OrderIntent {
        schema_version: "1.0.0".to_string(),
        idempotency_key: "smoke-desk-001".to_string(),
        account_id: "acct-smoke-desk".to_string(),
        symbol: "ACME".to_string(),
        side: "BUY".to_string(),
        quantity: 100,
        limit_price_micros: 142_500_000,
        channel: "DESKTOP".to_string(),
        app_check_digest: String::new(),
    };
    let wire = intent.encode_wire().expect("encode wire");
    let framed = frame_grpc_message(&wire).expect("frame grpc");
    let resp_framed = gw.handle_framed_order_bytes(&framed).expect("handle frame");
    println!("desktop-grpc-gw port={} resp_bytes={}", gw.port, resp_framed.len());

    let replayed = gw.resume_from_seq(&ResumeFromSeq {
        schema_version: "1.0.0".to_string(),
        account_id: "acct-smoke-desk".to_string(),
        last_seen_seq: 0,
    });
    println!("replayed_count={}", replayed.len());
}
