// ─────────────────────────────────────────────────────────────────────────────
// fmt.ts — Global safe number formatters
//
// Every function handles: null | undefined | NaN | Infinity | non-number.
// Never call .toFixed() directly on potentially unsafe values.
// Use these helpers throughout all dashboard components.
// ─────────────────────────────────────────────────────────────────────────────

/** Returns true if v is a real finite number (rules out null/undefined/NaN/±Infinity). */
export function isFiniteNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/**
 * Format a number with `decimals` decimal places.
 * Returns `fallback` ("--" by default) for any non-finite input.
 */
export function safeNum(
  v: unknown,
  decimals = 2,
  fallback = "--",
): string {
  return isFiniteNum(v) ? v.toFixed(decimals) : fallback;
}

/**
 * Format a price value (2 decimal places).
 * E.g. 2650.45 → "2650.45", null → "--"
 */
export function safePrice(v: unknown, fallback = "--"): string {
  return safeNum(v, 2, fallback);
}

/**
 * Format a percentage (appends %).
 * E.g. 62.5 → "62.5%", null → "--"
 */
export function safePct(
  v: unknown,
  decimals = 1,
  fallback = "--",
): string {
  return isFiniteNum(v) ? `${v.toFixed(decimals)}%` : fallback;
}

/**
 * Format an ATR value (2 decimal places).
 */
export function safeATR(v: unknown, fallback = "--"): string {
  return safeNum(v, 2, fallback);
}

/**
 * Format a spread value (1 decimal place + "p" suffix).
 * E.g. 23.4 → "23.4p", null → "--"
 */
export function safeSpread(v: unknown, fallback = "--"): string {
  return isFiniteNum(v) ? `${v.toFixed(1)}p` : fallback;
}

/**
 * Format a USD currency value.
 * E.g. 1234.56 → "$1,234.56", null → "--"
 */
export function safeUSD(
  v: unknown,
  showSign = false,
  fallback = "--",
): string {
  if (!isFiniteNum(v)) return fallback;
  const fmt = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
  }).format(Math.abs(v));
  if (showSign && v > 0) return "+" + fmt;
  if (v < 0) return "-" + fmt;
  return fmt;
}

/**
 * Clamp v between [min, max]. Returns min if v is not finite.
 */
export function safeClamp(v: unknown, min = 0, max = 100): number {
  if (!isFiniteNum(v)) return min;
  return Math.min(max, Math.max(min, v));
}

/**
 * Multiply two potentially-unsafe numbers. Returns fallback if either is non-finite.
 */
export function safeMul(
  a: unknown,
  b: unknown,
  decimals = 2,
  fallback = "--",
): string {
  if (!isFiniteNum(a) || !isFiniteNum(b)) return fallback;
  return (a * b).toFixed(decimals);
}
