-- Cloud Spanner GoogleSQL DDL: Order & Margin Ledger (COMP-002)
-- Enforces RPO = 0, OCC row_version, monotonic account_seq_id, and INV-07 (0 bytes UI data).

CREATE TABLE orders (
  account_id STRING(64) NOT NULL,
  order_id STRING(64) NOT NULL,
  idempotency_key STRING(128) NOT NULL,
  symbol STRING(16) NOT NULL,
  side STRING(8) NOT NULL,
  quantity INT64 NOT NULL,
  limit_price_micros INT64 NOT NULL,
  status STRING(32) NOT NULL,
  channel STRING(16) NOT NULL,
  schema_version STRING(16) NOT NULL,
  row_version INT64 NOT NULL,
  created_at TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp = true),
  updated_at TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp = true),
  CONSTRAINT chk_orders_symbol CHECK (symbol IN ('ACME', 'NOVA', 'GLOB', 'VRTX-SIM')),
  CONSTRAINT chk_orders_positive CHECK (quantity > 0 AND limit_price_micros > 0),
  CONSTRAINT chk_orders_side CHECK (side IN ('BUY', 'SELL')),
  CONSTRAINT chk_orders_channel CHECK (channel IN ('WEB', 'DESKTOP', 'MOBILE'))
) PRIMARY KEY (account_id, order_id);

CREATE TABLE execution_fills (
  account_id STRING(64) NOT NULL,
  account_seq_id INT64 NOT NULL,
  fill_id STRING(64) NOT NULL,
  order_id STRING(64) NOT NULL,
  symbol STRING(16) NOT NULL,
  filled_qty INT64 NOT NULL,
  fill_price_micros INT64 NOT NULL,
  hsm_signature STRING(256) NOT NULL,
  schema_version STRING(16) NOT NULL,
  executed_at TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp = true),
  CONSTRAINT chk_fills_symbol CHECK (symbol IN ('ACME', 'NOVA', 'GLOB', 'VRTX-SIM')),
  CONSTRAINT chk_fills_positive CHECK (filled_qty > 0 AND fill_price_micros > 0),
  CONSTRAINT fk_execution_fills_order FOREIGN KEY (account_id, order_id) REFERENCES orders (account_id, order_id)
) PRIMARY KEY (account_id, account_seq_id);

CREATE INDEX idx_execution_fills_order ON execution_fills (account_id, order_id);

CREATE TABLE idempotency_keys (
  idempotency_key STRING(128) NOT NULL,
  account_id STRING(64) NOT NULL,
  payload_sha256 STRING(64) NOT NULL,
  response_code INT64 NOT NULL,
  response_order_id STRING(64),
  expires_at TIMESTAMP NOT NULL
) PRIMARY KEY (account_id, idempotency_key),
  ROW DELETION POLICY (OLDER_THAN(expires_at, INTERVAL 0 DAY));

CREATE TABLE risk_breaker_events (
  event_id STRING(64) NOT NULL,
  breaker_state STRING(32) NOT NULL,
  reason_code STRING(64) NOT NULL,
  operator_mfa_actor_id STRING(128),
  hsm_signature STRING(256) NOT NULL,
  schema_version STRING(16) NOT NULL,
  recorded_at TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp = true)
) PRIMARY KEY (event_id);
