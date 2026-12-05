package gateway

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"sync"
	"time"
)

const (
	// IdempotencyTTL is the 24-hour retention window for Idempotency-Key records.
	IdempotencyTTL = 24 * time.Hour

	// ErrIdempotencyConflict is returned when an Idempotency-Key is reused with a different payload.
	ErrIdempotencyConflict = "ERR_IDEMPOTENCY_CONFLICT"
)

type idempotencyEntry struct {
	PayloadHash string
	Response    OrderResponse
	CreatedAt   time.Time
}

// IdempotencyStore provides thread-safe 24-hour TTL idempotency tracking.
type IdempotencyStore struct {
	mu      sync.Mutex
	entries map[string]idempotencyEntry
	now     func() time.Time
}

// NewIdempotencyStore constructs an IdempotencyStore using the supplied clock (defaults to time.Now).
func NewIdempotencyStore(now func() time.Time) *IdempotencyStore {
	if now == nil {
		now = time.Now
	}
	return &IdempotencyStore{
		entries: make(map[string]idempotencyEntry),
		now:     now,
	}
}

// CanonicalPayloadHash computes a deterministic SHA-256 digest of the canonical order fields.
func CanonicalPayloadHash(symbol, side string, quantity, limitPriceMicros int64, accountID string) string {
	canonical := fmt.Sprintf("%s|%s|%d|%d|%s", symbol, side, quantity, limitPriceMicros, accountID)
	sum := sha256.Sum256([]byte(canonical))
	return hex.EncodeToString(sum[:])
}

// Check looks up key within the 24h TTL window.
// Returns (cachedResp, true, false) on exact match, (zero, false, true) on payload conflict,
// or (zero, false, false) when absent or expired.
func (s *IdempotencyStore) Check(key, payloadHash string) (OrderResponse, bool, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()

	entry, ok := s.entries[key]
	if !ok {
		return OrderResponse{}, false, false
	}
	if s.now().Sub(entry.CreatedAt) >= IdempotencyTTL {
		delete(s.entries, key)
		return OrderResponse{}, false, false
	}
	if entry.PayloadHash != payloadHash {
		return OrderResponse{}, false, true
	}
	return entry.Response, true, false
}

// Store records a committed OrderResponse under key for 24 hours.
func (s *IdempotencyStore) Store(key, payloadHash string, resp OrderResponse) {
	s.mu.Lock()
	defer s.mu.Unlock()

	s.entries[key] = idempotencyEntry{
		PayloadHash: payloadHash,
		Response:    resp,
		CreatedAt:   s.now(),
	}
}
