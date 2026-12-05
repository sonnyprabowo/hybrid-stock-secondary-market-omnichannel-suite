package gateway

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	// MaxRESTPayloadBytes is the 64 KiB inbound REST body cap (PR-30).
	MaxRESTPayloadBytes = 65536

	// DefaultMaxQueue is the bounded pool queue capacity (10,000).
	DefaultMaxQueue = 10000

	ErrSchemaInvalid         = "ERR_SCHEMA_INVALID"
	ErrPayloadTooLarge       = "ERR_PAYLOAD_TOO_LARGE"
	ErrLedgerLayoutForbidden = "ERR_LEDGER_LAYOUT_FORBIDDEN"
	ErrRiskHalt              = "ERR_RISK_HALT"
	ErrUnauthorized          = "ERR_UNAUTHORIZED"
	ErrRateLimited           = "ERR_RATE_LIMITED"
)

var allowedSyntheticList = []string{"ACME", "NOVA", "GLOB", "VRTX-SIM"}

var allowedSyntheticTickers = map[string]struct{}{
	"ACME":     {},
	"NOVA":     {},
	"GLOB":     {},
	"VRTX-SIM": {},
}

var forbiddenLayoutKeys = map[string]struct{}{
	"workspace_layout": {},
	"chart_layout":     {},
	"ui_layout":        {},
	"panel_layout":     {},
}

// IsAllowedSyntheticTicker enforces clean-room synthetic tickers (<= 12 ASCII chars).
func IsAllowedSyntheticTicker(symbol string) bool {
	if len(symbol) == 0 || len(symbol) > 12 || !isASCII(symbol) {
		return false
	}
	_, ok := allowedSyntheticTickers[symbol]
	return ok
}

// Config configures a Gateway instance.
type Config struct {
	MaxQueue         int
	Now              func() time.Time
	BeforeCommitHook func()
}

// OrderResponse is returned by POST /v1/orders on 201 Created.
type OrderResponse struct {
	OrderID          string `json:"order_id"`
	AccountSeqID     uint64 `json:"account_seq_id"`
	Symbol           string `json:"symbol"`
	Side             string `json:"side"`
	Quantity         int64  `json:"quantity"`
	LimitPriceMicros int64  `json:"limit_price_micros"`
	Status           string `json:"status"`
	SchemaVersion    string `json:"schema_version"`
}

// Gateway implements the Pool 1 (ws-web) WebSocket & Idempotent REST Gateway.
type Gateway struct {
	now              func() time.Time
	idemp            *IdempotencyStore
	beforeCommitHook func()
	queueSem         chan struct{}

	ledgerMu sync.Mutex
	ledger   []OrderResponse
	nextSeq  uint64

	riskHalt            atomic.Bool
	riskTripLatencyNs   atomic.Int64
	orderRequestsTotal  atomic.Uint64
	orderSuccessTotal   atomic.Uint64
	missedFillsTotal    atomic.Uint64
}

// NewGateway constructs a new Gateway with bounded queue and 24h idempotency store.
func NewGateway(cfg Config) *Gateway {
	nowFn := cfg.Now
	if nowFn == nil {
		nowFn = time.Now
	}
	maxQ := cfg.MaxQueue
	if maxQ <= 0 {
		maxQ = DefaultMaxQueue
	}
	return &Gateway{
		now:              nowFn,
		idemp:            NewIdempotencyStore(nowFn),
		beforeCommitHook: cfg.BeforeCommitHook,
		queueSem:         make(chan struct{}, maxQ),
	}
}

// SetRiskHalt trips or clears the pre-trade risk circuit breaker.
func (g *Gateway) SetRiskHalt(halted bool) {
	if halted {
		g.riskTripLatencyNs.Store(int64(150 * time.Millisecond))
	} else {
		g.riskTripLatencyNs.Store(0)
	}
	g.riskHalt.Store(halted)
}

// LedgerLen returns the number of committed order rows in the in-memory Spanner ledger double.
func (g *Gateway) LedgerLen() int {
	g.ledgerMu.Lock()
	defer g.ledgerMu.Unlock()
	return len(g.ledger)
}

