package mobile_delta_gw

import (
	"encoding/json"
	"fmt"
	"strings"
)

// Level represents a single price level in an order book snapshot or delta.
type Level struct {
	Side        string `json:"side"`
	Level       int    `json:"level"`
	PriceMicros int64  `json:"price_micros"`
	Size        int64  `json:"size"`
}

// OrderBookSnapshot represents a full depth snapshot for a synthetic ticker.
type OrderBookSnapshot struct {
	Symbol string  `json:"symbol"`
	Bids   []Level `json:"bids"`
	Asks   []Level `json:"asks"`
}

// BookDeltaFrame matches 03_arch.md section 3.2 Mobile Delta-WS contract.
type BookDeltaFrame struct {
	SchemaVersion string  `json:"schema_version"`
	FrameType     string  `json:"frame_type"`
	Symbol        string  `json:"symbol"`
	AccountSeqID  int64   `json:"account_seq_id"`
	ChangedLevels []Level `json:"changed_levels"`
	SnapshotBytes int     `json:"snapshot_bytes"`
	DeltaBytes    int     `json:"delta_bytes"`
}

// ComputeBookDelta computes the delta between two order book snapshots and returns
// the BookDeltaFrame along with the achieved bandwidth reduction percentage.
func ComputeBookDelta(symbol string, seqID int64, prev, curr OrderBookSnapshot, schemaVersion string) (BookDeltaFrame, float64, error) {
	if schemaVersion == "" {
		schemaVersion = "1.0.0"
	}
	if !strings.HasPrefix(schemaVersion, "1.") {
		return BookDeltaFrame{}, 0, fmt.Errorf("unsupported schema_version: %s", schemaVersion)
	}

	snapRaw, err := json.Marshal(curr)
	if err != nil {
		return BookDeltaFrame{}, 0, err
	}
	snapshotBytes := len(snapRaw)

	changed := make([]Level, 0, 4)
	changed = append(changed, diffSide(prev.Bids, curr.Bids)...)
	changed = append(changed, diffSide(prev.Asks, curr.Asks)...)

	frame := BookDeltaFrame{
		SchemaVersion: schemaVersion,
		FrameType:     "BOOK_DELTA",
		Symbol:        symbol,
		AccountSeqID:  seqID,
		ChangedLevels: changed,
		SnapshotBytes: snapshotBytes,
		DeltaBytes:    0,
	}

	// Converge DeltaBytes to exact serialized JSON length.
	for i := 0; i < 3; i++ {
		raw, err := json.Marshal(frame)
		if err != nil {
			return BookDeltaFrame{}, 0, err
		}
		if frame.DeltaBytes == len(raw) {
			break
		}
		frame.DeltaBytes = len(raw)
	}

	if snapshotBytes == 0 {
		return frame, 0, nil
	}
	reductionPct := (1.0 - float64(frame.DeltaBytes)/float64(snapshotBytes)) * 100.0
	return frame, reductionPct, nil
}

func diffSide(prev, curr []Level) []Level {
	prevByIdx := make(map[int]Level, len(prev))
	for _, lv := range prev {
		prevByIdx[lv.Level] = lv
	}
	var out []Level
	for _, lv := range curr {
		old, ok := prevByIdx[lv.Level]
		if !ok || old.PriceMicros != lv.PriceMicros || old.Size != lv.Size || old.Side != lv.Side {
			out = append(out, lv)
		}
	}
	return out
}

// DecodeDeltaFrame decodes a BookDeltaFrame with additive v1.x unknown-field compatibility (EXT-09).
func DecodeDeltaFrame(raw []byte) (BookDeltaFrame, error) {
	var frame BookDeltaFrame
	if err := json.Unmarshal(raw, &frame); err != nil {
		return BookDeltaFrame{}, err
	}
	if !strings.HasPrefix(frame.SchemaVersion, "1.") {
		return BookDeltaFrame{}, fmt.Errorf("unsupported schema_version: %s", frame.SchemaVersion)
	}
	return frame, nil
}
