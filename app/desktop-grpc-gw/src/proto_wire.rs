//! Pure-std Protobuf v3 wire framing and gRPC 5-byte length-prefixed framing
//! matching `app/proto/trading/v1/trading.proto`.

use std::fmt;

pub const SCHEMA_VERSION: &str = "1.0.0";
pub const MAX_GRPC_FRAME_BYTES: usize = 1_048_576; // 1 MiB
pub const ALLOWED_SYNTHETIC_TICKERS: [&str; 4] = ["ACME", "NOVA", "GLOB", "VRTX-SIM"];
pub const ALLOWED_SIDES: [&str; 2] = ["BUY", "SELL"];
pub const ALLOWED_CHANNELS: [&str; 3] = ["WEB", "DESKTOP", "MOBILE"];
pub const ALLOWED_FRAME_TYPES: [&str; 2] = ["BOOK_DELTA", "SNAPSHOT"];

pub const ERR_SCHEMA_INVALID: &str = "ERR_SCHEMA_INVALID";
pub const ERR_ATTEST_FAIL: &str = "ERR_ATTEST_FAIL";
pub const ERR_PAYLOAD_TOO_LARGE: &str = "ERR_PAYLOAD_TOO_LARGE";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WireError {
    pub code: &'static str,
    pub message: String,
}

impl WireError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

