from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class MigrationTests(unittest.TestCase):
    def test_upgrade_and_downgrade_commercial_core(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database_path = Path(temporary) / "migration.sqlite3"
            database_url = f"sqlite+pysqlite:///{database_path}"
            config = Config(str(PROJECT_ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
            with mock.patch.dict(
                os.environ,
                {"GENEALOGY_DATABASE_URL": database_url},
                clear=False,
            ):
                command.upgrade(config, "head")
                engine = create_engine(database_url)
                tables = set(inspect(engine).get_table_names())
                self.assertIn("organizations", tables)
                self.assertIn("research_cases", tables)
                self.assertIn("evidence_claims", tables)
                command.downgrade(config, "base")
                tables_after = set(inspect(engine).get_table_names())
                self.assertNotIn("organizations", tables_after)
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
