import React from "react";
import { WCAG_TOKENS } from "../theme/tokens";
import { SupportedLocale, t } from "../i18n";

export interface RiskHaltBannerProps {
  halted: boolean;
  locale: SupportedLocale;
  latencyMs: number;
  onAcknowledge: () => void;
}

export function RiskHaltBanner({
  halted,
  locale,
  latencyMs,
  onAcknowledge,
}: RiskHaltBannerProps) {
  if (!halted) {
    return null;
  }

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      onAcknowledge();
    }
  };

  return (
    <div
      role="alert"
      aria-live="assertive"
      aria-atomic="true"
      onKeyDown={handleKeyDown}
      style={{
        backgroundColor: WCAG_TOKENS.haltBg,
        color: WCAG_TOKENS.haltText,
        padding: "12px 16px",
        outline: `${WCAG_TOKENS.focusOutlineWidthPx}px solid ${WCAG_TOKENS.accentFocusRing}`,
      }}
    >
      <strong>{t(locale, "risk.haltTitle")}</strong>{" "}
      <span>{t(locale, "risk.haltMessage")}</span>{" "}
      <span data-sla-ms={latencyMs}>({latencyMs} ms)</span>
      <button
        type="button"
        aria-label={t(locale, "risk.dismiss")}
        onClick={onAcknowledge}
        style={{
          marginLeft: "12px",
          minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
          backgroundColor: WCAG_TOKENS.bgPrimary,
          color: WCAG_TOKENS.textPrimary,
        }}
      >
        {t(locale, "risk.dismiss")}
      </button>
    </div>
  );
}
