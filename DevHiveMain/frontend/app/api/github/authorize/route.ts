import { createHash, randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { backendFetch, publicOrigin, sameOrigin } from "@/lib/backend";
import { getBrowserSession } from "@/lib/session";

// "login" signs in or signs up with GitHub and asks for the minimum: who you are and a verified email.
// "connect" (signed in) additionally asks for repository access.
const SCOPES = { login: "read:user user:email", connect: "repo" } as const;
type Purpose = keyof typeof SCOPES;

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return NextResponse.json({ error: "Invalid origin" }, { status: 403 });
  const body = await request.json().catch(() => ({}));
  const purpose: Purpose = body?.purpose === "connect" ? "connect" : "login";
  const session = await getBrowserSession();
  if (purpose === "connect" && !session) return NextResponse.json({ error: "Sign in first" }, { status: 401 });

  const providers = await backendFetch("/auth/providers").then(r => r.json()).catch(() => null);
  const clientId: string | undefined = providers?.github_client_id ?? undefined;
  if (!clientId) return NextResponse.json({ error: "GitHub sign-in is not configured on this server" }, { status: 503 });
  const redirect = process.env.GITHUB_OAUTH_REDIRECT_URL || `${publicOrigin(request)}/api/github/callback`;
  const callback = new URL(redirect);
  if (callback.origin !== publicOrigin(request) || callback.pathname !== "/api/github/callback") {
    return NextResponse.json({ error: "GitHub callback URL does not match this site" }, { status: 503 });
  }

  const state = randomBytes(32).toString("base64url");
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const url = new URL("https://github.com/login/oauth/authorize");
  url.search = new URLSearchParams({ client_id: clientId, redirect_uri: redirect, scope: SCOPES[purpose], state,
    code_challenge: challenge, code_challenge_method: "S256" }).toString();
  const response = NextResponse.json({ url: url.toString() });
  const cookie = { httpOnly: true, sameSite: "lax" as const, secure: process.env.NODE_ENV === "production",
    path: "/api/github", maxAge: 600 };
  response.cookies.set("devhive_github_state", state, cookie);
  response.cookies.set("devhive_github_verifier", verifier, cookie);
  response.cookies.set("devhive_github_purpose", purpose, cookie);
  if (session) response.cookies.set("devhive_github_user", session.backendUserId, cookie);
  return response;
}
