from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .downloader import DownloadError, hash_file
from .downloader import download as http_download

DEFAULT_NAMESPACE = "genealogy-toolkit"


@dataclass(frozen=True)
class BrowserPage:
    session: str
    profile_path: Path
    url: str
    snapshot: str


@dataclass(frozen=True)
class BrowserDownload:
    session: str
    path: Path
    page_url: str
    media_type: str | None
    sha256: str
    size_bytes: int
    fetched_at: str


def safe_session_name(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "-", value).strip(".-")
    if not cleaned:
        raise ValueError("Browser session name has no safe characters")
    return cleaned[:80]


class BrowserClient:
    def __init__(
        self,
        session: str,
        root: str | Path,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        executable: str | None = None,
        allowed_domains: str | None = None,
    ) -> None:
        self.executable = executable or shutil.which("agent-browser")
        if not self.executable:
            raise RuntimeError(
                "agent-browser is not installed; install it before browser automation"
            )
        self.session = safe_session_name(session)
        self.namespace = safe_session_name(namespace)
        self.root = Path(root).resolve()
        self.profile_path = self.root / "profiles" / self.session
        self.download_path = self.root / "downloads" / self.session
        self.state_path = self.root / "states" / f"{self.session}.json"
        self.allowed_domains = allowed_domains
        for directory in [
            self.root,
            self.profile_path,
            self.download_path,
            self.state_path.parent,
        ]:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)

    def _command(
        self,
        arguments: list[str],
        *,
        headed: bool = False,
        state_path: str | Path | None = None,
    ) -> list[str]:
        command = [
            self.executable,
            "--session",
            self.session,
            "--namespace",
            self.namespace,
            "--profile",
            str(self.profile_path),
            "--download-path",
            str(self.download_path),
        ]
        if self.allowed_domains:
            command.extend(["--allowed-domains", self.allowed_domains])
        if headed:
            command.append("--headed")
        if state_path:
            state = Path(state_path).resolve()
            if not state.exists():
                raise FileNotFoundError(state)
            command.extend(["--state", str(state)])
        command.extend(arguments)
        return command

    def run(
        self,
        arguments: list[str],
        *,
        headed: bool = False,
        state_path: str | Path | None = None,
        timeout: int = 120,
    ) -> str:
        result = subprocess.run(
            self._command(arguments, headed=headed, state_path=state_path),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(
                f"agent-browser failed for session {self.session}: {detail}"
            )
        return result.stdout.strip()

    def open(
        self,
        url: str,
        *,
        headed: bool = False,
        state_path: str | Path | None = None,
        snapshot: bool = True,
    ) -> BrowserPage:
        self.run(["open", url], headed=headed, state_path=state_path)
        current_url = self.current_url()
        tree = self.snapshot() if snapshot else ""
        return BrowserPage(
            session=self.session,
            profile_path=self.profile_path,
            url=current_url,
            snapshot=tree,
        )

    def current_url(self) -> str:
        return self.run(["get", "url"])

    def snapshot(self, *, interactive: bool = True, compact: bool = True) -> str:
        arguments = ["snapshot"]
        if interactive:
            arguments.append("-i")
        if compact:
            arguments.append("-c")
        return self.run(arguments)

    def save_state(self, destination: str | Path | None = None) -> Path:
        target = Path(destination).resolve() if destination else self.state_path
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(target.parent, 0o700)
        self.run(["state", "save", str(target)])
        if not target.exists():
            raise RuntimeError(f"agent-browser did not create state file: {target}")
        os.chmod(target, 0o600)
        return target

    def import_cookies(
        self, cookie_file: str | Path, *, domain: str | None = None
    ) -> None:
        source = Path(cookie_file).resolve()
        if not source.exists():
            raise FileNotFoundError(source)
        arguments = ["cookies", "set", "--curl", str(source)]
        if domain:
            arguments.extend(["--domain", domain])
        self.run(arguments)

    def request_headers(self, url: str) -> dict[str, str]:
        raw = self.run(["--json", "cookies", "get"])
        try:
            payload = json.loads(raw)
            cookies = payload["data"]["cookies"]
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise RuntimeError("Cannot parse cookies from agent-browser") from error
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        request_path = parsed.path or "/"
        pairs: list[str] = []
        for cookie in cookies:
            domain = str(cookie.get("domain", "")).lower().lstrip(".")
            path = str(cookie.get("path", "/"))
            if not domain or not (
                hostname == domain or hostname.endswith(f".{domain}")
            ):
                continue
            if not request_path.startswith(path):
                continue
            if cookie.get("secure") and parsed.scheme != "https":
                continue
            pairs.append(f"{cookie['name']}={cookie['value']}")
        headers = {"Referer": self.current_url()}
        if pairs:
            headers["Cookie"] = "; ".join(pairs)
        try:
            user_agent = self.run(["eval", "navigator.userAgent"]).strip().strip('"')
        except RuntimeError:
            user_agent = ""
        if user_agent:
            headers["User-Agent"] = user_agent
        return headers

    def fetch(
        self,
        url: str,
        output_dir: str | Path,
        source_key: str,
        *,
        filename: str | None = None,
        expected_sha256: str | None = None,
        timeout: int = 120,
    ) -> BrowserDownload:
        page_url = self.current_url()
        result = http_download(
            url,
            output_dir,
            source_key,
            timeout=timeout,
            expected_sha256=expected_sha256,
            request_headers=self.request_headers(url),
            filename=filename,
        )
        return BrowserDownload(
            session=self.session,
            path=result.path,
            page_url=page_url,
            media_type=result.media_type,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            fetched_at=result.fetched_at,
        )

    def download(
        self,
        selector: str,
        destination: str | Path,
        *,
        expected_sha256: str | None = None,
    ) -> BrowserDownload:
        target = Path(destination).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(target.suffix + ".part")
        self.run(["download", selector, str(partial)])
        if not partial.exists():
            raise DownloadError(
                f"Browser click completed but did not create a file: {partial}"
            )
        digest = hash_file(partial)
        if expected_sha256 and digest.lower() != expected_sha256.lower():
            quarantine = target.with_suffix(target.suffix + ".sha256-mismatch")
            os.replace(partial, quarantine)
            raise DownloadError(
                f"SHA-256 mismatch: expected {expected_sha256}, got {digest}; "
                f"saved as {quarantine}"
            )
        os.replace(partial, target)
        return BrowserDownload(
            session=self.session,
            path=target,
            page_url=self.current_url(),
            media_type=mimetypes.guess_type(target.name)[0],
            sha256=digest,
            size_bytes=target.stat().st_size,
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def inject_captcha_token(self, token: str) -> int:
        token_json = json.dumps(token)
        script = (
            "(() => {"
            "const selectors = ["
            "'textarea[name=\"g-recaptcha-response\"]',"
            "'input[name=\"g-recaptcha-response\"]',"
            "'input[name=\"cf-turnstile-response\"]',"
            "'textarea[name=\"cf-turnstile-response\"]'"
            "];"
            "const nodes = selectors.flatMap(s => Array.from(document.querySelectorAll(s)));"
            f"for (const node of nodes) {{ node.value = {token_json};"
            "node.innerHTML = node.value;"
            "node.dispatchEvent(new Event('input', {bubbles:true}));"
            "node.dispatchEvent(new Event('change', {bubbles:true})); }}"
            "return nodes.length;"
            "})()"
        )
        raw = self.run(["eval", script]).strip().strip('"')
        try:
            return int(raw)
        except ValueError:
            return 0

    def click_points(
        self,
        points: list[dict[str, float]],
        *,
        offset_x: float = 0,
        offset_y: float = 0,
    ) -> int:
        for point in points:
            x = round(float(point["x"]) + offset_x, 2)
            y = round(float(point["y"]) + offset_y, 2)
            self.run(["mouse", "move", str(x), str(y)])
            self.run(["mouse", "down"])
            self.run(["mouse", "up"])
        return len(points)

    def close(self) -> None:
        self.run(["close"])