impl fmt::Display for WireError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for WireError {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OrderIntent {
    pub schema_version: String,   // tag 1
    pub idempotency_key: String,  // tag 2
    pub account_id: String,       // tag 3
    pub symbol: String,           // tag 4
    pub side: String,             // tag 5
    pub quantity: i64,            // tag 6
    pub limit_price_micros: i64,  // tag 7
    pub channel: String,          // tag 8
    pub app_check_digest: String, // tag 9
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExecutionFill {
    pub schema_version: String,   // tag 1
    pub account_seq_id: u64,      // tag 2
    pub order_id: String,         // tag 3
    pub symbol: String,           // tag 4
    pub filled_qty: i64,          // tag 5
    pub fill_price_micros: i64,   // tag 6
    pub hsm_signature: String,    // tag 7
    pub executed_at_unix_ns: i64, // tag 8
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResumeFromSeq {
    pub schema_version: String, // tag 1
    pub account_id: String,     // tag 2
    pub last_seen_seq: u64,     // tag 3
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BookLevel {
    pub side: String,      // tag 1
    pub level: i32,        // tag 2
    pub price_micros: i64, // tag 3
    pub size: i64,         // tag 4
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BookDelta {
    pub schema_version: String,          // tag 1
    pub frame_type: String,              // tag 2
    pub symbol: String,                  // tag 3
    pub account_seq_id: u64,             // tag 4
    pub changed_levels: Vec<BookLevel>,  // tag 5
    pub snapshot_bytes: i64,             // tag 6
    pub delta_bytes: i64,                // tag 7
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RiskBreakerEvent {
    pub schema_version: String,  // tag 1
    pub event_type: String,      // tag 2
    pub actor_id: String,        // tag 3
    pub account_seq_id: u64,     // tag 4
    pub hsm_signature: String,   // tag 5
    pub reason: String,          // tag 6
    pub tripped_at_unix_ns: i64, // tag 7
}

pub fn validate_synthetic_ticker(symbol: &str) -> Result<(), WireError> {
    if ALLOWED_SYNTHETIC_TICKERS.contains(&symbol) {
        Ok(())
    } else {
        Err(WireError::new(
            ERR_SCHEMA_INVALID,
            format!("Symbol '{}' is not in allowed synthetic ticker allowlist", symbol),
        ))
    }
}

pub fn validate_schema_version(version: &str) -> Result<(u32, u32, u32), WireError> {
    let parts: Vec<&str> = version.split('.').collect();
    if parts.len() != 3 {
        return Err(WireError::new(
            ERR_SCHEMA_INVALID,
            format!("Invalid schema_version '{}'", version),
        ));
    }
    let parse_part = |s: &str| -> Result<u32, WireError> {
        if s.is_empty() || (s.len() > 1 && s.starts_with('0')) {
            return Err(WireError::new(
                ERR_SCHEMA_INVALID,
                format!("Invalid semver component '{}'", s),
            ));
        }
        s.parse::<u32>()
            .map_err(|_| WireError::new(ERR_SCHEMA_INVALID, format!("Non-numeric semver '{}'", s)))
    };
    let major = parse_part(parts[0])?;
    let minor = parse_part(parts[1])?;
    let patch = parse_part(parts[2])?;
    if major != 1 {
        return Err(WireError::new(
            ERR_SCHEMA_INVALID,
            format!("Unsupported major schema_version '{}'", version),
        ));
    }
    Ok((major, minor, patch))
}

pub fn encode_varint(mut value: u64, out: &mut Vec<u8>) {
    loop {
        let mut byte = (value & 0x7f) as u8;
        value >>= 7;
        if value != 0 {
            byte |= 0x80;
        }
        out.push(byte);
        if value == 0 {
            break;
        }
    }
}

pub fn decode_varint(buf: &[u8], offset: &mut usize) -> Result<u64, WireError> {
    let mut result: u64 = 0;
    let mut shift: u32 = 0;
    while *offset < buf.len() {
        let byte = buf[*offset];
        *offset += 1;
        if shift >= 64 {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "Varint overflow"));
        }
        result |= u64::from(byte & 0x7f) << shift;
        if (byte & 0x80) == 0 {
            return Ok(result);
        }
        shift += 7;
    }
    Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated varint"))
}

fn encode_tag(field_number: u32, wire_type: u8, out: &mut Vec<u8>) {
    encode_varint(((field_number as u64) << 3) | (wire_type as u64), out);
}

fn encode_string(field_number: u32, val: &str, out: &mut Vec<u8>) {
    if val.is_empty() {
        return;
    }
    encode_tag(field_number, 2, out);
    encode_varint(val.len() as u64, out);
    out.extend_from_slice(val.as_bytes());
}

fn encode_bytes(field_number: u32, val: &[u8], out: &mut Vec<u8>) {
    if val.is_empty() {
        return;
    }
    encode_tag(field_number, 2, out);
    encode_varint(val.len() as u64, out);
    out.extend_from_slice(val);
}

fn encode_uint64(field_number: u32, val: u64, out: &mut Vec<u8>) {
    if val == 0 {
        return;
    }
    encode_tag(field_number, 0, out);
    encode_varint(val, out);
}

fn decode_ld_bytes<'a>(buf: &'a [u8], offset: &mut usize) -> Result<&'a [u8], WireError> {
    let len = decode_varint(buf, offset)? as usize;
    if *offset + len > buf.len() {
        return Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated length-delimited field"));
    }
    let slice = &buf[*offset..*offset + len];
    *offset += len;
    Ok(slice)
}

fn decode_ld_string(buf: &[u8], offset: &mut usize) -> Result<String, WireError> {
    let slice = decode_ld_bytes(buf, offset)?;
    String::from_utf8(slice.to_vec())
        .map_err(|_| WireError::new(ERR_SCHEMA_INVALID, "Invalid UTF-8 in protobuf string"))
}

/// Skip unknown wire fields cleanly to preserve additive v1.x forward compatibility.
pub fn skip_unknown_field(wire_type: u8, buf: &[u8], offset: &mut usize) -> Result<(), WireError> {
    match wire_type {
        0 => {
            let _ = decode_varint(buf, offset)?;
            Ok(())
        }
        1 => {
            if *offset + 8 > buf.len() {
                return Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated 64-bit field"));
            }
            *offset += 8;
            Ok(())
        }
        2 => {
            let _ = decode_ld_bytes(buf, offset)?;
            Ok(())
        }
        5 => {
            if *offset + 4 > buf.len() {
                return Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated 32-bit field"));
            }
            *offset += 4;
            Ok(())
        }
        _ => Err(WireError::new(
            ERR_SCHEMA_INVALID,
            format!("Unsupported protobuf wire_type {}", wire_type),
        )),
    }
}

pub fn frame_grpc_message(payload: &[u8]) -> Result<Vec<u8>, WireError> {
    if payload.len() > MAX_GRPC_FRAME_BYTES {
        return Err(WireError::new(
            ERR_PAYLOAD_TOO_LARGE,
            format!(
                "gRPC frame {} bytes exceeds MAX_GRPC_FRAME_BYTES {}",
                payload.len(),
                MAX_GRPC_FRAME_BYTES
            ),
        ));
    }
    let mut framed = Vec::with_capacity(5 + payload.len());
    framed.push(0u8); // uncompressed
    framed.extend_from_slice(&(payload.len() as u32).to_be_bytes());
    framed.extend_from_slice(payload);
    Ok(framed)
}

pub fn unframe_grpc_message(framed: &[u8]) -> Result<&[u8], WireError> {
    if framed.len() < 5 {
        return Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated gRPC 5-byte header"));
    }
    let len = u32::from_be_bytes([framed[1], framed[2], framed[3], framed[4]]) as usize;
    if len > MAX_GRPC_FRAME_BYTES {
        return Err(WireError::new(
            ERR_PAYLOAD_TOO_LARGE,
            format!("gRPC frame length {} exceeds 1 MiB cap", len),
        ));
    }
    if framed.len() < 5 + len {
        return Err(WireError::new(ERR_SCHEMA_INVALID, "Truncated gRPC frame body"));
    }
    Ok(&framed[5..5 + len])
}

impl OrderIntent {
    pub fn validate(&self) -> Result<(), WireError> {
        validate_schema_version(&self.schema_version)?;
        if self.idempotency_key.is_empty()
            || self.idempotency_key.len() > 128
            || !self.idempotency_key.is_ascii()
        {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "Invalid idempotency_key"));
        }
        if self.account_id.is_empty() {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "account_id must be non-empty"));
        }
        validate_synthetic_ticker(&self.symbol)?;
        if !ALLOWED_SIDES.contains(&self.side.as_str()) {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "Invalid side"));
        }
        if self.quantity <= 0 || self.limit_price_micros <= 0 {
            return Err(WireError::new(
                ERR_SCHEMA_INVALID,
                "quantity and limit_price_micros must be > 0",
            ));
        }
        if !ALLOWED_CHANNELS.contains(&self.channel.as_str()) {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "Invalid channel"));
        }
        if self.channel == "MOBILE" && self.app_check_digest.is_empty() {
            return Err(WireError::new(ERR_ATTEST_FAIL, "MOBILE requires app_check_digest"));
        }
        Ok(())
    }

    pub fn encode_wire(&self) -> Result<Vec<u8>, WireError> {
        self.validate()?;
        let mut out = Vec::new();
        encode_string(1, &self.schema_version, &mut out);
        encode_string(2, &self.idempotency_key, &mut out);
        encode_string(3, &self.account_id, &mut out);
        encode_string(4, &self.symbol, &mut out);
        encode_string(5, &self.side, &mut out);
        encode_uint64(6, self.quantity as u64, &mut out);
        encode_uint64(7, self.limit_price_micros as u64, &mut out);
        encode_string(8, &self.channel, &mut out);
        encode_string(9, &self.app_check_digest, &mut out);
        Ok(out)
    }

    pub fn decode_wire(buf: &[u8]) -> Result<Self, WireError> {
        if buf.len() > MAX_GRPC_FRAME_BYTES {
            return Err(WireError::new(ERR_PAYLOAD_TOO_LARGE, "OrderIntent exceeds 1 MiB"));
        }
        let mut intent = OrderIntent {
            schema_version: String::new(),
            idempotency_key: String::new(),
            account_id: String::new(),
            symbol: String::new(),
            side: String::new(),
            quantity: 0,
            limit_price_micros: 0,
            channel: String::new(),
            app_check_digest: String::new(),
        };
        let mut offset = 0;
        while offset < buf.len() {
            let key = decode_varint(buf, &mut offset)?;
            let field_num = (key >> 3) as u32;
            let wire_type = (key & 0x07) as u8;
            match (field_num, wire_type) {
                (1, 2) => intent.schema_version = decode_ld_string(buf, &mut offset)?,
                (2, 2) => intent.idempotency_key = decode_ld_string(buf, &mut offset)?,
                (3, 2) => intent.account_id = decode_ld_string(buf, &mut offset)?,
                (4, 2) => intent.symbol = decode_ld_string(buf, &mut offset)?,
                (5, 2) => intent.side = decode_ld_string(buf, &mut offset)?,
                (6, 0) => intent.quantity = decode_varint(buf, &mut offset)? as i64,
                (7, 0) => intent.limit_price_micros = decode_varint(buf, &mut offset)? as i64,
                (8, 2) => intent.channel = decode_ld_string(buf, &mut offset)?,
                (9, 2) => intent.app_check_digest = decode_ld_string(buf, &mut offset)?,
                _ => skip_unknown_field(wire_type, buf, &mut offset)?,
            }
        }
        intent.validate()?;
        Ok(intent)
    }
}

