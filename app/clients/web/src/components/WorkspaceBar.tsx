import React from "react";
import { WCAG_TOKENS } from "../theme/tokens";
import { SupportedLocale, t } from "../i18n";

export interface WorkspaceBarProps {
  locale: SupportedLocale;
  presets: readonly string[];
  activeIndex: number;
  onSelectPreset: (index: number) => void;
  onToggleLocale: () => void;
}

export function WorkspaceBar({
  locale,
  presets,
  activeIndex,
  onSelectPreset,
  onToggleLocale,
}: WorkspaceBarProps) {
  const handleNavKeyDown = (
    event: React.KeyboardEvent<HTMLElement>,
    index: number
  ) => {
    if (event.key === "ArrowRight") {
      event.preventDefault();
      onSelectPreset((index + 1) % presets.length);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      onSelectPreset((index - 1 + presets.length) % presets.length);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelectPreset(index);
    }
  };

  return (
    <nav
      aria-label={t(locale, "nav.workspace")}
      style={{
        backgroundColor: WCAG_TOKENS.bgSurface,
        color: WCAG_TOKENS.textPrimary,
        display: "flex",
        gap: "8px",
        padding: "8px 16px",
      }}
    >
      {presets.map((preset, index) => (
        <button
          key={preset}
          type="button"
          aria-current={index === activeIndex ? "page" : undefined}
          onClick={() => onSelectPreset(index)}
          onKeyDown={(e) => handleNavKeyDown(e, index)}
          style={{
            minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
            backgroundColor: WCAG_TOKENS.bgPrimary,
            color: WCAG_TOKENS.textPrimary,
          }}
        >
          {preset}
        </button>
      ))}
      <button
        type="button"
        aria-label={t(locale, "nav.localeToggle")}
        onClick={onToggleLocale}
        style={{
          marginLeft: "auto",
          minHeight: `${WCAG_TOKENS.minTouchTargetPx}px`,
          backgroundColor: WCAG_TOKENS.bgPrimary,
          color: WCAG_TOKENS.accentPrimary,
        }}
      >
        {locale}
      </button>
    </nav>
  );
}
