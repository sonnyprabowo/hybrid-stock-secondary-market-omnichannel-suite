package mobile_delta_gw

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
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
	DefaultMaxQueue        = 10000
	DefaultMaxPayloadBytes = 64 * 1024
	DefaultDisconnectGap   = 12 * time.Second
)

// FillEvent represents a fill or execution delta stored in the per-account sequence log.
type FillEvent struct {
	SchemaVersion string `json:"schema_version"`
	FrameType     string `json:"frame_type"`
	AccountID     string `json:"account_id"`
	AccountSeqID  int64  `json:"account_seq_id"`
	Symbol        string `json:"symbol"`
	Side          string `json:"side"`
	Quantity      int64  `json:"quantity"`
	PriceMicros   int64  `json:"price_micros"`
	TimestampUTC  string `json:"timestamp_utc"`
}

// ResumeResponse is returned by GET /v1/fills/resume.
type ResumeResponse struct {
	SchemaVersion       string      `json:"schema_version"`
	AccountID           string      `json:"account_id"`
	FromSeq             int64       `json:"from_seq"`
	HeadSeq             int64       `json:"head_seq"`
	ReconnectGapSeconds float64     `json:"reconnect_gap_seconds"`
	Events              []FillEvent `json:"events"`
}

// HealthResponse is returned by GET /healthz.
type HealthResponse struct {
	Status               string   `json:"status"`
	Pool                 string   `json:"pool"`
	Port                 int      `json:"port"`
	DegradedDependencies []string `json:"degraded_dependencies"`
}

// FCMHTTPError represents an upstream FCM HTTP failure (e.g., 503).
type FCMHTTPError struct {
	StatusCode int
	Message    string
}

func (e *FCMHTTPError) Error() string {
	return fmt.Sprintf("fcm http %d: %s", e.StatusCode, e.Message)
}

// FCMPusher delivers background push notifications for mobile fills.
type FCMPusher interface {
	PushFill(ctx context.Context, accountID string, fill FillEvent) error
}

// HTTPFCMPusher is a pure-stdlib FCM HTTP adapter with optional 503 fault injection.
type HTTPFCMPusher struct {
	Endpoint string
	Fault503 bool
	Client   *http.Client
}

