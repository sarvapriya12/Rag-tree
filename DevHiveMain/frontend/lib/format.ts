import { asDate } from "@/lib/query";

export function message(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

/** "just now", "12 min ago", "5 hours ago", or the local date once it is older than two days. Null when there is no time. */
export function ago(value: string | null | undefined): string | null {
  if (!value) return null;
  const minutes = Math.max(0, Math.round((Date.now() - asDate(value).getTime()) / 60000));
  if (minutes < 2) return "just now";
  if (minutes < 90) return `${minutes} min ago`;
  if (minutes < 2880) return `${Math.round(minutes / 60)} hours ago`;
  return asDate(value).toLocaleDateString();
}

export function shortDate(value: string | null | undefined): string {
  return value ? asDate(value).toLocaleDateString() : "—";
}

/** "1 file", "3 files", "1,212 files". */
export function count(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}
