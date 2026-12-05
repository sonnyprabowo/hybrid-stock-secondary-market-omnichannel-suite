package gateway

import (
	"bufio"
	"bytes"
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type fakeClock struct {
	mu  sync.Mutex
	now time.Time
}

func newFakeClock(t time.Time) *fakeClock {
	return &fakeClock{now: t}
}

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *fakeClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

func newOrderReq(t *testing.T, url, auth, idemKey string, body []byte) *http.Request {
	t.Helper()
	req, err := http.NewRequest(http.MethodPost, url+"/v1/orders", bytes.NewReader(body))
	if err != nil {
		t.Fatalf("new request: %v", err)
	}
	req.Header.Set("Content-Type", "application/json")
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	if idemKey != "" {
		req.Header.Set("Idempotency-Key", idemKey)
	}
	return req
}

// Normal 1: Idempotency-Key 24h TTL returns cached 201 on identical retry (0 duplicate commits),
// 409 ERR_IDEMPOTENCY_CONFLICT on mismatch, and commits cleanly after 24h TTL expires.
func TestNormal_IdempotencyLifecycleAndTTL(t *testing.T) {
	clk := newFakeClock(time.Date(2026, 12, 3, 12, 0, 0, 0, time.UTC))
	gw := NewGateway(Config{Now: clk.Now})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	payload := []byte(`{"schema_version":"1.0.0","symbol":"ACME","side":"BUY","quantity":100,"limit_price_micros":142500000}`)
	req1 := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-001", "idem-acme-001", payload)
	resp1, err := http.DefaultClient.Do(req1)
	if err != nil {
		t.Fatalf("do req1: %v", err)
	}
	defer resp1.Body.Close()
	if resp1.StatusCode != http.StatusCreated {
		t.Fatalf("expected 201 Created, got %d", resp1.StatusCode)
	}

	var out1 OrderResponse
	if err := json.NewDecoder(resp1.Body).Decode(&out1); err != nil {
		t.Fatalf("decode resp1: %v", err)
	}
	if out1.OrderID == "" || out1.AccountSeqID != 1 {
		t.Fatalf("unexpected out1: %+v", out1)
	}
	if gw.LedgerLen() != 1 {
		t.Fatalf("expected 1 ledger row, got %d", gw.LedgerLen())
	}

	// Identical retry within 24h -> cached 201, identical order_id, 0 duplicate ledger rows.
	clk.Advance(1 * time.Hour)
	req2 := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-001", "idem-acme-001", payload)
	resp2, err := http.DefaultClient.Do(req2)
	if err != nil {
		t.Fatalf("do req2: %v", err)
	}
	defer resp2.Body.Close()
	if resp2.StatusCode != http.StatusCreated {
		t.Fatalf("expected cached 201 Created, got %d", resp2.StatusCode)
	}
	var out2 OrderResponse
	if err := json.NewDecoder(resp2.Body).Decode(&out2); err != nil {
		t.Fatalf("decode resp2: %v", err)
	}
	if out2.OrderID != out1.OrderID || out2.AccountSeqID != out1.AccountSeqID {
		t.Fatalf("cached response mismatch: %+v vs %+v", out2, out1)
	}
	if gw.LedgerLen() != 1 {
		t.Fatalf("expected 1 ledger row after retry, got %d", gw.LedgerLen())
	}

	// Same key, different payload within 24h -> 409 Conflict ERR_IDEMPOTENCY_CONFLICT.
	diffPayload := []byte(`{"schema_version":"1.0.0","symbol":"ACME","side":"BUY","quantity":200,"limit_price_micros":142500000}`)
	req3 := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-001", "idem-acme-001", diffPayload)
	resp3, err := http.DefaultClient.Do(req3)
	if err != nil {
		t.Fatalf("do req3: %v", err)
	}
	defer resp3.Body.Close()
	if resp3.StatusCode != http.StatusConflict {
		t.Fatalf("expected 409 Conflict, got %d", resp3.StatusCode)
	}
	body3, _ := io.ReadAll(resp3.Body)
	if !strings.Contains(string(body3), ErrIdempotencyConflict) {
		t.Fatalf("expected %s, got %s", ErrIdempotencyConflict, string(body3))
	}

	// Advance past 24h TTL -> key expires and commits cleanly as new ledger row.
	clk.Advance(24 * time.Hour)
	req4 := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-001", "idem-acme-001", diffPayload)
	resp4, err := http.DefaultClient.Do(req4)
	if err != nil {
		t.Fatalf("do req4: %v", err)
	}
	defer resp4.Body.Close()
	if resp4.StatusCode != http.StatusCreated {
		t.Fatalf("expected 201 Created after TTL expiry, got %d", resp4.StatusCode)
	}
	var out4 OrderResponse
	if err := json.NewDecoder(resp4.Body).Decode(&out4); err != nil {
		t.Fatalf("decode resp4: %v", err)
	}
	if out4.OrderID == out1.OrderID || out4.AccountSeqID != 2 {
		t.Fatalf("expected new order after TTL expiry, got %+v", out4)
	}
	if gw.LedgerLen() != 2 {
		t.Fatalf("expected 2 ledger rows, got %d", gw.LedgerLen())
	}
}

// Normal 2: RFC 6455 WebSocket /ws/quotes streams synthetic clean-room quotes.
func TestNormal_WebSocketQuoteFanout(t *testing.T) {
	gw := NewGateway(Config{})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	addr := strings.TrimPrefix(srv.URL, "http://")
	conn, err := net.DialTimeout("tcp", addr, 3*time.Second)
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	defer conn.Close()

	wsKey := "dGhlIHNhbXBsZSBub25jZQ=="
	reqStr := "GET /ws/quotes HTTP/1.1\r\n" +
		"Host: " + addr + "\r\n" +
		"Upgrade: websocket\r\n" +
		"Connection: Upgrade\r\n" +
		"Sec-WebSocket-Key: " + wsKey + "\r\n" +
		"Sec-WebSocket-Version: 13\r\n\r\n"
	if _, err := conn.Write([]byte(reqStr)); err != nil {
		t.Fatalf("write handshake: %v", err)
	}

	reader := bufio.NewReader(conn)
	statusLine, err := reader.ReadString('\n')
	if err != nil || !strings.Contains(statusLine, "101 Switching Protocols") {
		t.Fatalf("expected 101 Switching Protocols, got %q (err=%v)", statusLine, err)
	}

	var acceptHdr string
	for {
		line, err := reader.ReadString('\n')
		if err != nil {
			t.Fatalf("read header: %v", err)
		}
		if line == "\r\n" {
			break
		}
		if strings.HasPrefix(strings.ToLower(line), "sec-websocket-accept:") {
			acceptHdr = strings.TrimSpace(strings.SplitN(line, ":", 2)[1])
		}
	}

	h := sha1.Sum([]byte(wsKey + "258EAFA5-E914-47FA-95CA-C5AB0DC85B11"))
	expectedAccept := base64.StdEncoding.EncodeToString(h[:])
	if acceptHdr != expectedAccept {
		t.Fatalf("unexpected Sec-WebSocket-Accept: got %q want %q", acceptHdr, expectedAccept)
	}

	// Read one RFC 6455 text frame.
	_ = conn.SetReadDeadline(time.Now().Add(3 * time.Second))
	b0, err := reader.ReadByte()
	if err != nil {
		t.Fatalf("read frame byte 0: %v", err)
	}
	b1, err := reader.ReadByte()
	if err != nil {
		t.Fatalf("read frame byte 1: %v", err)
	}
	if b0&0x0F != 0x01 {
		t.Fatalf("expected text frame opcode 1, got %d", b0&0x0F)
	}
	length := int(b1 & 0x7F)
	if length == 126 {
		var ext [2]byte
		if _, err := io.ReadFull(reader, ext[:]); err != nil {
			t.Fatalf("read ext16: %v", err)
		}
		length = int(binary.BigEndian.Uint16(ext[:]))
	}
	framePayload := make([]byte, length)
	if _, err := io.ReadFull(reader, framePayload); err != nil {
		t.Fatalf("read payload: %v", err)
	}

	var quote QuoteFrame
	if err := json.Unmarshal(framePayload, &quote); err != nil {
		t.Fatalf("unmarshal quote: %v", err)
	}
	if !IsAllowedSyntheticTicker(quote.Symbol) {
		t.Fatalf("unexpected non-synthetic ticker in quote: %q", quote.Symbol)
	}
	if quote.BidMicros <= 0 || quote.AskMicros <= 0 {
		t.Fatalf("invalid quote prices: %+v", quote)
	}
}

// Normal 3: Additive schema_version v1.1.0 with unknown fields ignored safely, plus /healthz & zero-PII /metrics.
func TestNormal_AdditiveSchemaHealthAndZeroPIIMetrics(t *testing.T) {
	gw := NewGateway(Config{})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	payload := []byte(`{"schema_version":"1.1.0","symbol":"NOVA","side":"SELL","quantity":50,"limit_price_micros":99000000,"future_additive_flag":true}`)
	req := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-002", "idem-nova-001", payload)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("do req: %v", err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("expected 201 Created for v1.1.0 additive payload, got %d", resp.StatusCode)
	}

	hResp, err := http.Get(srv.URL + "/healthz")
	if err != nil {
		t.Fatalf("get /healthz: %v", err)
	}
	hResp.Body.Close()
	if hResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 OK on /healthz, got %d", hResp.StatusCode)
	}

	mResp, err := http.Get(srv.URL + "/metrics")
	if err != nil {
		t.Fatalf("get /metrics: %v", err)
	}
	defer mResp.Body.Close()
	if mResp.StatusCode != http.StatusOK {
		t.Fatalf("expected 200 OK on /metrics, got %d", mResp.StatusCode)
	}
	mBytes, _ := io.ReadAll(mResp.Body)
	mText := string(mBytes)
	for _, metric := range []string{
		"order_api_requests_total",
		"order_api_success_total",
		"missed_fills_total",
		"risk_breaker_trip_latency_seconds",
	} {
		if !strings.Contains(mText, metric) {
			t.Fatalf("missing metric %q in /metrics", metric)
		}
	}
	for _, forbiddenLabel := range []string{"account_id=", "email=", "client_ip=", "authorization="} {
		if strings.Contains(strings.ToLower(mText), forbiddenLabel) {
			t.Fatalf("PII label %q leaked in /metrics", forbiddenLabel)
		}
	}
}

