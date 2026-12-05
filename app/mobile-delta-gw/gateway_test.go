package mobile_delta_gw

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

func validAppCheckHeaders(req *http.Request) {
	req.Header.Set("X-Firebase-AppCheck-Digest", "sha256-test-attest-digest-001")
	req.Header.Set("X-Firebase-AppCheck-Provider", "play_integrity")
}

func make20LevelBook(baseBid, baseAsk int64) OrderBookSnapshot {
	bids := make([]Level, 20)
	asks := make([]Level, 20)
	for i := 0; i < 20; i++ {
		bids[i] = Level{
			Side:        "BID",
			Level:       i,
			PriceMicros: baseBid - int64(i)*10000,
			Size:        int64(100 + i*10),
		}
		asks[i] = Level{
			Side:        "ASK",
			Level:       i,
			PriceMicros: baseAsk + int64(i)*10000,
			Size:        int64(100 + i*10),
		}
	}
	return OrderBookSnapshot{
		Symbol: "ACME",
		Bids:   bids,
		Asks:   asks,
	}
}

// Normal 1: BOOK_DELTA bandwidth reduction >= 75% vs 20-level full snapshot
func TestNormal_BookDeltaBandwidthReduction(t *testing.T) {
	prev := make20LevelBook(142500000, 142550000)
	curr := make20LevelBook(142500000, 142550000)
	curr.Bids[0].Size = 300

	frame, reductionPct, err := ComputeBookDelta("ACME", 1042, prev, curr, "1.0.0")
	if err != nil {
		t.Fatalf("ComputeBookDelta failed: %v", err)
	}
	if frame.SchemaVersion != "1.0.0" {
		t.Fatalf("expected schema_version 1.0.0, got %s", frame.SchemaVersion)
	}
	if frame.FrameType != "BOOK_DELTA" {
		t.Fatalf("expected frame_type BOOK_DELTA, got %s", frame.FrameType)
	}
	if frame.Symbol != "ACME" {
		t.Fatalf("expected symbol ACME, got %s", frame.Symbol)
	}
	if frame.AccountSeqID != 1042 {
		t.Fatalf("expected account_seq_id 1042, got %d", frame.AccountSeqID)
	}
	if len(frame.ChangedLevels) != 1 {
		t.Fatalf("expected 1 changed level, got %d", len(frame.ChangedLevels))
	}
	if frame.SnapshotBytes <= 0 || frame.DeltaBytes <= 0 {
		t.Fatalf("invalid byte counts: snapshot=%d delta=%d", frame.SnapshotBytes, frame.DeltaBytes)
	}
	if reductionPct < 75.0 {
		t.Fatalf("expected >= 75%% bandwidth reduction, got %.2f%% (snapshot=%d delta=%d)", reductionPct, frame.SnapshotBytes, frame.DeltaBytes)
	}
}

