import base64
import binascii
import io
import re
import tarfile
import time
from urllib.parse import quote
import httpx
from fastapi import HTTPException


SLUG = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
# GitHub usernames: letters, digits and single hyphens, up to 39 characters, not starting or ending with a hyphen.
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


def validate_repo_slug(owner: str, name: str) -> None:
    if not SLUG.fullmatch(owner) or not SLUG.fullmatch(name) or owner in {".", ".."} or name in {".", ".."}:
        raise HTTPException(422, "Invalid GitHub repository identifier")


def exchange_code(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> dict:
    """Redeem an OAuth code (with its PKCE verifier) for an access token and the scopes it carries."""
    try:
        response = httpx.post("https://github.com/login/oauth/access_token", timeout=15, json={
            "client_id": client_id, "client_secret": client_secret, "code": code,
            "redirect_uri": redirect_uri, "code_verifier": verifier},
            headers={"Accept": "application/json", "User-Agent": "DevHive"})
        payload = response.json()
    except httpx.RequestError as exc:
        raise HTTPException(502, "GitHub could not be reached") from exc
    except ValueError as exc:
        raise HTTPException(502, "Invalid GitHub response") from exc
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if response.status_code != 200 or not token or payload.get("error"):
        raise HTTPException(401, "GitHub authorization failed or expired; try again")
    return {"token": token, "scopes": {scope.strip() for scope in str(payload.get("scope", "")).split(",") if scope.strip()}}


def revoke_grant(client_id: str, client_secret: str, token: str) -> bool:
    """Delete DevHive's authorization at GitHub, which invalidates every token it holds for this person."""
    try:
        response = httpx.request("DELETE", f"https://api.github.com/applications/{client_id}/grant", timeout=15,
                                 auth=(client_id, client_secret), json={"access_token": token},
                                 headers={"Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "DevHive"})
    except httpx.RequestError:
        return False
    # 404 means the person already removed the grant at GitHub: the goal is met either way.
    return response.status_code in {204, 404}


def _reset_hint(reset: str | None) -> str:
    """' (resets at 14:32 UTC)' from GitHub's X-RateLimit-Reset header, or nothing."""
    try:
        return time.strftime(" (resets at %H:%M UTC)", time.gmtime(int(reset or "")))
    except (ValueError, OverflowError, OSError):
        return ""


class GitHubClient:
    def __init__(self, token: str | None):
        self.token = token

    def get(self, path: str, params: dict | None = None):
        try:
            with httpx.Client(timeout=15, base_url="https://api.github.com", follow_redirects=False) as client:
                response = client.get(path, params=params, headers={
                    **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "DevHive",
                })
            if response.status_code in {401, 403, 429}:
                # 502 on purpose: routes fall back to the synced snapshot on 502/503 only.
                if response.headers.get("x-ratelimit-remaining") == "0":
                    raise HTTPException(502, "GitHub rate limit reached" + _reset_hint(response.headers.get("x-ratelimit-reset")))
                raise HTTPException(502, "GitHub token denied or rate limit reached" if self.token else
                                    "Public GitHub rate limit reached; connect GitHub in Settings")
            if response.status_code == 404:
                raise HTTPException(404, "GitHub resource not found")
            if response.status_code >= 400:
                raise HTTPException(502, f"GitHub returned HTTP {response.status_code}")
            return response.json()
        except httpx.RequestError as exc:
            raise HTTPException(502, "GitHub request failed") from exc
        except ValueError as exc:
            raise HTTPException(502, "Invalid GitHub response") from exc

    def identity(self):
        return self.get("/user")

    def user(self, login: str):
        """A public GitHub account by username: its stable numeric id, display name and avatar."""
        if not LOGIN.fullmatch(login):
            raise HTTPException(422, "Enter a valid GitHub username")
        return self.get(f"/users/{login}")

    def collaborators(self, owner: str, name: str):
        """People with access to a repository (needs push access to list; otherwise GitHub says 403/404)."""
        if not SLUG.fullmatch(owner) or not SLUG.fullmatch(name):
            raise HTTPException(422, "Invalid repository")
        rows = self.get(f"/repos/{owner}/{name}/collaborators", {"per_page": 100})
        return rows if isinstance(rows, list) else []

    def emails(self):
        """The account's addresses with their verified flag (needs the user:email scope)."""
        rows = self.get("/user/emails")
        return rows if isinstance(rows, list) else []

    def my_repositories(self):
        rows = []
        for page in range(1, 6):
            batch = self.get("/user/repos", {"visibility": "all",
                "affiliation": "owner,collaborator,organization_member", "per_page": 100, "page": page})
            rows.extend(batch)
            if len(batch) < 100:
                break
        return [{"owner": r["owner"]["login"], "name": r["name"],
                 "full_name": r["full_name"], "private": r["private"],
                 "html_url": r["html_url"], "can_push": bool(r.get("permissions", {}).get("push"))}
                for r in rows]

    def repository(self, owner: str, name: str):
        validate_repo_slug(owner, name)
        return self.get(f"/repos/{quote(owner)}/{quote(name)}")

    def branches(self, owner: str, name: str):
        validate_repo_slug(owner, name)
        rows = []
        for page in range(1, 6):
            batch = self.get(f"/repos/{quote(owner)}/{quote(name)}/branches", {"per_page": 100, "page": page})
            rows.extend(batch)
            if len(batch) < 100:
                break
        return rows

    def tree(self, owner: str, name: str, sha: str):
        validate_repo_slug(owner, name)
        if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            raise HTTPException(422, "Invalid tree SHA")
        return self.get(f"/repos/{quote(owner)}/{quote(name)}/git/trees/{sha}", {"recursive": "1"})

    def pull_requests(self, owner: str, name: str):
        validate_repo_slug(owner, name)
        return self.get(f"/repos/{quote(owner)}/{quote(name)}/pulls", {"state": "open", "per_page": 100})

    def commits(self, owner: str, name: str, branch: str, limit: int):
        validate_repo_slug(owner, name)
        rows: list = []
        page = 1
        while len(rows) < limit and page <= 5:
            # Keep per_page fixed: GitHub pages are offsets of that size.
            batch = self.get(f"/repos/{quote(owner)}/{quote(name)}/commits",
                             {"sha": branch, "per_page": 100 if limit > 30 else limit, "page": page})
            rows.extend(batch)
            if len(batch) < (100 if limit > 30 else limit):
                break
            page += 1
        return rows[:limit]

    def archive(self, owner: str, name: str, sha: str, max_bytes: int = 60_000_000,
                max_file_bytes: int = 200_000) -> dict[str, str]:
        """Download one commit as a tarball and return its UTF-8 text files by path.

        One request replaces a /contents call per file. The redirect is followed
        manually and only to GitHub's codeload host.
        """
        validate_repo_slug(owner, name)
        if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            raise HTTPException(422, "Invalid commit SHA")
        headers = {**({"Authorization": f"Bearer {self.token}"} if self.token else {}),
                   "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "DevHive"}
        try:
            with httpx.Client(timeout=60, follow_redirects=False) as client:
                response = client.get(f"https://api.github.com/repos/{quote(owner)}/{quote(name)}/tarball/{sha}",
                                      headers=headers)
                if response.status_code == 302:
                    target = httpx.URL(response.headers.get("location", ""))
                    if target.scheme != "https" or target.host != "codeload.github.com":
                        raise HTTPException(502, "GitHub archive redirect rejected")
                    # The signed codeload URL needs no credentials.
                    buffer = bytearray()
                    with client.stream("GET", str(target), headers={"User-Agent": "DevHive"}) as stream:
                        if stream.status_code != 200:
                            raise HTTPException(502, f"GitHub archive returned HTTP {stream.status_code}")
                        for chunk in stream.iter_bytes():
                            buffer.extend(chunk)
                            if len(buffer) > max_bytes:
                                raise HTTPException(413, "Repository archive is too large to index")
                    data = bytes(buffer)
                elif response.status_code in {401, 403}:
                    raise HTTPException(502, "GitHub token denied or rate limit reached")
                elif response.status_code == 404:
                    raise HTTPException(404, "GitHub resource not found")
                else:
                    raise HTTPException(502, f"GitHub returned HTTP {response.status_code}")
        except httpx.RequestError as exc:
            raise HTTPException(502, "GitHub request failed") from exc
        files: dict[str, str] = {}
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                for member in archive:
                    if not member.isfile() or member.size > max_file_bytes:
                        continue
                    parts = member.name.split("/")[1:]
                    if not parts or any(p in {"", ".", ".."} for p in parts) or member.name.startswith("/"):
                        continue
                    handle = archive.extractfile(member)
                    if handle is None:
                        continue
                    raw = handle.read(max_file_bytes + 1)
                    if b"\x00" in raw[:4096]:
                        continue
                    try:
                        files["/".join(parts)] = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        # Older sources are often Latin-1/CP1252 (author names in headers).
                        files["/".join(parts)] = raw.decode("cp1252", errors="replace")
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise HTTPException(502, "GitHub archive could not be read") from exc
        return files

    def commit(self, owner: str, name: str, sha: str):
        validate_repo_slug(owner, name)
        if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            raise HTTPException(422, "Invalid commit SHA")
        return self.get(f"/repos/{quote(owner)}/{quote(name)}/commits/{sha}")

    def compare(self, owner: str, name: str, base: str, head: str):
        validate_repo_slug(owner, name)
        if not re.fullmatch(r"[0-9a-fA-F]{40}", base):
            raise HTTPException(422, "Invalid commit SHA")
        return self.get(f"/repos/{quote(owner)}/{quote(name)}/compare/{base}...{quote(head, safe='')}")

    def file(self, owner: str, name: str, branch: str, path: str):
        validate_repo_slug(owner, name)
        if not path or len(path) > 500 or "\\" in path or any(p in {"", ".", ".."} for p in path.split("/")):
            raise HTTPException(422, "Invalid path")
        row = self.get(f"/repos/{quote(owner)}/{quote(name)}/contents/{quote(path, safe='/')}", {"ref": branch})
        if not isinstance(row, dict) or row.get("type") != "file" or row.get("encoding") != "base64":
            raise HTTPException(422, "Only small text files can be previewed")
        if row.get("size", 0) > 100_000:
            raise HTTPException(413, "File preview limit is 100 KB")
        try:
            data = base64.b64decode(row["content"]).decode("utf-8")
        except (KeyError, ValueError, UnicodeError, binascii.Error) as exc:
            raise HTTPException(422, "File is not UTF-8 text") from exc
        if len(data.encode()) > 100_000:
            raise HTTPException(413, "File preview limit is 100 KB")
        return {"path": path, "branch": branch, "content": data, "sha": row.get("sha"),
                "github_url": row.get("html_url")}