impl ExecutionFill {
    pub fn encode_wire(&self) -> Result<Vec<u8>, WireError> {
        validate_schema_version(&self.schema_version)?;
        validate_synthetic_ticker(&self.symbol)?;
        let mut out = Vec::new();
        encode_string(1, &self.schema_version, &mut out);
        encode_uint64(2, self.account_seq_id, &mut out);
        encode_string(3, &self.order_id, &mut out);
        encode_string(4, &self.symbol, &mut out);
        encode_uint64(5, self.filled_qty as u64, &mut out);
        encode_uint64(6, self.fill_price_micros as u64, &mut out);
        encode_string(7, &self.hsm_signature, &mut out);
        encode_uint64(8, self.executed_at_unix_ns as u64, &mut out);
        Ok(out)
    }

    pub fn decode_wire(buf: &[u8]) -> Result<Self, WireError> {
        if buf.len() > MAX_GRPC_FRAME_BYTES {
            return Err(WireError::new(ERR_PAYLOAD_TOO_LARGE, "ExecutionFill exceeds 1 MiB"));
        }
        let mut fill = ExecutionFill {
            schema_version: String::new(),
            account_seq_id: 0,
            order_id: String::new(),
            symbol: String::new(),
            filled_qty: 0,
            fill_price_micros: 0,
            hsm_signature: String::new(),
            executed_at_unix_ns: 0,
        };
        let mut offset = 0;
        while offset < buf.len() {
            let key = decode_varint(buf, &mut offset)?;
            let field_num = (key >> 3) as u32;
            let wire_type = (key & 0x07) as u8;
            match (field_num, wire_type) {
                (1, 2) => fill.schema_version = decode_ld_string(buf, &mut offset)?,
                (2, 0) => fill.account_seq_id = decode_varint(buf, &mut offset)?,
                (3, 2) => fill.order_id = decode_ld_string(buf, &mut offset)?,
                (4, 2) => fill.symbol = decode_ld_string(buf, &mut offset)?,
                (5, 0) => fill.filled_qty = decode_varint(buf, &mut offset)? as i64,
                (6, 0) => fill.fill_price_micros = decode_varint(buf, &mut offset)? as i64,
                (7, 2) => fill.hsm_signature = decode_ld_string(buf, &mut offset)?,
                (8, 0) => fill.executed_at_unix_ns = decode_varint(buf, &mut offset)? as i64,
                _ => skip_unknown_field(wire_type, buf, &mut offset)?,
            }
        }
        validate_schema_version(&fill.schema_version)?;
        validate_synthetic_ticker(&fill.symbol)?;
        Ok(fill)
    }
}

