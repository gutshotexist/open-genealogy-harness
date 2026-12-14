from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings
from .schemas import IntakeUpsert, ResearchPlanPayload

PROMPT_VERSION = "research-plan-v1"


SYSTEM_PROMPT = """Ты планировщик доказательного генеалогического исследования.
Верни только JSON по заданной схеме. Планируй проверяемые гипотезы, конкретные
источники, варианты запроса и условия остановки. Не выдумывай источники,
архивные шифры или найденные факты. Любой вывод модели имеет только статус
candidate. Модель никогда не принимает claim или родственную связь: accepted
возможен только после locator, буквального чтения и решения человека.
Учитывай историческую юрисдикцию, варианты имени, бюджет и границы поиска.
Не включай персональные данные в служебные идентификаторы.
"""


@dataclass(frozen=True)
class PlanGeneration:
    payload: ResearchPlanPayload
    input_tokens: int | None
    output_tokens: int | None
    model: str


def provider_user_id(organization_id: uuid.UUID, user_id: uuid.UUID) -> str:
    digest = hashlib.sha256(f"{organization_id}:{user_id}".encode()).hexdigest()
    return f"tenant_{digest[:40]}"


class DeepSeekPlanner:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not settings.deepseek_api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")
        self.settings = settings
        self.client = httpx.Client(
            base_url=settings.deepseek_base_url.rstrip("/"),
            timeout=settings.deepseek_timeout_seconds,
            transport=transport,
        )

    def generate_plan(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        case_goal: str,
        intake: IntakeUpsert,
        budget: dict[str, Any] | None = None,
    ) -> PlanGeneration:
        request_payload = {
            "goal": case_goal,
            "intake": intake.model_dump(mode="json"),
            "budget": budget or {},
            "required_output": {
                "goal": "string",
                "hypotheses": [
                    {"statement": "string", "rationale": "string", "test": "string"}
                ],
                "source_queries": [
                    {
                        "source_type": "string",
                        "jurisdiction": "string",
                        "period": "string",
                        "query_variants": ["string"],
                        "expected_evidence": "string",
                    }
                ],
                "stopping_rules": ["string"],
                "needs_input": ["string"],
                "next_action": "string",
                "confidence_note": "string",
                "output_status": "candidate",
            },
        }
        response = self.client.post(
            "/chat/completions",
            headers={
                "Authorization": f"Bearer {self.settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.settings.deepseek_model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": "Составь план и верни JSON:\n"
                        + json.dumps(request_payload, ensure_ascii=False),
                    },
                ],
                "response_format": {"type": "json_object"},
                "thinking": {"type": "enabled"},
                "reasoning_effort": "high",
                "user_id": provider_user_id(organization_id, user_id),
                "max_tokens": 6000,
            },
        )
        response.raise_for_status()
        body = response.json()
        try:
            content = body["choices"][0]["message"]["content"]
            parsed = ResearchPlanPayload.model_validate_json(content)
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise RuntimeError("DeepSeek returned an invalid research plan") from error
        usage = body.get("usage") or {}
        return PlanGeneration(
            payload=parsed,
            input_tokens=_optional_int(usage.get("prompt_tokens")),
            output_tokens=_optional_int(usage.get("completion_tokens")),
            model=str(body.get("model") or self.settings.deepseek_model),
        )


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
