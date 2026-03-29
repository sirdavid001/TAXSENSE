from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from taxsense_nigeria.db.review_repository import ReviewRepository


class _StatementCaptured(RuntimeError):
    pass


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeScalarResult:
    def __init__(self, values):
        self._values = values

    def all(self):
        return self._values


class _FakeExecuteResult:
    def __init__(self, values):
        self._values = values

    def scalars(self):
        return _FakeScalarResult(self._values)


@pytest.mark.asyncio
async def test_get_transaction_states_for_update_avoids_outer_join_on_classifier_runs() -> None:
    transaction_id = uuid4()
    classifier_run_id = uuid4()
    captured_statements: list[str] = []

    class FakeSession:
        async def execute(self, statement):
            statement_text = str(statement)
            captured_statements.append(statement_text)
            if len(captured_statements) == 1:
                transaction = SimpleNamespace(classifier_run_id=classifier_run_id)
                upload = SimpleNamespace()
                return _FakeResult([(transaction, upload)])
            classifier_run = SimpleNamespace(id=classifier_run_id)
            return _FakeExecuteResult([classifier_run])

    repository = ReviewRepository(FakeSession())

    rows = await repository.get_transaction_states([transaction_id], for_update=True)

    assert len(rows) == 1
    assert rows[0].classifier_run.id == classifier_run_id
    assert "FOR UPDATE" in captured_statements[0]
    assert "LEFT OUTER JOIN classifier_runs" not in captured_statements[0]
