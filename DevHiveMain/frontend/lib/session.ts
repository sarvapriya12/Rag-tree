import "server-only";
import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import { cookies } from "next/headers";

// The browser session is one sealed cookie, with no database behind it. The cookie holds the backend token, the user
// id and the expiry, encrypted and authenticated with AES-256-GCM under NEXT_SESSION_SECRET, so the browser can neither
// read nor change it: an edited, cut short or wrongly keyed value fails to open and counts as signed out. The cookie
// lives exactly as long as the backend token (the expiry is also inside the sealed text, so it cannot be stretched).
// Signing out deletes the cookie and the backend token (app/api/session/logout/route.ts calls the backend first).
// Cookies from the old database version were a random id, which does not open, so those people sign in once more.
const COOKIE_NAME = "devhive_session";

function encryptionKey(): Buffer {
  const secret = process.env.NEXT_SESSION_SECRET ?? "";
  if (secret.length < 32) throw new Error("NEXT_SESSION_SECRET must be at least 32 characters");
  return createHash("sha256").update(secret).digest();
}

function encrypt(value: string): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", encryptionKey(), iv);
  const data = Buffer.concat([cipher.update(value, "utf8"), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), data]).toString("base64url");
}

function decrypt(value: string): string {
  const bytes = Buffer.from(value, "base64url");
  if (bytes.length < 29) throw new Error("Sealed value is too short");  // needs 12 (iv) + 16 (tag) + at least one byte
  const decipher = createDecipheriv("aes-256-gcm", encryptionKey(), bytes.subarray(0, 12), { authTagLength: 16 });
  decipher.setAuthTag(bytes.subarray(12, 28));
  return Buffer.concat([decipher.update(bytes.subarray(28)), decipher.final()]).toString("utf8");
}

// A missing or short secret is a setup mistake, not a bad cookie: say so in the server log instead of signing everyone out quietly.
function checkSecret() {
  try {
    encryptionKey();
  } catch (error) {
    console.error(`[devhive] ${(error as Error).message}`);
    throw error;
  }
}

export async function createBrowserSession(backendUserId: string, token: string, expiresAt: string) {
  checkSecret();
  const expiry = new Date(expiresAt);
  if (Number.isNaN(expiry.getTime())) throw new Error("The backend sent a session expiry that is not a date");
  const sealed = encrypt(JSON.stringify({ u: backendUserId, t: token, e: expiresAt }));
  (await cookies()).set(COOKIE_NAME, sealed, {
    httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production",
    path: "/", expires: expiry,
  });
}

export async function getBrowserSession() {
  const value = (await cookies()).get(COOKIE_NAME)?.value;
  if (!value) return null;
  checkSecret();
  try {
    const data = JSON.parse(decrypt(value));
    if (typeof data?.u !== "string" || typeof data?.t !== "string" || typeof data?.e !== "string") return null;
    const expiry = new Date(data.e);
    if (Number.isNaN(expiry.getTime()) || expiry <= new Date()) return null;
    return { backendUserId: data.u, token: data.t };
  } catch {
    return null;
  }
}

export async function clearBrowserSession() {
  (await cookies()).delete(COOKIE_NAME);
}
