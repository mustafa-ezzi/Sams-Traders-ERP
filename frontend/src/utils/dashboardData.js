/** Formatting and multi-company merging helpers for the dashboard. */

const toNumber = (value) => Number(value || 0);

export const money = (value) =>
  new Intl.NumberFormat("en-PK", {
    style: "currency",
    currency: "PKR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
  }).format(toNumber(value));

/** e.g. 4730000 -> "Rs 4.73M", -210000 -> "-Rs 210K" */
export const moneyShort = (value) => {
  const n = toNumber(value);
  const abs = Math.abs(n);
  const sign = n < 0 ? "-" : "";
  const trim = (scaled, digits) => String(Number(scaled.toFixed(digits)));
  if (abs >= 1_000_000_000) return `${sign}Rs ${trim(abs / 1_000_000_000, 2)}B`;
  if (abs >= 999_500) return `${sign}Rs ${trim(abs / 1_000_000, 2)}M`;
  if (abs >= 1_000) return `${sign}Rs ${trim(abs / 1_000, 0)}K`;
  return `${sign}Rs ${trim(abs, 0)}`;
};

export const count = (value) =>
  new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(
    toNumber(value),
  );

/** Share of a whole as 0-100; safe when the whole is zero. */
export const percentOf = (part, whole) => {
  const total = toNumber(whole);
  return total ? (toNumber(part) / total) * 100 : 0;
};

/** ISO date (YYYY-MM-DD) -> "2 Jan 2027", without timezone drift. */
export const formatDay = (iso, options = {}) => {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year || !month || !day) return iso || "";
  return new Date(year, month - 1, day).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    ...options,
  });
};

/** "SALES_BANK_RECEIPT" -> "Sales bank receipt" */
export const humanize = (value) => {
  const text = String(value || "").replaceAll("_", " ").trim().toLowerCase();
  return text ? text[0].toUpperCase() + text.slice(1) : "";
};

const TREND_KEYS = ["sales", "purchases", "profit", "receipts", "payments"];

/** Recharts needs numbers; the API sends decimal strings. */
export const toChartRows = (trends = []) =>
  trends.map((row) => ({
    month: row.month,
    label: String(row.month || "").split(" ")[0],
    ...Object.fromEntries(TREND_KEYS.map((key) => [key, toNumber(row[key])])),
  }));

/* ─── merging several companies into one view ───────────────── */
const addNum = (a, b) => (toNumber(a) + toNumber(b)).toFixed(4);

const sumFields = (a = {}, b = {}) =>
  Object.fromEntries(
    [...new Set([...Object.keys(a), ...Object.keys(b)])].map((key) => [
      key,
      addNum(a[key], b[key]),
    ]),
  );

/** The API returns the same months, oldest first, so that order is kept. */
const mergeMonthlyTrends = (a = [], b = []) => {
  const rows = new Map(a.map((row) => [row.month, { ...row }]));
  for (const row of b) {
    const existing = rows.get(row.month);
    if (!existing) {
      rows.set(row.month, { ...row });
      continue;
    }
    for (const key of TREND_KEYS) existing[key] = addNum(existing[key], row[key]);
  }
  return [...rows.values()];
};

const RECENT_LIMIT = 8;

const mergeActivity = (a = [], b = []) =>
  [...a, ...b]
    .sort((x, y) => String(y.date).localeCompare(String(x.date)))
    .slice(0, RECENT_LIMIT);

/**
 * Record counts and top customers/suppliers stay those of the first company:
 * shared records would be counted twice, and each company only reports its top 5.
 */
export const mergeDashboards = (a, b) => ({
  ...a,
  recent_activity: mergeActivity(a.recent_activity, b.recent_activity),
  kpis: sumFields(a.kpis, b.kpis),
  monthly_trends: mergeMonthlyTrends(a.monthly_trends, b.monthly_trends),
  stock_mix: sumFields(a.stock_mix, b.stock_mix),
  journal_health: sumFields(a.journal_health, b.journal_health),
});
