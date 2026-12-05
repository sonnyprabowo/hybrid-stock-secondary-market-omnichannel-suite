use std::collections::{BTreeMap, HashMap};
use std::fmt;

pub const SCHEMA_VERSION: &str = "1.0.0";
pub const FIX_BEGIN_STRING: &str = "FIX.4.4";
pub const SOH: u8 = 0x01;
pub const ALLOWED_SYNTHETIC_TICKERS: [&str; 4] = ["ACME", "NOVA", "GLOB", "VRTX-SIM"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FixError {
    InvalidTicker(String),
    InvalidSchemaVersion(String),
    InvalidField(String),
    NonMonotonicSeq {
        account_id: String,
        expected_gt: u64,
        got: u64,
    },
    SeqOverflow(String),
    MalformedMessage(String),
    ChecksumMismatch {
        expected: String,
        actual: String,
    },
    BodyLengthMismatch {
        expected: usize,
        actual: usize,
    },
}

impl fmt::Display for FixError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            FixError::InvalidTicker(sym) => {
                write!(f, "ERR_SCHEMA_INVALID: unsupported synthetic ticker '{sym}'")
            }
            FixError::InvalidSchemaVersion(ver) => {
                write!(f, "ERR_SCHEMA_INVALID: unsupported schema_version '{ver}'")
            }
            FixError::InvalidField(msg) => write!(f, "ERR_SCHEMA_INVALID: {msg}"),
            FixError::NonMonotonicSeq {
                account_id,
                expected_gt,
                got,
            } => write!(
                f,
                "Non-monotonic account_seq_id for '{account_id}': expected > {expected_gt}, got {got}"
            ),
            FixError::SeqOverflow(acct) => write!(f, "Sequence overflow for '{acct}'"),
            FixError::MalformedMessage(msg) => write!(f, "Malformed FIX 4.4 frame: {msg}"),
            FixError::ChecksumMismatch { expected, actual } => {
                write!(f, "FIX 4.4 checksum mismatch: expected {expected}, got {actual}")
            }
            FixError::BodyLengthMismatch { expected, actual } => {
                write!(f, "FIX 4.4 BodyLength mismatch: expected {expected}, got {actual}")
            }
        }
    }
}

impl std::error::Error for FixError {}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FixSide {
    Buy,
    Sell,
}

impl FixSide {
    pub fn as_fix_tag(self) -> &'static str {
        match self {
            FixSide::Buy => "1",
            FixSide::Sell => "2",
        }
    }

    pub fn from_str_or_tag(raw: &str) -> Result<Self, FixError> {
        match raw {
            "BUY" | "1" => Ok(FixSide::Buy),
            "SELL" | "2" => Ok(FixSide::Sell),
            _ => Err(FixError::InvalidField(format!("invalid side '{raw}'"))),
        }
    }
}

pub fn validate_synthetic_ticker(symbol: &str) -> Result<(), FixError> {
    if ALLOWED_SYNTHETIC_TICKERS.contains(&symbol) {
        Ok(())
    } else {
        Err(FixError::InvalidTicker(symbol.to_string()))
    }
}

pub fn validate_schema_version(schema_version: &str) -> Result<(), FixError> {
    let parts: Vec<&str> = schema_version.split('.').collect();
    if parts.len() != 3 {
        return Err(FixError::InvalidSchemaVersion(schema_version.to_string()));
    }
    let major = parts[0]
        .parse::<u32>()
        .map_err(|_| FixError::InvalidSchemaVersion(schema_version.to_string()))?;
    let _minor = parts[1]
        .parse::<u32>()
        .map_err(|_| FixError::InvalidSchemaVersion(schema_version.to_string()))?;
    let _patch = parts[2]
        .parse::<u32>()
        .map_err(|_| FixError::InvalidSchemaVersion(schema_version.to_string()))?;
    if major != 1 {
        return Err(FixError::InvalidSchemaVersion(schema_version.to_string()));
    }
    Ok(())
}

#[derive(Debug, Default)]
pub struct AccountSequencer {
    counters: HashMap<String, u64>,
}

impl AccountSequencer {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn current_seq(&self, account_id: &str) -> u64 {
        *self.counters.get(account_id).unwrap_or(&0)
    }

    pub fn next_seq(&mut self, account_id: &str) -> Result<u64, FixError> {
        if account_id.is_empty() {
            return Err(FixError::InvalidField("account_id must be non-empty".into()));
        }
        let entry = self.counters.entry(account_id.to_string()).or_insert(0);
        let next = entry
            .checked_add(1)
            .ok_or_else(|| FixError::SeqOverflow(account_id.to_string()))?;
        *entry = next;
        Ok(next)
    }

    pub fn record_monotonic_seq(&mut self, account_id: &str, seq: u64) -> Result<u64, FixError> {
        if account_id.is_empty() {
            return Err(FixError::InvalidField("account_id must be non-empty".into()));
        }
        let current = self.current_seq(account_id);
        if seq <= current {
            return Err(FixError::NonMonotonicSeq {
                account_id: account_id.to_string(),
                expected_gt: current,
                got: seq,
            });
        }
        self.counters.insert(account_id.to_string(), seq);
        Ok(seq)
    }
}