// Edge 1: Payload > 64 KiB returns 413 ERR_PAYLOAD_TOO_LARGE, and risk breaker trip returns 503 ERR_RISK_HALT.
func TestEdge_PayloadCapAndRiskBreakerHalt(t *testing.T) {
	gw := NewGateway(Config{})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	oversized := bytes.Repeat([]byte("A"), MaxRESTPayloadBytes+1)
	req := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-003", "idem-big-001", oversized)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("do oversized: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusRequestEntityTooLarge {
		t.Fatalf("expected 413, got %d", resp.StatusCode)
	}
	b, _ := io.ReadAll(resp.Body)
	if !strings.Contains(string(b), ErrPayloadTooLarge) {
		t.Fatalf("expected %s, got %s", ErrPayloadTooLarge, string(b))
	}

	gw.SetRiskHalt(true)
	valid := []byte(`{"schema_version":"1.0.0","symbol":"GLOB","side":"BUY","quantity":10,"limit_price_micros":5000000}`)
	reqHalt := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-003", "idem-halt-001", valid)
	respHalt, err := http.DefaultClient.Do(reqHalt)
	if err != nil {
		t.Fatalf("do halt: %v", err)
	}
	defer respHalt.Body.Close()
	if respHalt.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("expected 503, got %d", respHalt.StatusCode)
	}
	bh, _ := io.ReadAll(respHalt.Body)
	if !strings.Contains(string(bh), ErrRiskHalt) {
		t.Fatalf("expected %s, got %s", ErrRiskHalt, string(bh))
	}
}

