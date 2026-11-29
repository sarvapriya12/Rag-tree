/** `?branch=main&path=a%2Fb` from a plain object; empty values are left out. */
export function qs(params: Record<string, string | number | undefined | null>): string {
  const pairs = Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== "");
  return pairs.length ? "?" + pairs.map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`).join("&") : "";
}

/** A Date from a server timestamp. The database can hand back UTC times with no zone ("2026-11-08T10:00:00"),
 *  which the browser would read as local time; treat a missing zone as UTC. */
export function asDate(value: string): Date {
  return new Date(/(Z|[+-]\d\d:?\d\d)$/.test(value) ? value : `${value}Z`);
}

export function shortSha(sha: string) { return sha.slice(0, 9); }
export function readableDate(value?: string | null) { return value ? asDate(value).toLocaleDateString() : "—"; }