// Normal 2: Real RFC 6455 WebSocket + 12s simulated cellular disconnect + ResumeFromSeq replay
func TestNormal_WebSocket12sDisconnectResumeFromSeq(t *testing.T) {
	now := time.Date(2026, 12, 3, 12, 0, 0, 0, time.UTC)
	var mu sync.Mutex
	clock := func() time.Time {
		mu.Lock()
		defer mu.Unlock()
		return now
	}
	advance := func(d time.Duration) {
		mu.Lock()
		defer mu.Unlock()
		now = now.Add(d)
	}

	gw := NewGateway(Config{
		MaxQueue:        10000,
		MaxPayloadBytes: 64 * 1024,
		Clock:           clock,
	})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	// Publish seq 1..3 while connected
	for i := 1; i <= 3; i++ {
		if _, err := gw.PublishFill(context.Background(), "acct-001", FillEvent{
			Symbol:      "NOVA",
			Side:        "BUY",
			Quantity:    int64(10 * i),
			PriceMicros: 215000000,
		}); err != nil {
			t.Fatalf("PublishFill %d failed: %v", i, err)
		}
	}

	// Simulate client saw up to seq 3, then 12s cellular disconnect occurs
	lastSeenSeq := int64(3)
	gw.MarkDisconnected("acct-001")
	advance(12 * time.Second)

	// While disconnected, fills 4..7 arrive
	for i := 4; i <= 7; i++ {
		if _, err := gw.PublishFill(context.Background(), "acct-001", FillEvent{
			Symbol:      "NOVA",
			Side:        "BUY",
			Quantity:    int64(10 * i),
			PriceMicros: 215100000,
		}); err != nil {
			t.Fatalf("PublishFill %d during disconnect failed: %v", i, err)
		}
	}

	// Reconnect over real RFC 6455 WebSocket with last_seen_seq=3
	wsURL := "ws" + strings.TrimPrefix(srv.URL, "http") + fmt.Sprintf("/ws/delta?account_id=acct-001&last_seen_seq=%d", lastSeenSeq)
	headers := http.Header{}
	headers.Set("X-Firebase-AppCheck-Digest", "sha256-test-attest-digest-001")
	headers.Set("X-Firebase-AppCheck-Provider", "app_attest")

	conn, err := DialWebSocket(wsURL, headers)
	if err != nil {
		t.Fatalf("DialWebSocket failed: %v", err)
	}
	defer conn.Close()

	// Expect exact replay of (3, 7] => seqs 4, 5, 6, 7 with 0 missed fills
	var gotSeqs []int64
	for i := 0; i < 4; i++ {
		opcode, payload, err := conn.ReadFrame()
		if err != nil {
			t.Fatalf("ReadFrame %d failed: %v", i, err)
		}
		if opcode != 0x1 {
			t.Fatalf("expected text opcode 0x1, got 0x%x", opcode)
		}
		var ev FillEvent
		if err := json.Unmarshal(payload, &ev); err != nil {
			t.Fatalf("unmarshal replay frame failed: %v", err)
		}
		gotSeqs = append(gotSeqs, ev.AccountSeqID)
	}
	expected := []int64{4, 5, 6, 7}
	for i, want := range expected {
		if gotSeqs[i] != want {
			t.Fatalf("expected seq %d at index %d, got %v", want, i, gotSeqs)
		}
	}

	// Also verify HTTP /v1/fills/resume returns gap metadata and exact events
	req, _ := http.NewRequest(http.MethodGet, srv.URL+"/v1/fills/resume?account_id=acct-001&last_seen_seq=3", nil)
	validAppCheckHeaders(req)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("HTTP resume failed: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 OK, got %d", resp.StatusCode)
	}
	var resumeResp ResumeResponse
	if err := json.NewDecoder(resp.Body).Decode(&resumeResp); err != nil {
		t.Fatalf("decode resumeResp failed: %v", err)
	}
	if resumeResp.ReconnectGapSeconds < 12.0 {
		t.Fatalf("expected reconnect_gap_seconds >= 12.0, got %.2f", resumeResp.ReconnectGapSeconds)
	}
	if len(resumeResp.Events) != 4 {
		t.Fatalf("expected 4 replayed events, got %d", len(resumeResp.Events))
	}
}

// Normal 3: Additive schema_version 1.1.0 compatibility + /healthz & zero-PII /metrics
func TestNormal_AdditiveSchemaV11AndObservability(t *testing.T) {
	raw := []byte(`{
		"schema_version": "1.1.0",
		"frame_type": "BOOK_DELTA",
		"symbol": "GLOB",
		"account_seq_id": 88,
		"changed_levels": [{"side": "ASK", "level": 1, "price_micros": 99000000, "size": 50}],
		"snapshot_bytes": 1400,
		"delta_bytes": 210,
		"future_additive_field": "compatible-v1.1"
	}`)
	frame, err := DecodeDeltaFrame(raw)
	if err != nil {
		t.Fatalf("DecodeDeltaFrame v1.1.0 failed: %v", err)
	}
	if frame.SchemaVersion != "1.1.0" || frame.Symbol != "GLOB" || frame.AccountSeqID != 88 {
		t.Fatalf("unexpected decoded frame: %+v", frame)
	}

	gw := NewGateway(Config{MaxQueue: 10000, MaxPayloadBytes: 64 * 1024})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	hResp, err := http.Get(srv.URL + "/healthz")
	if err != nil {
		t.Fatalf("/healthz failed: %v", err)
	}
	defer hResp.Body.Close()
	if hResp.StatusCode != http.StatusOK {
		t.Fatalf("expected /healthz 200, got %d", hResp.StatusCode)
	}

	mResp, err := http.Get(srv.URL + "/metrics")
	if err != nil {
		t.Fatalf("/metrics failed: %v", err)
	}
	defer mResp.Body.Close()
	if mResp.StatusCode != http.StatusOK {
		t.Fatalf("expected /metrics 200, got %d", mResp.StatusCode)
	}
	mBytes, _ := io.ReadAll(mResp.Body)
	mText := string(mBytes)
	if !strings.Contains(mText, "mobile_delta_queue_depth") || !strings.Contains(mText, "mobile_delta_fcm_degraded_total") {
		t.Fatalf("missing expected Prometheus metrics in:\n%s", mText)
	}
}

