// Calendar weeks in the reader's own time zone, Sunday to Saturday.

export function weekStart(day: Date): Date {
  return new Date(day.getFullYear(), day.getMonth(), day.getDate() - day.getDay());
}

/** Date arithmetic by calendar day, so weeks with a clock change still have seven days. */
export function addDays(day: Date, n: number): Date {
  return new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);
}

export function sameDay(a: Date, b: Date): boolean {
  return a.toDateString() === b.toDateString();
}

/** The value a datetime-local field needs, in local time. */
export function toLocalInput(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
