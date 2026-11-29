import { NextResponse } from "next/server";
import { backendFetch } from "@/lib/backend";

// Public: tells the login page which sign-in providers the server has configured.
export async function GET() {
  try {
    const response = await backendFetch("/auth/providers");
    const data = await response.json();
    return NextResponse.json({ github: Boolean(data.github), google: Boolean(data.google) },
      { headers: { "cache-control": "no-store" } });
  } catch {
    return NextResponse.json({ github: false, google: false }, { status: 502 });
  }
}
