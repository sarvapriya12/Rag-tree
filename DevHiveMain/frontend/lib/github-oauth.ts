/**
 * Send the browser to GitHub. "login" signs in or signs up (asks only for your identity and a verified
 * email); "connect" is for signed-in people and asks for repository access.
 */
export async function startGitHubOAuth(purpose: "login" | "connect") {
  const response = await fetch("/api/github/authorize", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ purpose }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || !result.url) throw new Error(result.error || "GitHub authorization failed");
  window.location.assign(result.url);
}