fn compute_fix_checksum(bytes: &[u8]) -> String {
    let sum: u32 = bytes.iter().map(|&b| u32::from(b)).sum();
    format!("{:03}", sum % 256)
}

fn frame_fix44_body(body_fields: &[(u32, &str)]) -> Vec<u8> {
    let mut body = Vec::with_capacity(256);
    for (tag, val) in body_fields {
        body.extend_from_slice(tag.to_string().as_bytes());
        body.push(b'=');
        body.extend_from_slice(val.as_bytes());
        body.push(SOH);
    }

    let mut frame = Vec::with_capacity(32 + body.len() + 8);
    frame.extend_from_slice(format!("8={FIX_BEGIN_STRING}").as_bytes());
    frame.push(SOH);
    frame.extend_from_slice(format!("9={}", body.len()).as_bytes());
    frame.push(SOH);
    frame.extend_from_slice(&body);

    let checksum = compute_fix_checksum(&frame);
    frame.extend_from_slice(format!("10={checksum}").as_bytes());
    frame.push(SOH);
    frame
}

pub fn encode_new_order_single(
    cl_ord_id: &str,
    account_id: &str,
    symbol: &str,
    side: FixSide,
    quantity: u64,
    price_micros: u64,
    account_seq_id: u64,
) -> Result<Vec<u8>, FixError> {
    if cl_ord_id.is_empty() || account_id.is_empty() {
        return Err(FixError::InvalidField(
            "cl_ord_id and account_id must be non-empty".into(),
        ));
    }
    if quantity == 0 || price_micros == 0 {
        return Err(FixError::InvalidField(
            "quantity and price_micros must be > 0".into(),
        ));
    }
    validate_synthetic_ticker(symbol)?;

    let seq_str = account_seq_id.to_string();
    let qty_str = quantity.to_string();
    let px_str = price_micros.to_string();
    let fields = [
        (35, "D"),
        (49, "ONPREM-RISK"),
        (56, "GCP-GW"),
        (34, seq_str.as_str()),
        (11, cl_ord_id),
        (1, account_id),
        (55, symbol),
        (54, side.as_fix_tag()),
        (38, qty_str.as_str()),
        (44, px_str.as_str()),
        (5001, seq_str.as_str()),
        (5002, SCHEMA_VERSION),
    ];
    Ok(frame_fix44_body(&fields))
}

#[allow(clippy::too_many_arguments)]
pub fn encode_execution_report(
    order_id: &str,
    exec_id: &str,
    account_id: &str,
    symbol: &str,
    side: FixSide,
    filled_qty: u64,
    fill_price_micros: u64,
    account_seq_id: u64,
) -> Result<Vec<u8>, FixError> {
    if order_id.is_empty() || exec_id.is_empty() || account_id.is_empty() {
        return Err(FixError::InvalidField(
            "order_id, exec_id, and account_id must be non-empty".into(),
        ));
    }
    if filled_qty == 0 || fill_price_micros == 0 {
        return Err(FixError::InvalidField(
            "filled_qty and fill_price_micros must be > 0".into(),
        ));
    }
    validate_synthetic_ticker(symbol)?;

    let seq_str = account_seq_id.to_string();
    let qty_str = filled_qty.to_string();
    let px_str = fill_price_micros.to_string();
    let fields = [
        (35, "8"),
        (49, "ONPREM-RISK"),
        (56, "DROP-COPY"),
        (34, seq_str.as_str()),
        (37, order_id),
        (17, exec_id),
        (1, account_id),
        (55, symbol),
        (54, side.as_fix_tag()),
        (32, qty_str.as_str()),
        (31, px_str.as_str()),
        (5001, seq_str.as_str()),
        (5002, SCHEMA_VERSION),
    ];
    Ok(frame_fix44_body(&fields))
}