// PushFill sends a fill notification to FCM or returns 503 when fault-injected.
func (p *HTTPFCMPusher) PushFill(ctx context.Context, accountID string, fill FillEvent) error {
	if p.Fault503 {
		return &FCMHTTPError{StatusCode: http.StatusServiceUnavailable, Message: "injected fcm 503"}
	}
	if p.Endpoint == "" {
		return nil
	}
	body, err := json.Marshal(fill)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.Endpoint, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	client := p.Client
	if client == nil {
		client = &http.Client{Timeout: 2 * time.Second}
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 500 {
		return &FCMHTTPError{StatusCode: resp.StatusCode, Message: "fcm upstream unavailable"}
	}
	return nil
}

// Config configures the Mobile Delta-WS and ResumeFromSeq gateway.
type Config struct {
	Port                   int
	MaxQueue               int
	MaxPayloadBytes        int
	DisconnectGapThreshold time.Duration
	Clock                  func() time.Time
	FCMPusher              FCMPusher
}

// Gateway implements Pool 3 (mobile-delta) on port 8081.
type Gateway struct {
	cfg       Config
	queueSem  chan struct{}
	riskHalt  atomic.Bool
	fcmDegrad atomic.Bool

	mu           sync.RWMutex
	accountSeq   map[string]int64
	accountLogs  map[string][]FillEvent
	disconnectAt map[string]time.Time
	subscribers  map[string]map[*WSConn]struct{}

	activeConns   atomic.Int64
	queueShedTot  atomic.Int64
	fcmDegradTot  atomic.Int64
	attestFailTot atomic.Int64
	replayTot     atomic.Int64
	framesSentTot atomic.Int64
}

// NewGateway creates a new Gateway with safe defaults.
func NewGateway(cfg Config) *Gateway {
	if cfg.Port <= 0 {
		cfg.Port = 8081
	}
	if cfg.MaxQueue <= 0 {
		cfg.MaxQueue = DefaultMaxQueue
	}
	if cfg.MaxPayloadBytes <= 0 {
		cfg.MaxPayloadBytes = DefaultMaxPayloadBytes
	}
	if cfg.DisconnectGapThreshold <= 0 {
		cfg.DisconnectGapThreshold = DefaultDisconnectGap
	}
	if cfg.Clock == nil {
		cfg.Clock = time.Now
	}
	return &Gateway{
		cfg:          cfg,
		queueSem:     make(chan struct{}, cfg.MaxQueue),
		accountSeq:   make(map[string]int64),
		accountLogs:  make(map[string][]FillEvent),
		disconnectAt: make(map[string]time.Time),
		subscribers:  make(map[string]map[*WSConn]struct{}),
	}
}

// MaxQueue returns the configured bounded queue capacity.
func (g *Gateway) MaxQueue() int {
	return g.cfg.MaxQueue
}

// TryAcquireQueueSlot attempts a non-blocking queue slot acquisition.
func (g *Gateway) TryAcquireQueueSlot() bool {
	select {
	case g.queueSem <- struct{}{}:
		return true
	default:
		return false
	}
}

// ReleaseQueueSlot releases a previously acquired queue slot.
func (g *Gateway) ReleaseQueueSlot() {
	select {
	case <-g.queueSem:
	default:
	}
}

// SetRiskHalt trips or clears the risk core halt circuit breaker.
func (g *Gateway) SetRiskHalt(halted bool) {
	g.riskHalt.Store(halted)
}

// MarkDisconnected records the disconnect timestamp for an account.
func (g *Gateway) MarkDisconnected(accountID string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	g.disconnectAt[accountID] = g.cfg.Clock()
}

// PublishFill appends a fill event with monotonic account_seq_id, invokes FCM
// (degrading gracefully on 503), and fans out to live WebSocket subscribers.
func (g *Gateway) PublishFill(ctx context.Context, accountID string, ev FillEvent) (FillEvent, error) {
	if accountID == "" {
		return FillEvent{}, errors.New("account_id is required")
	}

	g.mu.Lock()
	seq := g.accountSeq[accountID] + 1
	g.accountSeq[accountID] = seq
	if ev.SchemaVersion == "" {
		ev.SchemaVersion = "1.0.0"
	}
	if ev.FrameType == "" {
		ev.FrameType = "FILL_EVENT"
	}
	ev.AccountID = accountID
	ev.AccountSeqID = seq
	ev.TimestampUTC = g.cfg.Clock().UTC().Format(time.RFC3339Nano)
	g.accountLogs[accountID] = append(g.accountLogs[accountID], ev)

	subs := make([]*WSConn, 0, len(g.subscribers[accountID]))
	for ws := range g.subscribers[accountID] {
		subs = append(subs, ws)
	}
	g.mu.Unlock()

	if g.cfg.FCMPusher != nil {
		if err := g.cfg.FCMPusher.PushFill(ctx, accountID, ev); err != nil {
			// Per PR-32 / DEC-S2-02: FCM 503 degrades gracefully to in-band delta-WS replay.
			g.fcmDegrad.Store(true)
			g.fcmDegradTot.Add(1)
		}
	}

	if len(subs) > 0 {
		raw, _ := json.Marshal(ev)
		for _, ws := range subs {
			if err := ws.WriteText(raw); err == nil {
				g.framesSentTot.Add(1)
			}
		}
	}

	return ev, nil
}

// ResumeFromSeq returns all events in (lastSeenSeq, head] with 0 missed fills.
func (g *Gateway) ResumeFromSeq(accountID string, lastSeenSeq int64) ([]FillEvent, int64, error) {
	if accountID == "" {
		return nil, 0, errors.New("account_id is required")
	}
	g.mu.RLock()
	defer g.mu.RUnlock()

	head := g.accountSeq[accountID]
	log := g.accountLogs[accountID]
	var out []FillEvent
	for _, ev := range log {
		if ev.AccountSeqID > lastSeenSeq && ev.AccountSeqID <= head {
			out = append(out, ev)
		}
	}
	return out, head, nil
}

func (g *Gateway) disconnectGapSeconds(accountID string) float64 {
	g.mu.RLock()
	t, ok := g.disconnectAt[accountID]
	g.mu.RUnlock()
	if !ok {
		return 0
	}
	d := g.cfg.Clock().Sub(t)
	if d < 0 {
		return 0
	}
	return d.Seconds()
}

// Handler returns the HTTP multiplexer for the gateway.
func (g *Gateway) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", g.handleHealthz)
	mux.HandleFunc("/metrics", g.handleMetrics)
	mux.HandleFunc("/ws/delta", g.handleWSDelta)
	mux.HandleFunc("/v1/fills/resume", g.handleResume)
	mux.HandleFunc("/v1/events/publish", g.handlePublish)
	mux.HandleFunc("/v1/book/delta", g.handleBookDelta)
	return mux
}