// Edge 2: Bounded pool queue overflow sheds with 429 Too Many Requests + Retry-After, default max_queue=10000.
func TestEdge_BoundedQueueOverflowShedding429(t *testing.T) {
	if DefaultMaxQueue != 10000 {
		t.Fatalf("expected DefaultMaxQueue=10000, got %d", DefaultMaxQueue)
	}
	gate := make(chan struct{})
	entered := make(chan struct{}, 2)
	gw := NewGateway(Config{
		MaxQueue: 1,
		BeforeCommitHook: func() {
			entered <- struct{}{}
			<-gate
		},
	})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		p := []byte(`{"schema_version":"1.0.0","symbol":"VRTX-SIM","side":"BUY","quantity":5,"limit_price_micros":1000000}`)
		req := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-004", "idem-q-001", p)
		resp, err := http.DefaultClient.Do(req)
		if err == nil {
			resp.Body.Close()
		}
	}()

	<-entered
	p2 := []byte(`{"schema_version":"1.0.0","symbol":"VRTX-SIM","side":"BUY","quantity":5,"limit_price_micros":1000000}`)
	req2 := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-004", "idem-q-002", p2)
	resp2, err := http.DefaultClient.Do(req2)
	if err != nil {
		close(gate)
		t.Fatalf("do req2: %v", err)
	}
	resp2.Body.Close()
	close(gate)
	wg.Wait()

	if resp2.StatusCode != http.StatusTooManyRequests {
		t.Fatalf("expected 429 Too Many Requests, got %d", resp2.StatusCode)
	}
	if resp2.Header.Get("Retry-After") == "" {
		t.Fatalf("expected Retry-After header on 429 response")
	}
}

