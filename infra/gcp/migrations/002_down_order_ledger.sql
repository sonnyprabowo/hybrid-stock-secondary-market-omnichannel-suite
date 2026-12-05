-- Cloud Spanner GoogleSQL Down-Migration (EXT-09 Expand-and-Contract Rollback)
-- Drops child indexes and tables idempotently in reverse dependency order.

DROP INDEX IF EXISTS idx_execution_fills_order;
DROP TABLE IF EXISTS execution_fills;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS idempotency_keys;
DROP TABLE IF EXISTS risk_breaker_events;