func (g *Gateway) verifyAppCheck(w http.ResponseWriter, r *http.Request) bool {
	digest := strings.TrimSpace(r.Header.Get("X-Firebase-AppCheck-Digest"))
	provider := strings.TrimSpace(r.Header.Get("X-Firebase-AppCheck-Provider"))
	validFlag := strings.TrimSpace(r.Header.Get("X-Firebase-AppCheck-Valid"))

	if digest == "" || (provider != "play_integrity" && provider != "app_attest") || validFlag == "false" {
		g.attestFailTot.Add(1)
		writeJSONError(w, http.StatusUnauthorized, "ERR_ATTEST_FAIL", "Missing or invalid Firebase App Check attestation")
		return false
	}
	return true
}

func (g *Gateway) checkRiskHalt(w http.ResponseWriter) bool {
	if g.riskHalt.Load() {
		writeJSONError(w, http.StatusServiceUnavailable, "ERR_RISK_HALT", "Risk core circuit breaker tripped")
		return false
	}
	return true
}

func (g *Gateway) handleHealthz(w http.ResponseWriter, _ *http.Request) {
	deps := []string{}
	if g.fcmDegrad.Load() {
		deps = append(deps, "fcm")
	}
	writeJSON(w, http.StatusOK, HealthResponse{
		Status:               "ok",
		Pool:                 "mobile-delta",
		Port:                 g.cfg.Port,
		DegradedDependencies: deps,
	})
}

func (g *Gateway) handleMetrics(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	w.WriteHeader(http.StatusOK)
	fmt.Fprintf(w, "# TYPE mobile_delta_active_connections gauge\nmobile_delta_active_connections %d\n", g.activeConns.Load())
	fmt.Fprintf(w, "# TYPE mobile_delta_queue_depth gauge\nmobile_delta_queue_depth %d\n", len(g.queueSem))
	fmt.Fprintf(w, "# TYPE mobile_delta_queue_shed_total counter\nmobile_delta_queue_shed_total %d\n", g.queueShedTot.Load())
	fmt.Fprintf(w, "# TYPE mobile_delta_fcm_degraded_total counter\nmobile_delta_fcm_degraded_total %d\n", g.fcmDegradTot.Load())
	fmt.Fprintf(w, "# TYPE mobile_delta_attest_fail_total counter\nmobile_delta_attest_fail_total %d\n", g.attestFailTot.Load())
	fmt.Fprintf(w, "# TYPE mobile_delta_replay_events_total counter\nmobile_delta_replay_events_total %d\n", g.replayTot.Load())
	fmt.Fprintf(w, "# TYPE mobile_delta_frames_sent_total counter\nmobile_delta_frames_sent_total %d\n", g.framesSentTot.Load())
}

func (g *Gateway) handleWSDelta(w http.ResponseWriter, r *http.Request) {
	if !g.verifyAppCheck(w, r) {
		return
	}
	if !g.checkRiskHalt(w) {
		return
	}
	if !g.TryAcquireQueueSlot() {
		g.queueShedTot.Add(1)
		w.Header().Set("Retry-After", "1")
		writeJSONError(w, http.StatusTooManyRequests, "ERR_QUEUE_OVERFLOW", "mobile-delta pool queue saturated")
		return
	}
	defer g.ReleaseQueueSlot()

	accountID := r.URL.Query().Get("account_id")
	if accountID == "" {
		accountID = "default-account"
	}
	lastSeenSeq, _ := strconv.ParseInt(r.URL.Query().Get("last_seen_seq"), 10, 64)

	ws, err := UpgradeWebSocket(w, r)
	if err != nil {
		return
	}
	g.activeConns.Add(1)
	defer func() {
		g.mu.Lock()
		if g.subscribers[accountID] != nil {
			delete(g.subscribers[accountID], ws)
		}
		g.mu.Unlock()
		g.activeConns.Add(-1)
		ws.Close()
	}()

	g.mu.Lock()
	if g.subscribers[accountID] == nil {
		g.subscribers[accountID] = make(map[*WSConn]struct{})
	}
	g.subscribers[accountID][ws] = struct{}{}
	g.mu.Unlock()

	events, _, err := g.ResumeFromSeq(accountID, lastSeenSeq)
	if err == nil {
		for _, ev := range events {
			raw, _ := json.Marshal(ev)
			if err := ws.WriteText(raw); err != nil {
				return
			}
			g.replayTot.Add(1)
			g.framesSentTot.Add(1)
		}
	}

	for {
		if _, _, err := ws.ReadFrame(); err != nil {
			return
		}
	}
}