// Adversarial 1: Missing/invalid Bearer auth (401), non-synthetic ticker (400), and INV-07 UI layout injection (400 ERR_LEDGER_LAYOUT_FORBIDDEN).
func TestAdversarial_AuthTickerAndLayoutInjection(t *testing.T) {
	gw := NewGateway(Config{})
	srv := httptest.NewServer(gw.Handler())
	defer srv.Close()

	valid := []byte(`{"schema_version":"1.0.0","symbol":"ACME","side":"BUY","quantity":10,"limit_price_micros":1000000}`)

	// Missing Authorization -> 401
	reqNoAuth := newOrderReq(t, srv.URL, "", "idem-adv-001", valid)
	respNoAuth, err := http.DefaultClient.Do(reqNoAuth)
	if err != nil {
		t.Fatalf("do no auth: %v", err)
	}
	respNoAuth.Body.Close()
	if respNoAuth.StatusCode != http.StatusUnauthorized {
		t.Fatalf("expected 401 Unauthorized, got %d", respNoAuth.StatusCode)
	}

	// Non-synthetic ticker -> 400 ERR_SCHEMA_INVALID
	badTicker := []byte(`{"schema_version":"1.0.0","symbol":"REAL_UNKNOWN","side":"BUY","quantity":10,"limit_price_micros":1000000}`)
	reqBadTicker := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-005", "idem-adv-002", badTicker)
	respBadTicker, err := http.DefaultClient.Do(reqBadTicker)
	if err != nil {
		t.Fatalf("do bad ticker: %v", err)
	}
	respBadTicker.Body.Close()
	if respBadTicker.StatusCode != http.StatusBadRequest {
		t.Fatalf("expected 400 Bad Request for non-synthetic ticker, got %d", respBadTicker.StatusCode)
	}

	// INV-07 UI layout injection -> 400 ERR_LEDGER_LAYOUT_FORBIDDEN
	layoutPayload := []byte(`{"schema_version":"1.0.0","symbol":"ACME","side":"BUY","quantity":10,"limit_price_micros":1000000,"workspace_layout":{"panels":2}}`)
	reqLayout := newOrderReq(t, srv.URL, "Bearer test-oidc-jwt-token-005", "idem-adv-003", layoutPayload)
	respLayout, err := http.DefaultClient.Do(reqLayout)
	if err != nil {
		t.Fatalf("do layout: %v", err)
	}
	defer respLayout.Body.Close()
	if respLayout.StatusCode != http.StatusBadRequest {
		t.Fatalf("expected 400 Bad Request for UI layout injection, got %d", respLayout.StatusCode)
	}
	bl, _ := io.ReadAll(respLayout.Body)
	if !strings.Contains(string(bl), ErrLedgerLayoutForbidden) {
		t.Fatalf("expected %s, got %s", ErrLedgerLayoutForbidden, string(bl))
	}
}