impl BookDelta {
    pub fn encode_wire(&self) -> Result<Vec<u8>, WireError> {
        validate_schema_version(&self.schema_version)?;
        validate_synthetic_ticker(&self.symbol)?;
        if !ALLOWED_FRAME_TYPES.contains(&self.frame_type.as_str()) {
            return Err(WireError::new(ERR_SCHEMA_INVALID, "Invalid frame_type"));
        }
        let mut out = Vec::new();
        encode_string(1, &self.schema_version, &mut out);
        encode_string(2, &self.frame_type, &mut out);
        encode_string(3, &self.symbol, &mut out);
        encode_uint64(4, self.account_seq_id, &mut out);
        for lvl in &self.changed_levels {
            let mut sub = Vec::new();
            encode_string(1, &lvl.side, &mut sub);
            encode_uint64(2, lvl.level as u64, &mut sub);
            encode_uint64(3, lvl.price_micros as u64, &mut sub);
            encode_uint64(4, lvl.size as u64, &mut sub);
            encode_bytes(5, &sub, &mut out);
        }
        encode_uint64(6, self.snapshot_bytes as u64, &mut out);
        encode_uint64(7, self.delta_bytes as u64, &mut out);
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn order_intent_wire_roundtrip_and_v1_1_unknown_field_skip() {
        let intent = OrderIntent {
            schema_version: "1.1.0".to_string(),
            idempotency_key: "desk-001".to_string(),
            account_id: "acct-001".to_string(),
            symbol: "ACME".to_string(),
            side: "BUY".to_string(),
            quantity: 100,
            limit_price_micros: 142_500_000,
            channel: "DESKTOP".to_string(),
            app_check_digest: String::new(),
        };
        let mut wire = intent.encode_wire().expect("encode");
        // Append unknown additive field tag 99 (varint 42)
        encode_tag(99, 0, &mut wire);
        encode_varint(42, &mut wire);
        let decoded = OrderIntent::decode_wire(&wire).expect("decode");
        assert_eq!(decoded, intent);
    }

    #[test]
    fn frame_cap_enforced() {
        let oversized = vec![0u8; MAX_GRPC_FRAME_BYTES + 1];
        let err = frame_grpc_message(&oversized).unwrap_err();
        assert_eq!(err.code, ERR_PAYLOAD_TOO_LARGE);
    }
}