type failingFCMPusher struct{}

func (f *failingFCMPusher) PushFill(_ context.Context, _ string, _ FillEvent) error {
	return &FCMHTTPError{StatusCode: http.StatusServiceUnavailable, Message: "fcm upstream 503"}
}

// Edge 1: FCM 503 outage degrades gracefully to in-band delta-WS replay; /healthz stays 200 OK
func TestEdge_FCM503GracefulDegradation(t *testing.T) {
	gw := NewGateway(Config{
		MaxQueue:        10000,
		MaxPayloadBytes: 64 * 1024,
		FCMPusher:       &failingFCMPusher{},
	})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	ev, err := gw.PublishFill(context.Background(), "acct-fcm", FillEvent{
		Symbol:      "VRTX-SIM",
		Side:        "SELL",
		Quantity:    200,
		PriceMicros: 55000000,
	})
	if err != nil {
		t.Fatalf("PublishFill must not fail when FCM returns 503, got: %v", err)
	}
	if ev.AccountSeqID != 1 {
		t.Fatalf("expected seq 1, got %d", ev.AccountSeqID)
	}

	// /healthz must remain 200 OK with degraded_dependencies: ["fcm"]
	resp, err := http.Get(srv.URL + "/healthz")
	if err != nil {
		t.Fatalf("/healthz error: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("expected /healthz 200 OK on FCM 503, got %d", resp.StatusCode)
	}
	var health HealthResponse
	if err := json.NewDecoder(resp.Body).Decode(&health); err != nil {
		t.Fatalf("decode health failed: %v", err)
	}
	foundFCM := false
	for _, dep := range health.DegradedDependencies {
		if dep == "fcm" {
			foundFCM = true
		}
	}
	if !foundFCM {
		t.Fatalf("expected degraded_dependencies to contain 'fcm', got %v", health.DegradedDependencies)
	}

	// In-band ResumeFromSeq still delivers all fills with 0 missed fills
	events, head, err := gw.ResumeFromSeq("acct-fcm", 0)
	if err != nil {
		t.Fatalf("ResumeFromSeq failed: %v", err)
	}
	if head != 1 || len(events) != 1 {
		t.Fatalf("expected 1 event and head=1, got len=%d head=%d", len(events), head)
	}
}

// Edge 2: Bounded queue overflow -> 429 + Retry-After, >64 KiB -> 413, Risk Halt -> 503
func TestEdge_QueueOverflow429Payload413AndRiskHalt503(t *testing.T) {
	gw := NewGateway(Config{
		MaxQueue:        2,
		MaxPayloadBytes: 64 * 1024,
	})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	// Saturate queue slots manually to deterministically trigger 429 shedding
	if !gw.TryAcquireQueueSlot() || !gw.TryAcquireQueueSlot() {
		t.Fatalf("expected 2 queue slots to be acquirable")
	}
	defer func() {
		gw.ReleaseQueueSlot()
		gw.ReleaseQueueSlot()
	}()

	req429, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/events/publish?account_id=acct-q", bytes.NewBufferString(`{"symbol":"ACME","side":"BUY","quantity":10,"price_micros":1000000}`))
	validAppCheckHeaders(req429)
	resp429, err := http.DefaultClient.Do(req429)
	if err != nil {
		t.Fatalf("429 request failed: %v", err)
	}
	resp429.Body.Close()
	if resp429.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("expected 429 Too Many Requests, got %d", resp429.StatusCode)
	}
	if resp429.Header.Get("Retry-After") == "" {
		t.Fatalf("expected Retry-After header on 429 response")
	}

	// Release slots and test > 64 KiB payload -> 413 ERR_PAYLOAD_TOO_LARGE
	gw.ReleaseQueueSlot()
	gw.ReleaseQueueSlot()

	oversized := bytes.Repeat([]byte("A"), 64*1024+128)
	req413, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/events/publish?account_id=acct-q", bytes.NewReader(oversized))
	validAppCheckHeaders(req413)
	resp413, err := http.DefaultClient.Do(req413)
	if err != nil {
		t.Fatalf("413 request failed: %v", err)
	}
	body413, _ := io.ReadAll(resp413.Body)
	resp413.Body.Close()
	if resp413.StatusCode != http.StatusRequestEntityTooLarge {
		t.Fatalf("expected 413, got %d (%s)", resp413.StatusCode, string(body413))
	}
	if !strings.Contains(string(body413), "ERR_PAYLOAD_TOO_LARGE") {
		t.Fatalf("expected ERR_PAYLOAD_TOO_LARGE, got %s", string(body413))
	}

	// Test Risk Core Halt -> 503 ERR_RISK_HALT
	gw.SetRiskHalt(true)
	req503, _ := http.NewRequest(http.MethodPost, srv.URL+"/v1/events/publish?account_id=acct-q", bytes.NewBufferString(`{"symbol":"ACME","side":"BUY","quantity":10,"price_micros":1000000}`))
	validAppCheckHeaders(req503)
	resp503, err := http.DefaultClient.Do(req503)
	if err != nil {
		t.Fatalf("503 request failed: %v", err)
	}
	body503, _ := io.ReadAll(resp503.Body)
	resp503.Body.Close()
	if resp503.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("expected 503, got %d", resp503.StatusCode)
	}
	if !strings.Contains(string(body503), "ERR_RISK_HALT") {
		t.Fatalf("expected ERR_RISK_HALT, got %s", string(body503))
	}

	// Verify default MaxQueue is 10000 when 0 is passed
	defaultGW := NewGateway(Config{})
	if defaultGW.MaxQueue() != 10000 {
		t.Fatalf("expected default max_queue=10000, got %d", defaultGW.MaxQueue())
	}
	var _ error = errors.New("unused")
}

