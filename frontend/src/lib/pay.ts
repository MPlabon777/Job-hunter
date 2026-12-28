// Pay arithmetic for the calculators. All figures are before tax.

export type Period = "hour" | "day" | "week" | "two_weeks" | "month" | "year";
export const PERIODS: [Period, string][] = [
  ["hour", "Hour"], ["day", "Day"], ["week", "Week"], ["two_weeks", "Two weeks"],
  ["month", "Month"], ["year", "Year"],
];
const WEEKS = 52;

/** The same pay over every period, for a week of `hours` hours over `days` days. */
export function convertPay(amount: number, per: Period, hours = 40, days = 5): Record<Period, number> {
  const perYear: Record<Period, number> = {
    hour: hours * WEEKS, day: days * WEEKS, week: WEEKS, two_weeks: WEEKS / 2, month: 12, year: 1,
  };
  const year = amount * perYear[per];
  return Object.fromEntries(PERIODS.map(([p]) => [p, year / perYear[p]])) as Record<Period, number>;
}

/** New yearly pay after a raise given as a percentage, an amount or the new pay itself. */
export function raise(current: number, value: number, by: "percent" | "amount" | "new"): { pay: number; change: number; percent: number } {
  const pay = by === "percent" ? current * (1 + value / 100) : by === "amount" ? current + value : value;
  return { pay, change: pay - current, percent: current > 0 ? ((pay - current) / current) * 100 : 0 };
}

export interface Shift { start: string; end: string; breakMinutes: number }

/** Hours worked in one shift. An end before the start means it ran past midnight. */
export function shiftHours({ start, end, breakMinutes }: Shift): number {
  if (!start || !end) return 0;
  const minutes = (t: string) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
  let worked = minutes(end) - minutes(start);
  if (worked < 0) worked += 24 * 60;
  return Math.max(0, worked - breakMinutes) / 60;
}

/** Regular and overtime pay for a week, with overtime after `limit` hours. */
export function weekPay(hours: number, rate: number, limit = 40, multiplier = 1.5) {
  const overtime = Math.max(0, hours - limit);
  const regular = hours - overtime;
  return { regular, overtime, pay: regular * rate + overtime * rate * multiplier };
}

export function money(value: number, digits = 0): string {
  return Number.isFinite(value)
    ? value.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: digits, maximumFractionDigits: digits })
    : "–";
}
