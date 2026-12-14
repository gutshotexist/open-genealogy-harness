from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from genealogy_platform.api import create_app
from genealogy_platform.config import Settings
from genealogy_platform.database import Base
from genealogy_platform.deepseek import DeepSeekPlanner, PlanGeneration
from genealogy_platform.schemas import IntakeUpsert, ResearchPlanPayload


class FakePlanner:
    def generate_plan(self, **_: object) -> PlanGeneration:
        payload = ResearchPlanPayload(
            goal="Подтвердить отцовскую линию до середины XIX века",
            hypotheses=[
                {
                    "statement": "Искомая семья жила в целевой волости",
                    "rationale": "Это следует из известной записи",
                    "test": "Проверить метрические книги за указанный период",
                }
            ],
            source_queries=[
                {
                    "source_type": "метрическая книга",
                    "jurisdiction": "Ковровский уезд",
                    "period": "1850–1870",
                    "query_variants": ["Орлов", "Арлов"],
                    "expected_evidence": "Запись о рождении с родителями",
                }
            ],
            stopping_rules=["Проверен весь разрешённый диапазон"],
            needs_input=[],
            next_action="Проверить опись метрических книг",
            confidence_note="План требует проверки доступности источника",
            output_status="candidate",
        )
        return PlanGeneration(payload, 120, 240, "deepseek-v4-flash")


class PlatformAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        database_path = Path(self.temporary.name) / "platform.sqlite3"
        self.engine = create_engine(
            f"sqlite+pysqlite:///{database_path}",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, class_=Session
        )
        self.settings = Settings(
            GENEALOGY_ENV="test",
            database_url=f"sqlite+pysqlite:///{database_path}",
            jwt_secret="test-secret-that-is-long-enough-for-jwt",
            bootstrap_token="test-bootstrap-token",
            DEEPSEEK_API_KEY="test-key",
        )
        app = create_app(
            settings=self.settings,
            session_factory=self.session_factory,
            planner_factory=lambda _: FakePlanner(),
        )
        self.client = TestClient(app)
        response = self.client.post(
            "/api/v1/auth/bootstrap",
            headers={"X-Bootstrap-Token": "test-bootstrap-token"},
            json={
                "organization_name": "Бюро Север",
                "organization_slug": "bureau-sever",
                "email": "owner@example.com",
                "full_name": "Анна Петрова",
                "password": "correct horse battery staple",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.auth = {"Authorization": f"Bearer {response.json()['access_token']}"}
        organizations = self.client.get(
            "/api/v1/organizations", headers=self.auth
        ).json()
        self.org_one = organizations[0]["id"]

    def tearDown(self) -> None:
        self.client.close()
        self.engine.dispose()
        self.temporary.cleanup()

    def _headers(self, organization_id: str) -> dict[str, str]:
        return {**self.auth, "X-Organization-ID": organization_id}

    def test_case_intake_plan_and_tenant_isolation(self) -> None:
        created = self.client.post(
            "/api/v1/cases",
            headers=self._headers(self.org_one),
            json={
                "code": "D-2026-0001",
                "title": "Семья Орловых",
                "client_name": "Ирина Орлова",
                "goal": "Подтвердить отцовскую линию до середины XIX века",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        case_id = created.json()["id"]

        intake = self.client.put(
            f"/api/v1/cases/{case_id}/intake",
            headers=self._headers(self.org_one),
            json={
                "subject_name": "Пётр Иванович Орлов",
                "name_variants": ["Орлов", "Арлов"],
                "birth_from": 1840,
                "birth_to": 1865,
                "places": ["Никольское"],
                "known_facts": [{"kind": "residence", "value": "Никольское"}],
                "consent_confirmed": True,
            },
        )
        self.assertEqual(intake.status_code, 200, intake.text)

        workflow = self.client.post(
            f"/api/v1/cases/{case_id}/workflows",
            headers=self._headers(self.org_one),
            json={"budget_rubles": 75000, "budget_pages": 500},
        )
        self.assertEqual(workflow.status_code, 201, workflow.text)

        plan = self.client.post(
            f"/api/v1/cases/{case_id}/plan",
            headers=self._headers(self.org_one),
        )
        self.assertEqual(plan.status_code, 201, plan.text)
        self.assertEqual(plan.json()["status"], "candidate")
        self.assertEqual(plan.json()["model"], "deepseek-v4-flash")

        second = self.client.post(
            "/api/v1/organizations",
            headers=self.auth,
            json={"name": "Второе бюро", "slug": "second-bureau"},
        )
        self.assertEqual(second.status_code, 201, second.text)
        org_two = second.json()["id"]
        hidden = self.client.get(
            f"/api/v1/cases/{case_id}", headers=self._headers(org_two)
        )
        self.assertEqual(hidden.status_code, 404)
        self.assertEqual(
            self.client.get(
                "/api/v1/cases", headers=self._headers(org_two)
            ).json(),
            [],
        )

    def test_model_cannot_accept_claim_without_human_reading(self) -> None:
        case = self.client.post(
            "/api/v1/cases",
            headers=self._headers(self.org_one),
            json={
                "code": "D-2026-0002",
                "title": "Контроль доказательства",
                "goal": "Проверить запрет принятия машинного вывода без чтения",
            },
        ).json()
        claim = self.client.post(
            f"/api/v1/cases/{case['id']}/claims",
            headers=self._headers(self.org_one),
            json={
                "subject": "Анна Петровна",
                "predicate": "child_of",
                "value": "Пётр Иванович",
                "source_locator": "ГАКО. Ф. 1. Оп. 2. Д. 3. Л. 4",
            },
        )
        self.assertEqual(claim.status_code, 201, claim.text)
        self.assertEqual(claim.json()["status"], "candidate")
        accepted = self.client.post(
            f"/api/v1/cases/{case['id']}/claims/{claim.json()['id']}/review",
            headers=self._headers(self.org_one),
            json={"decision": "accepted"},
        )
        self.assertEqual(accepted.status_code, 422)
        self.assertIn("human reading", accepted.text)

    def test_team_roles_allow_researcher_and_restrict_client(self) -> None:
        researcher = self.client.post(
            "/api/v1/members",
            headers=self._headers(self.org_one),
            json={
                "email": "researcher@example.com",
                "full_name": "Иван Исследователь",
                "role": "researcher",
                "password": "researcher test password",
            },
        )
        self.assertEqual(researcher.status_code, 201, researcher.text)
        client_member = self.client.post(
            "/api/v1/members",
            headers=self._headers(self.org_one),
            json={
                "email": "client@example.com",
                "full_name": "Мария Клиент",
                "role": "client",
                "password": "client test password",
            },
        )
        self.assertEqual(client_member.status_code, 201, client_member.text)
        self.assertEqual(
            len(
                self.client.get(
                    "/api/v1/members", headers=self._headers(self.org_one)
                ).json()
            ),
            3,
        )

        researcher_token = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "researcher@example.com",
                "password": "researcher test password",
            },
        ).json()["access_token"]
        researcher_headers = {
            "Authorization": f"Bearer {researcher_token}",
            "X-Organization-ID": self.org_one,
        }
        created = self.client.post(
            "/api/v1/cases",
            headers=researcher_headers,
            json={
                "code": "D-2026-TEAM",
                "title": "Командное исследование",
                "goal": "Проверить совместную работу исследователей в бюро",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        forbidden_member = self.client.post(
            "/api/v1/members",
            headers=researcher_headers,
            json={
                "email": "other@example.com",
                "full_name": "Другой участник",
                "role": "researcher",
                "password": "another test password",
            },
        )
        self.assertEqual(forbidden_member.status_code, 403)

        client_token = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "client@example.com",
                "password": "client test password",
            },
        ).json()["access_token"]
        client_headers = {
            "Authorization": f"Bearer {client_token}",
            "X-Organization-ID": self.org_one,
        }
        self.assertEqual(
            self.client.get("/api/v1/cases", headers=client_headers).status_code,
            200,
        )
        forbidden_case = self.client.post(
            "/api/v1/cases",
            headers=client_headers,
            json={
                "code": "D-2026-FORBIDDEN",
                "title": "Нельзя создать",
                "goal": "Клиент не должен создавать внутреннее исследовательское дело",
            },
        )
        self.assertEqual(forbidden_case.status_code, 403)


class DeepSeekPlannerTests(unittest.TestCase):
    def test_structured_plan_and_pseudonymous_user_id(self) -> None:
        captured: dict[str, object] = {}
        response_body = {
            "model": "deepseek-v4-flash",
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            FakePlanner().generate_plan().payload.model_dump(),
                            ensure_ascii=False,
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content))
            return httpx.Response(200, json=response_body)

        settings = Settings(
            GENEALOGY_ENV="test",
            database_url="sqlite+pysqlite:///:memory:",
            jwt_secret="test-secret-that-is-long-enough-for-jwt",
            bootstrap_token="test-bootstrap-token",
            DEEPSEEK_API_KEY="test-key",
        )
        planner = DeepSeekPlanner(settings, transport=httpx.MockTransport(handler))
        result = planner.generate_plan(
            organization_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            case_goal="Подтвердить происхождение семьи",
            intake=IntakeUpsert(subject_name="Иван Орлов", consent_confirmed=True),
        )
        self.assertEqual(result.payload.output_status, "candidate")
        self.assertEqual(captured["model"], "deepseek-v4-flash")
        self.assertRegex(str(captured["user_id"]), r"^tenant_[0-9a-f]{40}$")
        self.assertNotIn("Иван", str(captured["user_id"]))


if __name__ == "__main__":
    unittest.main()
