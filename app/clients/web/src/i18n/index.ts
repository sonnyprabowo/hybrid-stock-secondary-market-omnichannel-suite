import enUS from "./en-US.json";
import esES from "./es-ES.json";

export type SupportedLocale = "en-US" | "es-ES";
export type TranslationKey = keyof typeof enUS;

const BUNDLES: Record<SupportedLocale, Record<TranslationKey, string>> = {
  "en-US": enUS,
  "es-ES": esES,
};

export function t(locale: SupportedLocale, key: TranslationKey): string {
  return BUNDLES[locale][key] ?? BUNDLES["en-US"][key];
}

export function formatPriceMicros(
  locale: SupportedLocale,
  priceMicros: number,
  currency = "USD"
): string {
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  }).format(priceMicros / 1_000_000);
}

export function formatQuantity(locale: SupportedLocale, qty: number): string {
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(qty);
}

export function formatTimestamp(locale: SupportedLocale, unixMs: number): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "short",
    timeStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(unixMs));
}

export function fitsExpansionBudget(
  baseText: string,
  localizedText: string,
  expansionFactor = 1.4
): boolean {
  const maxAllowed = Math.ceil(baseText.length * expansionFactor) + 8;
  return localizedText.length <= maxAllowed;
}
