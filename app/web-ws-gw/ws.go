package gateway

import (
	"bufio"
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"
)

const wsGUID = "258EAFA5-E914-47FA-95CA-C5AB0DC85B11"

// QuoteFrame represents a clean-room synthetic market quote streamed over RFC 6455 WebSocket.
type QuoteFrame struct {
	SchemaVersion string `json:"schema_version"`
	FrameType     string `json:"frame_type"`
	Symbol        string `json:"symbol"`
	BidMicros     int64  `json:"bid_micros"`
	AskMicros     int64  `json:"ask_micros"`
	Seq           uint64 `json:"seq"`
	TsUnixNs      int64  `json:"ts_unix_ns"`
}

func (g *Gateway) handleWSQuotes(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeJSONError(w, http.StatusMethodNotAllowed, ErrSchemaInvalid, "method not allowed")
		return
	}
	if !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") ||
		!headerContainsToken(r.Header.Get("Connection"), "upgrade") ||
		r.Header.Get("Sec-WebSocket-Version") != "13" {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "invalid websocket upgrade headers")
		return
	}
	wsKey := strings.TrimSpace(r.Header.Get("Sec-WebSocket-Key"))
	if wsKey == "" {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "missing Sec-WebSocket-Key")
		return
	}

	filterSymbol := strings.TrimSpace(r.URL.Query().Get("symbol"))
	if filterSymbol != "" && !IsAllowedSyntheticTicker(filterSymbol) {
		writeJSONError(w, http.StatusBadRequest, ErrSchemaInvalid, "invalid synthetic symbol filter")
		return
	}

	hijacker, ok := w.(http.Hijacker)
	if !ok {
		writeJSONError(w, http.StatusInternalServerError, ErrSchemaInvalid, "websocket hijack unsupported")
		return
	}
	conn, rw, err := hijacker.Hijack()
	if err != nil {
		return
	}
	defer conn.Close()

	sum := sha1.Sum([]byte(wsKey + wsGUID))
	accept := base64.StdEncoding.EncodeToString(sum[:])

	respHeaders := "HTTP/1.1 101 Switching Protocols\r\n" +
		"Upgrade: websocket\r\n" +
		"Connection: Upgrade\r\n" +
		"Sec-WebSocket-Accept: " + accept + "\r\n\r\n"
	if _, err := rw.WriteString(respHeaders); err != nil {
		return
	}
	if err := rw.Flush(); err != nil {
		return
	}

	var writeMu sync.Mutex
	done := make(chan struct{})

	go func() {
		defer close(done)
		readClientControlFrames(rw.Reader, &writeMu, conn)
	}()

	symbols := allowedSyntheticList
	if filterSymbol != "" {
		symbols = []string{filterSymbol}
	}

	var seq uint64 = 1
	sendQuote := func(idx int) error {
		sym := symbols[idx%len(symbols)]
		base := int64(142_500_000 + (idx%5)*10_000)
		frame := QuoteFrame{
			SchemaVersion: "1.0.0",
			FrameType:     "QUOTE_TICK",
			Symbol:        sym,
			BidMicros:     base,
			AskMicros:     base + 20_000,
			Seq:           seq,
			TsUnixNs:      g.now().UnixNano(),
		}
		seq++
		payload, err := json.Marshal(frame)
		if err != nil {
			return err
		}
		writeMu.Lock()
		defer writeMu.Unlock()
		return writeWSFrame(conn, 0x01, payload)
	}

	if err := sendQuote(0); err != nil {
		return
	}

	ticker := time.NewTicker(250 * time.Millisecond)
	defer ticker.Stop()

	idx := 1
	for {
		select {
		case <-done:
			return
		case <-ticker.C:
			if err := sendQuote(idx); err != nil {
				return
			}
			idx++
		}
	}
}

func readClientControlFrames(r *bufio.Reader, writeMu *sync.Mutex, w io.Writer) {
	for {
		b0, err := r.ReadByte()
		if err != nil {
			return
		}
		b1, err := r.ReadByte()
		if err != nil {
			return
		}
		opcode := b0 & 0x0F
		masked := (b1 & 0x80) != 0
		length := uint64(b1 & 0x7F)
		switch length {
		case 126:
			var ext [2]byte
			if _, err := io.ReadFull(r, ext[:]); err != nil {
				return
			}
			length = uint64(binary.BigEndian.Uint16(ext[:]))
		case 127:
			var ext [8]byte
			if _, err := io.ReadFull(r, ext[:]); err != nil {
				return
			}
			length = binary.BigEndian.Uint64(ext[:])
		}
		var maskKey [4]byte
		if masked {
			if _, err := io.ReadFull(r, maskKey[:]); err != nil {
				return
			}
		}
		if length > MaxRESTPayloadBytes {
			return
		}
		payload := make([]byte, length)
		if _, err := io.ReadFull(r, payload); err != nil {
			return
		}
		if masked {
			for i := range payload {
				payload[i] ^= maskKey[i%4]
			}
		}

		switch opcode {
		case 0x08: // Close
			writeMu.Lock()
			_ = writeWSFrame(w, 0x08, nil)
			writeMu.Unlock()
			return
		case 0x09: // Ping -> Pong
			writeMu.Lock()
			_ = writeWSFrame(w, 0x0A, payload)
			writeMu.Unlock()
		}
	}
}

func writeWSFrame(w io.Writer, opcode byte, payload []byte) error {
	header := make([]byte, 0, 10)
	header = append(header, 0x80|opcode)
	n := len(payload)
	switch {
	case n < 126:
		header = append(header, byte(n))
	case n <= 65535:
		header = append(header, 126, byte(n>>8), byte(n))
	default:
		var ext [8]byte
		binary.BigEndian.PutUint64(ext[:], uint64(n))
		header = append(header, 127)
		header = append(header, ext[:]...)
	}
	if _, err := w.Write(header); err != nil {
		return err
	}
	if n > 0 {
		if _, err := w.Write(payload); err != nil {
			return err
		}
	}
	return nil
}

func headerContainsToken(headerVal, token string) bool {
	for _, part := range strings.Split(headerVal, ",") {
		if strings.EqualFold(strings.TrimSpace(part), token) {
			return true
		}
	}
	return false
}