pub fn decode_fix44(raw: &[u8]) -> Result<BTreeMap<u32, String>, FixError> {
    let prefix = b"8=FIX.4.4\x019=";
    if !raw.starts_with(prefix) {
        return Err(FixError::MalformedMessage(
            "Missing 8=FIX.4.4\\x019= header".into(),
        ));
    }
    let after_nine = &raw[prefix.len()..];
    let len_end_rel = after_nine
        .iter()
        .position(|&b| b == SOH)
        .ok_or_else(|| FixError::MalformedMessage("Missing SOH after tag 9".into()))?;
    let declared_len_str = std::str::from_utf8(&after_nine[..len_end_rel])
        .map_err(|_| FixError::MalformedMessage("Non-UTF8 BodyLength".into()))?;
    let declared_len = declared_len_str
        .parse::<usize>()
        .map_err(|_| FixError::MalformedMessage("Invalid integer BodyLength".into()))?;

    let body_start = prefix.len() + len_end_rel + 1;
    let trailer_marker = b"\x0110=";
    let trailer_rel = raw[body_start..]
        .windows(trailer_marker.len())
        .rposition(|w| w == trailer_marker)
        .ok_or_else(|| FixError::MalformedMessage("Missing 10= checksum trailer".into()))?;
    let body_end = body_start + trailer_rel + 1;
    let actual_len = body_end - body_start;
    if actual_len != declared_len {
        return Err(FixError::BodyLengthMismatch {
            expected: declared_len,
            actual: actual_len,
        });
    }

    let expected_checksum = compute_fix_checksum(&raw[..body_end]);
    let trailer_slice = &raw[body_end..];
    if !trailer_slice.starts_with(b"10=") || !trailer_slice.ends_with(&[SOH]) {
        return Err(FixError::MalformedMessage("Malformed checksum trailer".into()));
    }
    let actual_checksum = std::str::from_utf8(&trailer_slice[3..trailer_slice.len() - 1])
        .map_err(|_| FixError::MalformedMessage("Non-UTF8 checksum".into()))?;
    if actual_checksum != expected_checksum {
        return Err(FixError::ChecksumMismatch {
            expected: expected_checksum,
            actual: actual_checksum.to_string(),
        });
    }

    let mut map = BTreeMap::new();
    let full_str = std::str::from_utf8(raw)
        .map_err(|_| FixError::MalformedMessage("Non-UTF8 FIX message".into()))?;
    for token in full_str.split('\x01').filter(|s| !s.is_empty()) {
        let (k, v) = token
            .split_once('=')
            .ok_or_else(|| FixError::MalformedMessage(format!("Bad field '{token}'")))?;
        let tag = k
            .parse::<u32>()
            .map_err(|_| FixError::MalformedMessage(format!("Non-numeric tag '{k}'")))?;
        map.insert(tag, v.to_string());
    }

    if let Some(sym) = map.get(&55) {
        validate_synthetic_ticker(sym)?;
    }
    if let Some(ver) = map.get(&5002) {
        validate_schema_version(ver)?;
    }

    Ok(map)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_fix44_new_order_and_drop_copy_roundtrip() {
        let mut seq = AccountSequencer::new();
        let s1 = seq.next_seq("acct-001").unwrap();
        let s2 = seq.next_seq("acct-001").unwrap();
        assert_eq!((s1, s2), (1, 2));

        let order_bytes = encode_new_order_single(
            "cl-1",
            "acct-001",
            "ACME",
            FixSide::Buy,
            100,
            142_500_000,
            s1,
        )
        .unwrap();
        let decoded = decode_fix44(&order_bytes).unwrap();
        assert_eq!(decoded.get(&8).unwrap(), "FIX.4.4");
        assert_eq!(decoded.get(&35).unwrap(), "D");
        assert_eq!(decoded.get(&55).unwrap(), "ACME");
        assert_eq!(decoded.get(&5001).unwrap(), "1");
        assert_eq!(decoded.get(&5002).unwrap(), "1.0.0");

        let exec_bytes = encode_execution_report(
            "ord-1",
            "exec-1",
            "acct-001",
            "VRTX-SIM",
            FixSide::Sell,
            50,
            99_000_000,
            s2,
        )
        .unwrap();
        let decoded_exec = decode_fix44(&exec_bytes).unwrap();
        assert_eq!(decoded_exec.get(&35).unwrap(), "8");
        assert_eq!(decoded_exec.get(&55).unwrap(), "VRTX-SIM");
        assert_eq!(decoded_exec.get(&5001).unwrap(), "2");
    }

    #[test]
    fn test_reject_non_synthetic_ticker_and_tampered_checksum() {
        let err = encode_new_order_single(
            "cl-bad",
            "acct-001",
            "FAKE-REAL",
            FixSide::Buy,
            10,
            1_000_000,
            1,
        )
        .unwrap_err();
        assert!(matches!(err, FixError::InvalidTicker(_)));

        let mut bytes = encode_new_order_single(
            "cl-2",
            "acct-001",
            "NOVA",
            FixSide::Buy,
            10,
            1_000_000,
            1,
        )
        .unwrap();
        let idx = bytes.windows(4).position(|w| w == b"NOVA").unwrap();
        bytes[idx..idx + 4].copy_from_slice(b"GLOB");
        let chk_err = decode_fix44(&bytes).unwrap_err();
        assert!(matches!(chk_err, FixError::ChecksumMismatch { .. }));
    }

    #[test]
    fn test_monotonic_sequence_rejects_regression() {
        let mut seq = AccountSequencer::new();
        assert_eq!(seq.record_monotonic_seq("acct-x", 5).unwrap(), 5);
        assert_eq!(seq.next_seq("acct-x").unwrap(), 6);
        let err = seq.record_monotonic_seq("acct-x", 6).unwrap_err();
        assert!(matches!(err, FixError::NonMonotonicSeq { .. }));
    }
}