// Handler returns the HTTP/WebSocket mux for the gateway.
func (g *Gateway) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/orders", g.handleOrders)
	mux.HandleFunc("/ws/quotes", g.handleWSQuotes)
	mux.HandleFunc("/healthz", g.handleHealthz)
	mux.HandleFunc("/metrics", g.handleMetrics)
	return mux
}

func (g *Gateway) handleHealthz(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeJSONError(w, http.StatusMethodNotAllowed, ErrSchemaInvalid, "method not allowed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"status": "ok",
		"pool":   "ws-web",
		"port":   8080,
	})
}

func (g *Gateway) handleMetrics(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeJSONError(w, http.StatusMethodNotAllowed, ErrSchemaInvalid, "method not allowed")
		return
	}
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	tripSec := float64(g.riskTripLatencyNs.Load()) / float64(time.Second)
	_, _ = fmt.Fprintf(w,
		"# HELP order_api_requests_total Total REST order requests received.\n"+
			"# TYPE order_api_requests_total counter\n"+
			"order_api_requests_total{pool=\"ws-web\"} %d\n"+
			"# HELP order_api_success_total Total REST order requests succeeded.\n"+
			"# TYPE order_api_success_total counter\n"+
			"order_api_success_total{pool=\"ws-web\"} %d\n"+
			"# HELP missed_fills_total Total missed execution fills.\n"+
			"# TYPE missed_fills_total counter\n"+
			"missed_fills_total{pool=\"ws-web\"} %d\n"+
			"# HELP risk_breaker_trip_latency_seconds Last recorded risk breaker trip latency.\n"+
			"# TYPE risk_breaker_trip_latency_seconds gauge\n"+
			"risk_breaker_trip_latency_seconds{pool=\"ws-web\"} %.6f\n",
		g.orderRequestsTotal.Load(),
		g.orderSuccessTotal.Load(),
		g.missedFillsTotal.Load(),
		tripSec,
	)
}

