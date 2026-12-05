import React, { useState } from "react";
import { WCAG_TOKENS } from "./theme/tokens";
import { SupportedLocale, formatTimestamp, t } from "./i18n";
import { RiskHaltBanner } from "./components/RiskHaltBanner";
import { OrderTicket, SyntheticTicker } from "./components/OrderTicket";
import { WorkspaceBar } from "./components/WorkspaceBar";

export const WEB_ENDPOINTS = {
  restOrderUrl: "https://trade.example.com/v1/orders",
  wssQuotesUrl: "wss://trade.example.com/ws/quotes",
} as const;

const PRESETS = ["ACME-Book", "NOVA-Depth", "GLOB-Tape", "VRTX-SIM-Grid"] as const;

export function App() {
  const [locale, setLocale] = useState<SupportedLocale>("en-US");
  const [activePreset, setActivePreset] = useState<number>(0);
  const [halted, setHalted] = useState<boolean>(false);

  const handleSubmitOrder = async (payload: {
    idempotencyKey: string;
    symbol: SyntheticTicker;
    side: "BUY" | "SELL";
    quantity: number;
    limitPriceMicros: number;
  }) => {
    const response = await fetch(WEB_ENDPOINTS.restOrderUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": payload.idempotencyKey,
      },
      body: JSON.stringify({
        schema_version: "1.0.0",
        symbol: payload.symbol,
        side: payload.side,
        quantity: payload.quantity,
        limit_price_micros: payload.limitPriceMicros,
      }),
    });
    return { status: response.status };
  };

  return (
    <div
      style={{
        backgroundColor: WCAG_TOKENS.bgPrimary,
        color: WCAG_TOKENS.textPrimary,
        minHeight: "100vh",
      }}
    >
      <header>
        <h1>{t(locale, "app.title")}</h1>
        <span style={{ color: WCAG_TOKENS.textSecondary }}>
          {t(locale, "ws.statusConnected")} —{" "}
          {formatTimestamp(locale, 1733260800000)}
        </span>
      </header>

      <WorkspaceBar
        locale={locale}
        presets={PRESETS}
        activeIndex={activePreset}
        onSelectPreset={setActivePreset}
        onToggleLocale={() =>
          setLocale((prev) => (prev === "en-US" ? "es-ES" : "en-US"))
        }
      />

      <main id="main-trading-workspace">
        <RiskHaltBanner
          halted={halted}
          locale={locale}
          latencyMs={420}
          onAcknowledge={() => setHalted(false)}
        />
        <OrderTicket
          locale={locale}
          halted={halted}
          onSubmitOrder={handleSubmitOrder}
        />
      </main>
    </div>
  );
}
