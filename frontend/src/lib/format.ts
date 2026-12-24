// One way to write dates and internal codes, so every screen reads the same.

// The server stores UTC, and some of its timestamps arrive without saying so.
export function parseTime(value: string): Date {
  return new Date(/T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(value) ? `${value}Z` : value);
}

const day = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short" });
const dayYear = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric" });
const clock = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit" });

export function formatDay(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return "—";
  const date = parseTime(value);
  if (Number.isNaN(date.getTime())) return "—";
  return (date.getFullYear() === now.getFullYear() ? day : dayYear).format(date);
}

export function formatDayTime(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return "—";
  const date = parseTime(value);
  if (Number.isNaN(date.getTime())) return "—";
  const when = date.toDateString() === now.toDateString() ? "Today" : formatDay(value, now);
  return `${when}, ${clock.format(date)}`;
}

// "ready_to_apply" reads as "Ready to apply".
export const sentence = (value: string): string => value.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