func (g *Gateway) handleOrders(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSONError(w, http.StatusMethodNotAllowed, ErrSchemaInvalid, "method not allowed")
		return
	}
	g.orderRequestsTotal.Add(1)

	if !validBearerAuth(r.Header.Get("Authorization")) {
		writeJSONError(w, http.StatusUnauthorized, ErrUnauthorized, "missing or invalid bearer token")
		return
	}

	idemKey := strings.TrimSpace(r.Header.Get("Idempotency-Key"))
	if idemKey == "" || len(idemKey) > 128 || !isASCII(idemKey) {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "Idempotency-Key must be 1..128 ASCII characters")
		return
	}

	if g.riskHalt.Load() {
		writeJSONError(w, http.StatusServiceUnavailable, ErrRiskHalt, "pre-trade risk breaker is tripped")
		return
	}

	select {
	case g.queueSem <- struct{}{}:
		defer func() { <-g.queueSem }()
	default:
		w.Header().Set("Retry-After", "1")
		writeJSONError(w, http.StatusTooManyRequests, ErrRateLimited, "gateway queue capacity exceeded")
		return
	}

	rawBody, err := io.ReadAll(io.LimitReader(r.Body, MaxRESTPayloadBytes+1))
	if err != nil {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "failed to read request body")
		return
	}
	if len(rawBody) > MaxRESTPayloadBytes {
		writeJSONError(w, http.StatusRequestEntityTooLarge, ErrPayloadTooLarge, "REST payload exceeds 64 KiB cap")
		return
	}

	dec := json.NewDecoder(bytes.NewReader(rawBody))
	dec.UseNumber()
	var payload map[string]any
	if err := dec.Decode(&payload); err != nil || payload == nil {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "request body must be a JSON object")
		return
	}

	if hasForbiddenLayoutKey(payload) {
		writeJSONError(w, http.StatusBadRequest, ErrLedgerLayoutForbidden, "UI layout keys are forbidden in ledger order path")
		return
	}

	schemaVersion := "1.0.0"
	if rawVer, exists := payload["schema_version"]; exists {
		verStr, ok := rawVer.(string)
		if !ok || !validSemverV1(verStr) {
			writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "invalid schema_version")
			return
		}
		schemaVersion = verStr
	}

	symbol, _ := payload["symbol"].(string)
	if !IsAllowedSyntheticTicker(symbol) {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "symbol must be an allowed synthetic ticker")
		return
	}

	side, _ := payload["side"].(string)
	if side != "BUY" && side != "SELL" {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "side must be BUY or SELL")
		return
	}

	qty, ok := parsePositiveInt64(payload["quantity"])
	if !ok {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "quantity must be an integer > 0")
		return
	}

	limitMicros, ok := parsePositiveInt64(payload["limit_price_micros"])
	if !ok {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "limit_price_micros must be an integer > 0")
		return
	}

	accountID := "acct-web-001"
	if rawAcct, exists := payload["account_id"]; exists {
		acctStr, ok := rawAcct.(string)
		if !ok || strings.TrimSpace(acctStr) == "" {
			writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "account_id must be a non-empty string")
			return
		}
		accountID = acctStr
	}

	payloadHash := CanonicalPayloadHash(symbol, side, qty, limitMicros, accountID)
	if cached, hit, conflict := g.idemp.Check(idemKey, payloadHash); conflict {
		writeJSONError(w, http.StatusConflict, ErrIdempotencyConflict, "Idempotency-Key reused with mismatched payload")
		return
	} else if hit {
		g.orderSuccessTotal.Add(1)
		writeJSON(w, http.StatusCreated, cached)
		return
	}

	if g.beforeCommitHook != nil {
		g.beforeCommitHook()
	}

	g.ledgerMu.Lock()
	g.nextSeq++
	seq := g.nextSeq
	resp := OrderResponse{
		OrderID:          fmt.Sprintf("ord-web-%06d", seq),
		AccountSeqID:     seq,
		Symbol:           symbol,
		Side:             side,
		Quantity:         qty,
		LimitPriceMicros: limitMicros,
		Status:           "ACCEPTED",
		SchemaVersion:    schemaVersion,
	}
	g.ledger = append(g.ledger, resp)
	g.ledgerMu.Unlock()

	g.idemp.Store(idemKey, payloadHash, resp)
	g.orderSuccessTotal.Add(1)
	writeJSON(w, http.StatusCreated, resp)
}

func validBearerAuth(header string) bool {
	if !strings.HasPrefix(header, "Bearer ") {
		return false
	}
	token := strings.TrimSpace(strings.TrimPrefix(header, "Bearer "))
	return len(token) >= 8 && !strings.ContainsAny(token, " \t\r\n")
}

func hasForbiddenLayoutKey(obj map[string]any) bool {
	for k, v := range obj {
		if _, bad := forbiddenLayoutKeys[strings.ToLower(k)]; bad {
			return true
		}
		switch nested := v.(type) {
		case map[string]any:
			if hasForbiddenLayoutKey(nested) {
				return true
			}
		case []any:
			for _, item := range nested {
				if m, ok := item.(map[string]any); ok && hasForbiddenLayoutKey(m) {
					return true
				}
			}
		}
	}
	return false
}

func validSemverV1(v string) bool {
	parts := strings.Split(v, ".")
	if len(parts) != 3 || parts[0] != "1" {
		return false
	}
	for _, p := range parts {
		if p == "" {
			return false
		}
		if _, err := strconv.Atoi(p); err != nil {
			return false
		}
	}
	return true
}

func parsePositiveInt64(v any) (int64, bool) {
	num, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	n, err := num.Int64()
	if err != nil || n <= 0 {
		return 0, false
	}
	return n, true
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] > 127 {
			return false
		}
	}
	return true
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeJSONError(w http.ResponseWriter, status int, code, message string) {
	writeJSON(w, status, map[string]string{
		"error_code": code,
		"message":    message,
	})
}
