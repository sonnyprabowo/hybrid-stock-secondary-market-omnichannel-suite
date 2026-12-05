pub mod backpressure;
pub mod gateway;
pub mod proto_wire;

pub use backpressure::{BackpressureShedError, BoundedOrderQueue, ERR_BACKPRESSURE_SHED, MAX_QUEUE_DEPTH};
pub use gateway::{
    DesktopGrpcGateway, GatewayError, SpannerOrderRecord, WorkspaceLayoutView,
    ANYCAST_FAILOVER_BUDGET_MS, DEFAULT_GRPC_PORT, ERR_RISK_HALT, ERR_UI_LAYOUT_FORBIDDEN,
    WORKLOAD_POOL,
};
pub use proto_wire::{
    frame_grpc_message, unframe_grpc_message, validate_schema_version, validate_synthetic_ticker,
    BookDelta, BookLevel, ExecutionFill, OrderIntent, ResumeFromSeq, RiskBreakerEvent, WireError,
    ALLOWED_SYNTHETIC_TICKERS, ERR_ATTEST_FAIL, ERR_PAYLOAD_TOO_LARGE, ERR_SCHEMA_INVALID,
    MAX_GRPC_FRAME_BYTES, SCHEMA_VERSION,
};
