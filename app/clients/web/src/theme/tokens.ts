export const WCAG_TOKENS = {
  bgPrimary: "#0B1220",
  bgSurface: "#162033",
  textPrimary: "#F8FAFC",
  textSecondary: "#CBD5E1",
  accentPrimary: "#38BDF8",
  accentFocusRing: "#FACC15",
  haltBg: "#991B1B",
  haltText: "#FFFFFF",
  buyButtonBg: "#047857",
  buyButtonText: "#FFFFFF",
  sellButtonBg: "#B91C1C",
  sellButtonText: "#FFFFFF",
  focusOutlineWidthPx: 3,
  minTouchTargetPx: 44,
  textExpansionFactor: 1.4,
} as const;

export type ThemeTokenName = keyof typeof WCAG_TOKENS;
