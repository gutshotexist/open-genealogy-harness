from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "https://api.capsolver.com"


class CapSolverError(RuntimeError):
    pass


class CapSolverNeedsInput(CapSolverError):
    pass


class CapSolverClient:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        api_url: str = DEFAULT_API_URL,
        timeout: int = 120,
    ) -> None:
        self.api_key = api_key or os.environ.get("CAPSOLVER_API_KEY", "")
        if not self.api_key:
            raise CapSolverNeedsInput(
                "CAPSOLVER_API_KEY is not set; the job requires credentials"
            )
        self.api_url = api_url.rstrip("/")
        self.timeout = max(10, timeout)

    def _request(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(
            {"clientKey": self.api_key, **payload},
            separators=(",", ":"),
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_url}/{endpoint.lstrip('/')}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=min(self.timeout, 60),
            ) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            details = error.read().decode("utf-8", errors="replace")[:2000]
            raise CapSolverError(
                f"CapSolver HTTP {error.code}: {details}"
            ) from error
        except urllib.error.URLError as error:
            raise CapSolverError(
                f"CapSolver request failed: {error.reason}"
            ) from error
        try:
            result = json.loads(raw)
        except json.JSONDecodeError as error:
            raise CapSolverError(
                f"CapSolver returned invalid JSON: {raw[:500]!r}"
            ) from error
        if not isinstance(result, dict):
            raise CapSolverError("CapSolver returned a non-object response")
        if int(result.get("errorId") or 0):
            code = result.get("errorCode") or "UNKNOWN"
            description = result.get("errorDescription") or "Unknown error"
            raise CapSolverError(f"{code}: {description}")
        return result

    def balance(self) -> dict[str, Any]:
        return self._request("getBalance", {})

    def solve_task(
        self,
        task: dict[str, Any],
        *,
        polling_interval: float = 2.0,
    ) -> dict[str, Any]:
        created = self._request("createTask", {"task": task})
        if created.get("status") == "ready":
            return created
        task_id = created.get("taskId")
        if not task_id:
            raise CapSolverError("CapSolver did not return taskId or a solution")
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            time.sleep(max(0.5, polling_interval))
            result = self._request("getTaskResult", {"taskId": task_id})
            if result.get("status") == "ready":
                return result
            if result.get("status") == "failed":
                raise CapSolverError(
                    result.get("errorDescription") or "CapSolver task failed"
                )
        raise CapSolverError(
            f"CapSolver task {task_id} timed out after {self.timeout}s"
        )

    def solve_recaptcha(
        self,
        website_url: str,
        website_key: str,
        *,
        version: str = "v2",
        page_action: str | None = None,
        min_score: float = 0.7,
        enterprise: bool = False,
    ) -> dict[str, Any]:
        if version == "v3":
            task_type = "ReCaptchaV3TaskProxyLess"
        elif enterprise:
            task_type = "ReCaptchaV2EnterpriseTaskProxyLess"
        else:
            task_type = "ReCaptchaV2TaskProxyLess"
        task: dict[str, Any] = {
            "type": task_type,
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
        if version == "v3":
            task["pageAction"] = page_action or "submit"
            task["minScore"] = min_score
        return self.solve_task(task)

    def solve_turnstile(
        self,
        website_url: str,
        website_key: str,
        *,
        action: str | None = None,
        cdata: str | None = None,
    ) -> dict[str, Any]:
        metadata = {
            key: value
            for key, value in {"action": action, "cdata": cdata}.items()
            if value
        }
        task: dict[str, Any] = {
            "type": "AntiTurnstileTaskProxyLess",
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
        if metadata:
            task["metadata"] = metadata
        return self.solve_task(task)

    def solve_image_text(
        self,
        image_path: str | Path,
        *,
        module: str | None = None,
        case_sensitive: bool | None = None,
    ) -> dict[str, Any]:
        task: dict[str, Any] = {
            "type": "ImageToTextTask",
            "body": _image_base64(image_path),
        }
        if module:
            task["module"] = module
        if case_sensitive is not None:
            task["case"] = case_sensitive
        return self.solve_task(task)

    def solve_vision(
        self,
        image_path: str | Path,
        *,
        module: str,
        website_url: str | None = None,
        background_path: str | Path | None = None,
        question: str | None = None,
    ) -> dict[str, Any]:
        task: dict[str, Any] = {
            "type": "VisionEngine",
            "module": module,
            "image": _image_base64(image_path),
        }
        if website_url:
            task["websiteURL"] = website_url
        if background_path:
            task["imageBackground"] = _image_base64(background_path)
        if question:
            task["question"] = question
        if module in {"slider_1", "rotate_1"} and not background_path:
            raise CapSolverNeedsInput(
                f"VisionEngine module {module} requires a background image"
            )
        return self.solve_task(task)


def _image_base64(path: str | Path) -> str:
    image_path = Path(path).expanduser().resolve()
    if not image_path.is_file():
        raise FileNotFoundError(image_path)
    return base64.b64encode(image_path.read_bytes()).decode("ascii")


def solution_clicks(result: dict[str, Any]) -> list[dict[str, float]]:
    solution = result.get("solution") or {}
    clicks: list[dict[str, float]] = []
    for index, rect in enumerate(solution.get("rects") or [], start=1):
        clicks.append(
            {
                "order": index,
                "x": (float(rect["x1"]) + float(rect["x2"])) / 2,
                "y": (float(rect["y1"]) + float(rect["y2"])) / 2,
            }
        )
    return clicks
