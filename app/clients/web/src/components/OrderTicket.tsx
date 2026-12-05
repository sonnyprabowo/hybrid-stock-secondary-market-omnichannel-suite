import React, { useState } from "react";
import { WCAG_TOKENS } from "../theme/tokens";
import {
  SupportedLocale,
  formatPriceMicros,
  formatQuantity,
  t,
} from "../i18n";

export const SYNTHETIC_TICKERS = ["ACME", "NOVA", "GLOB", "VRTX-SIM"] as const;
export type SyntheticTicker = (typeof SYNTHETIC_TICKERS)[number];

export interface OrderTicketProps {
  locale: SupportedLocale;
  halted: boolean;
  onSubmitOrder: (payload: {
    idempotencyKey: string;
    symbol: SyntheticTicker;
    side: "BUY" | "SELL";
    quantity: number;
    limitPriceMicros: number;
  }) => Promise<{ status: number; orderId?: string }>;
}

export function OrderTicket({
  locale,
  halted,
  onSubmitOrder,
}: OrderTicketProps) {
  const [symbol, setSymbol] = useState<SyntheticTicker>("ACME");
  const [side, setSide] = useState<"BUY" | "SELL">("BUY");
  const [quantity, setQuantity] = useState<number>(100);
  const [limitPriceMicros, setLimitPriceMicros] = useState<number>(142_500_000);
  const [statusMsg, setStatusMsg] = useState<string>("");

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (halted) {
      setStatusMsg(t(locale, "ticket.riskHaltedError"));
      return;
    }
    const idempotencyKey = `idem-${symbol.toLowerCase()}-${Date.now()}`;
    const res = await onSubmitOrder({
      idempotencyKey,
      symbol,
      side,
      quantity,
      limitPriceMicros,
    });
    if (res.status === 409) {
      setStatusMsg(t(locale, "ticket.idempotencyConflict"));
    } else if (res.status === 503) {
      setStatusMsg(t(locale, "ticket.riskHaltedError"));
    } else {
      setStatusMsg(
        `${symbol} ${side} ${formatQuantity(locale, quantity)} @ ${formatPriceMicros(locale, limitPriceMicros)}`
      );
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLFormElement>) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      void handleSubmit(event as unknown as React.FormEvent);
    }
  };

  return (
    <section aria-labelledby="order-ticket-heading">
      <h2 id="order-ticket-heading">{t(locale, "ticket.heading")}</h2>
      <form onSubmit={handleSubmit} onKeyDown={handleKeyDown}>
        <label htmlFor="ticker-select">{t(locale, "ticket.symbol")}</label>
        <select
          id="ticker-select"
          aria-label={t(locale, "ticket.symbol")}
          value={symbol}
          onChange={(e) => setSymbol(e.target.value as SyntheticTicker)}
        >
          {SYNTHETIC_TICKERS.map((sym) => (
            <option key={sym} value={sym}>
              {sym}
            </option>
          ))}
        </select>

        <div role="group" aria-label={t(locale, "ticket.side")}>
          <button
            type="button"
            aria-pressed={side === "BUY"}
            onClick={() => setSide("BUY")}
            style={{
              backgroundColor: WCAG_TOKENS.buyButtonBg,
              color: WCAG_TOKENS.buyButtonText,
              minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
            }}
          >
            {t(locale, "ticket.sideBuy")}
          </button>
          <button
            type="button"
            aria-pressed={side === "SELL"}
            onClick={() => setSide("SELL")}
            style={{
              backgroundColor: WCAG_TOKENS.sellButtonBg,
              color: WCAG_TOKENS.sellButtonText,
              minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
            }}
          >
            {t(locale, "ticket.sideSell")}
          </button>
        </div>

        <label htmlFor="qty-input">{t(locale, "ticket.quantity")}</label>
        <input
          id="qty-input"
          type="number"
          min={1}
          value={quantity}
          onChange={(e) => setQuantity(Math.max(1, Number(e.target.value)))}
        />

        <label htmlFor="price-input">{t(locale, "ticket.limitPrice")}</label>
        <input
          id="price-input"
          type="number"
          min={1}
          value={limitPriceMicros}
          onChange={(e) =>
            setLimitPriceMicros(Math.max(1, Number(e.target.value)))
          }
        />

        <button
          type="submit"
          aria-label={t(locale, "ticket.submit")}
          disabled={halted}
          style={{
            backgroundColor: WCAG_TOKENS.accentPrimary,
            color: WCAG_TOKENS.bgPrimary,
            minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
          }}
        >
          {t(locale, "ticket.submit")}
        </button>

        {statusMsg ? (
          <p role="status" aria-live="polite">
            {statusMsg}
          </p>
        ) : null}
      </form>
    </section>
  );
}
