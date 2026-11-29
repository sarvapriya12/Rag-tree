/** A failed request. `status` is the HTTP status; `reason` is the stable word some routes add (explain runs: why a run
 *  could not start), or null. `message` is the sentence to show. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly reason: string | null = null) { super(message); }
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  const payload = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map(item => item.msg ?? "Invalid input").join(", ") :
      `Request failed (${response.status})`;
    throw new ApiError(message, response.status, typeof payload?.reason === "string" ? payload.reason : null);
  }
  return payload as T;
}