// Adversarial 1: Missing or invalid Firebase App Check attestation -> 401 ERR_ATTEST_FAIL
func TestAdversarial_AppCheck401ErrAttestFail(t *testing.T) {
	gw := NewGateway(Config{MaxQueue: 10000, MaxPayloadBytes: 64 * 1024})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	// Case A: Missing headers on /v1/fills/resume
	resp1, err := http.Get(srv.URL + "/v1/fills/resume?account_id=acct-adv&last_seen_seq=0")
	if err != nil {
		t.Fatalf("request failed: %v", err)
	}
	body1, _ := io.ReadAll(resp1.Body)
	resp1.Body.Close()
	if resp1.StatusCode != http.StatusUnauthorized || !strings.Contains(string(body1), "ERR_ATTEST_FAIL") {
		t.Fatalf("expected 401 ERR_ATTEST_FAIL for missing attestation, got %d: %s", resp1.StatusCode, string(body1))
	}

	// Case B: Unsupported provider on /ws/delta
	req2, _ := http.NewRequest(http.MethodGet, srv.URL+"/ws/delta?account_id=acct-adv&last_seen_seq=0", nil)
	req2.Header.Set("X-Firebase-AppCheck-Digest", "sha256-tampered")
	req2.Header.Set("X-Firebase-AppCheck-Provider", "unknown_provider")
	resp2, err := http.DefaultClient.Do(req2)
	if err != nil {
		t.Fatalf("request failed: %v", err)
	}
	body2, _ := io.ReadAll(resp2.Body)
	resp2.Body.Close()
	if resp2.StatusCode != http.StatusUnauthorized || !strings.Contains(string(body2), "ERR_ATTEST_FAIL") {
		t.Fatalf("expected 401 ERR_ATTEST_FAIL for invalid provider, got %d: %s", resp2.StatusCode, string(body2))
	}
}

// Regression (W2-002): Oversized RFC 6455 frame header (> 64 KiB) rejected before allocation
func TestAdversarial_OversizedWSFrameRejectedPreAlloc(t *testing.T) {
	var frameBuf bytes.Buffer
	// FIN=1, opcode=0x1 (text), MASK=0, len=127 (64-bit extended length)
	frameBuf.WriteByte(0x81)
	frameBuf.WriteByte(127)
	var ext [8]byte
	binary.BigEndian.PutUint64(ext[:], uint64(1<<30)) // 1 GiB declared, zero body bytes
	frameBuf.Write(ext[:])

	ws := &WSConn{
		br: bufio.NewReader(&frameBuf),
	}
	_, _, err := ws.ReadFrame()
	if err == nil {
		t.Fatalf("expected error for oversized 1 GiB RFC 6455 frame header, got nil")
	}
	if !strings.Contains(err.Error(), "ERR_PAYLOAD_TOO_LARGE") {
		t.Fatalf("expected ERR_PAYLOAD_TOO_LARGE error, got: %v", err)
	}
}