func (g *Gateway) handleResume(w http.ResponseWriter, r *http.Request) {
	if !g.verifyAppCheck(w, r) {
		return
	}
	if !g.checkRiskHalt(w) {
		return
	}
	accountID := r.URL.Query().Get("account_id")
	lastSeenSeq, _ := strconv.ParseInt(r.URL.Query().Get("last_seen_seq"), 10, 64)
	events, head, err := g.ResumeFromSeq(accountID, lastSeenSeq)
	if err != nil {
		writeJSONError(w, http.StatusBadRequest, "ERR_BAD_REQUEST", err.Error())
		return
	}
	if events == nil {
		events = []FillEvent{}
	}
	g.replayTot.Add(int64(len(events)))
	writeJSON(w, http.StatusOK, ResumeResponse{
		SchemaVersion:       "1.0.0",
		AccountID:           accountID,
		FromSeq:             lastSeenSeq,
		HeadSeq:             head,
		ReconnectGapSeconds: g.disconnectGapSeconds(accountID),
		Events:              events,
	})
}

func (g *Gateway) handlePublish(w http.ResponseWriter, r *http.Request) {
	if !g.verifyAppCheck(w, r) {
		return
	}
	if !g.checkRiskHalt(w) {
		return
	}
	if !g.TryAcquireQueueSlot() {
		g.queueShedTot.Add(1)
		w.Header().Set("Retry-After", "1")
		writeJSONError(w, http.StatusTooManyRequests, "ERR_QUEUE_OVERFLOW", "mobile-delta pool queue saturated")
		return
	}
	defer g.ReleaseQueueSlot()

	limited := io.LimitReader(r.Body, int64(g.cfg.MaxPayloadBytes)+1)
	raw, err := io.ReadAll(limited)
	if err != nil {
		writeJSONError(w, http.StatusBadRequest, "ERR_BAD_REQUEST", err.Error())
		return
	}
	if len(raw) > g.cfg.MaxPayloadBytes {
		writeJSONError(w, http.StatusRequestEntityTooLarge, "ERR_PAYLOAD_TOO_LARGE", "Payload exceeds 64 KiB limit")
		return
	}

	var ev FillEvent
	if err := json.Unmarshal(raw, &ev); err != nil {
		writeJSONError(w, http.StatusBadRequest, "ERR_BAD_REQUEST", err.Error())
		return
	}
	accountID := r.URL.Query().Get("account_id")
	if accountID == "" {
		accountID = ev.AccountID
	}
	out, err := g.PublishFill(r.Context(), accountID, ev)
	if err != nil {
		writeJSONError(w, http.StatusBadRequest, "ERR_BAD_REQUEST", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, out)
}

func (g *Gateway) handleBookDelta(w http.ResponseWriter, r *http.Request) {
	if !g.verifyAppCheck(w, r) {
		return
	}
	if !g.checkRiskHalt(w) {
		return
	}
	symbol := r.URL.Query().Get("symbol")
	if symbol == "" {
		symbol = "ACME"
	}
	seq, _ := strconv.ParseInt(r.URL.Query().Get("seq"), 10, 64)
	if seq <= 0 {
		seq = 1
	}

	bids := make([]Level, 20)
	asks := make([]Level, 20)
	for i := 0; i < 20; i++ {
		bids[i] = Level{Side: "BID", Level: i, PriceMicros: 142500000 - int64(i)*10000, Size: int64(100 + i*10)}
		asks[i] = Level{Side: "ASK", Level: i, PriceMicros: 142550000 + int64(i)*10000, Size: int64(100 + i*10)}
	}
	prev := OrderBookSnapshot{Symbol: symbol, Bids: bids, Asks: asks}
	currBids := append([]Level(nil), bids...)
	currBids[0].Size = 300
	curr := OrderBookSnapshot{Symbol: symbol, Bids: currBids, Asks: asks}

	frame, _, err := ComputeBookDelta(symbol, seq, prev, curr, "1.0.0")
	if err != nil {
		writeJSONError(w, http.StatusInternalServerError, "ERR_INTERNAL", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, frame)
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeJSONError(w http.ResponseWriter, status int, code, msg string) {
	writeJSON(w, status, map[string]string{
		"error":   code,
		"message": msg,
	})
}
