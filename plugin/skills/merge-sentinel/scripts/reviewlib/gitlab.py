"""GitLab REST transport. Credentials go only to a host the user configured.

Two transports share get/post/put: `glab`, which holds its own login, and plain
REST with a token read from an environment variable. The host never comes from
content under review.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
HOST = re.compile(r"^(\[::1\]|[A-Za-z0-9.-]+)(:\d{1,5})?$")


class TransportError(Exception):
    """A request failed. `sent` is True when the server may have acted on it."""

    def __init__(self, message: str, status: int = 0, sent: bool = False) -> None:
        super().__init__(message)
        self.status, self.sent = status, sent


def _netloc(value: str) -> str:
    value = value.strip()
    if "//" not in value:
        value = "//" + value
    return urllib.parse.urlsplit(value).netloc.rsplit("@", 1)[-1].lower()


def _origin(cwd: str) -> str:
    try:
        return subprocess.run(["git", "-C", cwd, "remote", "get-url", "origin"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _host_of_url(url: str) -> str:
    if not url:
        return ""
    if "://" not in url and ":" in url:  # git@host:group/project.git
        return url.split("@")[-1].split(":")[0].lower()
    return _netloc(url).split(":")[0] if url.startswith("ssh:") else _netloc(url)


def _configured(env: dict[str, str], cwd: str) -> list[tuple[str, bool]]:
    """(host, plain HTTP) pairs the user's own setup names, in precedence order."""
    values = [env[name] for name in ("MERGE_SENTINEL_GITLAB_HOST", "GITLAB_HOST") if env.get(name)]
    pairs = [(_netloc(v), v.strip().lower().startswith("http://")) for v in values]
    url = "" if pairs else _origin(cwd)  # the folder may be the change under review
    if _host_of_url(url):
        pairs.append((_host_of_url(url), url.lower().startswith("http://")))
    return pairs


def resolve_host(requested: str | None, env: dict[str, str] | None = None, cwd: str = ".") -> str:
    env = os.environ if env is None else env
    allowed = [host for host, _ in _configured(env, cwd)]
    host = _netloc(requested) if requested else (allowed[0] if allowed else "")
    if not host:
        raise TransportError("no GitLab host: pass --host and set MERGE_SENTINEL_GITLAB_HOST to it")
    if host not in allowed:
        raise TransportError(
            f"refusing host {host}: it is not in MERGE_SENTINEL_GITLAB_HOST, GITLAB_HOST or the origin remote")
    if not HOST.match(host):
        raise TransportError("invalid host")
    return host


def uses_plain_http(host: str, env: dict[str, str], cwd: str = ".") -> bool:
    """True only for a loopback host, or when the user's setup names it with http://."""
    return host.rsplit(":", 1)[0] in LOCAL_HOSTS or any(h == host and plain for h, plain in _configured(env, cwd))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect would carry the token elsewhere
        return None


class Transport:
    next_page: str | None = None  # what the last answer said: a number, "" on the last page, None if nothing

    def get_json(self, path: str, params: dict[str, object] | None = None):
        try:
            return json.loads(self.request("GET", path, params).decode("utf-8"))
        except ValueError:  # a sign-in or proxy page instead of the answer
            raise TransportError(f"GET {path}: the answer is not JSON")

    def get_bytes(self, path: str, params: dict[str, object] | None = None) -> bytes:
        return self.request("GET", path, params)

    def pages(self, path: str, params: dict[str, object] | None = None) -> list:
        """Every page. Some servers fail on large pages, so a server error retries with small ones."""
        for size in (100, 20):
            items: list = []
            try:
                for page in range(1, 1001):
                    batch = self.get_json(path, dict(params or {}, page=page, per_page=size))
                    if not isinstance(batch, list):
                        raise TransportError(f"{path}: expected a list")
                    items.extend(batch)
                    # The server may send fewer than asked for on every page, so its own word goes first.
                    if len(batch) < size if self.next_page is None else not self.next_page:
                        return items
            except TransportError as error:
                if error.status < 500 or size == 20:
                    raise
                continue
            break
        raise TransportError(f"{path}: more than 1000 pages")

    def send(self, method: str, path: str, body: dict[str, object] | None = None):
        data = self.request(method, path, None, body)
        return json.loads(data.decode("utf-8")) if data else {}


class RestTransport(Transport):
    def __init__(self, host: str, token: str, plain_http: bool = False) -> None:
        scheme = "http" if plain_http else "https"
        self.base, self._token, self.host = f"{scheme}://{host}/api/v4/", token, host
        self._open = urllib.request.build_opener(_NoRedirect).open

    def request(self, method, path, params=None, body=None) -> bytes:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"PRIVATE-TOKEN": self._token, "User-Agent": "merge-sentinel"}
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode("utf-8"), "application/json"
        self.next_page = None
        try:
            with self._open(urllib.request.Request(url, data=data, headers=headers, method=method),
                            timeout=60) as response:
                data = response.read()
                self.next_page = response.headers.get("X-Next-Page")
                return data
        except urllib.error.HTTPError as error:
            raise TransportError(f"{method} {path}: HTTP {error.code}", error.code, error.code >= 500)
        except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
            raise TransportError(f"{method} {path}: {getattr(error, 'reason', error)}", 0, method != "GET")


class GlabTransport(Transport):
    def __init__(self, host: str) -> None:
        self.host = host

    def request(self, method, path, params=None, body=None) -> bytes:
        if params:
            path += "?" + urllib.parse.urlencode(params)
        command = ["glab", "api", "--hostname", self.host, "--method", method, path]
        data = None
        if body is not None:
            command += ["--header", "Content-Type: application/json", "--input", "-"]
            data = json.dumps(body).encode("utf-8")
        try:
            done = subprocess.run(command, input=data, capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as error:
            raise TransportError(f"glab: {error}", 0, method != "GET")
        if done.returncode:
            text = done.stderr.decode("utf-8", "replace")
            found = re.search(r"\bHTTP (\d{3})\b|: (\d{3}) \{", text)
            status = int(found.group(1) or found.group(2)) if found else 0
            raise TransportError(f"{method} {path}: glab failed ({status or 'no status'})", status,
                                 method != "GET" and (not status or status >= 500))
        return done.stdout


def connect(host: str | None = None, token_env: str | None = None, use_glab: bool = False,
            env: dict[str, str] | None = None) -> Transport:
    env = os.environ if env is None else env
    name_of_host = resolve_host(host, env)
    if use_glab:
        return GlabTransport(name_of_host)
    names = [token_env] if token_env else ["MERGE_SENTINEL_GITLAB_TOKEN", "GITLAB_TOKEN"]
    for name in names:
        if "GITLAB" not in name.upper():
            raise TransportError("--token-env must name a GitLab token variable")
        if env.get(name):
            plain = uses_plain_http(name_of_host, env)
            if plain and name_of_host.rsplit(":", 1)[0] not in LOCAL_HOSTS:
                sys.stderr.write(f"warning: {name_of_host} uses http; the token is sent unencrypted\n")
            return RestTransport(name_of_host, env[name], plain)
    raise TransportError(f"no token in {' or '.join(names)}; pass --token-env NAME or --glab")
