import { NextRequest, NextResponse } from "next/server";
import { backendFetch, sameOrigin } from "@/lib/backend";
import { createBrowserSession } from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return NextResponse.json({ detail: "Origin denied" }, { status: 403 });
  const payload = await request.text();
  if (payload.length > 12_000) return NextResponse.json({ detail: "Request too large" }, { status: 413 });
  try {
    const response = await backendFetch("/auth/supabase", { method: "POST", body: payload,
      headers: { "content-type": "application/json" } });
    const data = await response.json();
    if (!response.ok) return NextResponse.json(data, { status: response.status });
    await createBrowserSession(data.user.id, data.token, data.expires_at);
    // account_secured is true once, after a first verified sign-in secured an account whose email was never confirmed.
    return NextResponse.json({ user: data.user, account_secured: data.account_secured === true });
  } catch {
    return NextResponse.json({ detail: "Supabase sign-in is unavailable" }, { status: 502 });
  }
}
