from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

import yieldbridge_api.stage5_operations as operations
from yieldbridge_api.reasoning.models import SafeActionCode
from yieldbridge_api.stage5_operations import (
    OperationError,
    add_incident_note,
    create_maintenance,
    transition_incident,
)


NOW = datetime(2026, 8, 6, 10, 0, tzinfo=UTC)


def incident(*, version=4, status="open", latest_analysis_id="ana_" + "1" * 32):
    return SimpleNamespace(
        id="inc_demo", run_id="run_01ABCDEF", version=version,
        title_key="incident.synthetic_yield_shift", severity="warning", status=status,
        window_start=NOW, window_end=NOW, affected_count=3,
        affected_lot_ids=["LOT-01ABCDEF-0001"], affected_site_ids=[3],
        latest_analysis_id=latest_analysis_id,
    )


class Result:
    def __init__(self, *, first=None, scalar=None, one=None, rows=()):
        self._first = first
        self._scalar = scalar
        self._one = one
        self._rows = list(rows)

    def first(self):
        return self._first

    def scalar_one_or_none(self):
        return self._scalar

    def one(self):
        return self._one

    def all(self):
        return list(self._rows)


class TransactionConnection:
    def __init__(self, locked, updated=None, created=None):
        self.locked = locked
        self.updated = updated or incident(version=locked.version + 1, status=locked.status, latest_analysis_id=None)
        self.created = created
        self.calls: list[tuple[str, dict[str, object]]] = []

    def execute(self, statement, params=None):
        sql = str(statement)
        values = dict(params or {})
        self.calls.append((sql, values))
        if "stage5:lock-incident" in sql:
            return Result(first=self.locked)
        if "stage5:updated-incident" in sql:
            return Result(one=self.updated)
        if "stage5:maintenance-station" in sql:
            return Result(scalar=1)
        if "stage5:get-created-maintenance" in sql:
            return Result(one=self.created)
        return Result()


class Transaction:
    def __init__(self, engine):
        self.engine = engine

    def __enter__(self):
        self.engine.open_transactions += 1
        return self.engine.connection

    def __exit__(self, exc_type, *_):
        self.engine.open_transactions -= 1
        if exc_type is None:
            self.engine.commits += 1
        else:
            self.engine.rollbacks += 1
        return False


class Engine:
    def __init__(self, connection):
        self.connection = connection
        self.begins = 0
        self.commits = 0
        self.rollbacks = 0
        self.open_transactions = 0

    def begin(self):
        self.begins += 1
        return Transaction(self)


@pytest.fixture
def atomic_recorders(monkeypatch):
    audit: list[tuple[object, dict[str, object]]] = []
    outbox: list[tuple[object, dict[str, object]]] = []

    def append_audit(connection, **kwargs):
        audit.append((connection, kwargs))
        return "aud_" + "a" * 32

    def append_outbox(connection, **kwargs):
        outbox.append((connection, kwargs))

    monkeypatch.setattr(operations, "append_audit", append_audit)
    monkeypatch.setattr(operations, "append_outbox", append_outbox)
    return audit, outbox


def test_operator_can_only_acknowledge_open_incident(atomic_recorders) -> None:
    connection = TransactionConnection(
        incident(status="open"),
        updated=incident(version=5, status="acknowledged", latest_analysis_id=None),
    )
    engine = Engine(connection)
    value = transition_incident(
        engine, incident_id="inc_demo", expected_version=4, target_status="acknowledged",
        note=None, actor_user_id="usr_operator", actor_role="operator", request_id="req_1",
    )
    assert value.status == "acknowledged"
    assert value.version == 5
    assert engine.commits == 1
    audit, outbox = atomic_recorders
    assert audit[0][0] is connection and outbox[0][0] is connection
    assert audit[0][1]["before_version"] == 4
    assert outbox[0][1]["resource_version"] == 5

    forbidden_engine = Engine(TransactionConnection(incident(status="acknowledged")))
    with pytest.raises(OperationError) as forbidden:
        transition_incident(
            forbidden_engine, incident_id="inc_demo", expected_version=4,
            target_status="monitoring", note=None, actor_user_id="usr_operator",
            actor_role="operator", request_id="req_2",
        )
    assert forbidden.value.code == "forbidden"
    assert forbidden_engine.begins == 0
    assert forbidden_engine.connection.calls == []


@pytest.mark.parametrize("source,target", [
    ("open", "monitoring"), ("open", "open"), ("closed", "open"),
    ("monitoring", "acknowledged"),
])
def test_state_machine_rejects_skips_self_transitions_and_closed_reopen(source, target, atomic_recorders) -> None:
    engine = Engine(TransactionConnection(incident(status=source)))
    with pytest.raises(OperationError) as error:
        transition_incident(
            engine, incident_id="inc_demo", expected_version=4, target_status=target,
            note=None, actor_user_id="usr_engineer", actor_role="engineer", request_id="req_1",
        )
    assert error.value.code == "invalid_transition"
    assert engine.rollbacks == 1
    assert not any("UPDATE incidents" in sql for sql, _ in engine.connection.calls)


def test_stale_version_rolls_back_without_audit_outbox_or_update(atomic_recorders) -> None:
    engine = Engine(TransactionConnection(incident(version=8)))
    with pytest.raises(OperationError) as error:
        transition_incident(
            engine, incident_id="inc_demo", expected_version=7, target_status="acknowledged",
            note=None, actor_user_id="usr_admin", actor_role="admin", request_id="req_1",
        )
    assert error.value.code == "stale_version"
    assert error.value.details == {"current_version": 8}
    assert engine.rollbacks == 1
    assert atomic_recorders == ([], [])
    assert len(engine.connection.calls) == 1


def test_note_increment_audit_and_outbox_share_one_transaction(atomic_recorders) -> None:
    engine = Engine(TransactionConnection(incident(), updated=incident(version=5, latest_analysis_id=None)))
    result = add_incident_note(
        engine, incident_id="inc_demo", expected_version=4, note="Simulated review note",
        actor_user_id="usr_operator", actor_role="operator", request_id="req_note",
    )
    assert result.incident.version == 5
    assert result.audit_id == "aud_" + "a" * 32
    assert engine.begins == engine.commits == 1
    audit, outbox = atomic_recorders
    assert audit[0][0] is engine.connection and outbox[0][0] is engine.connection
    assert audit[0][1]["details"]["note"] == "Simulated review note"
    assert "note" not in outbox[0][1]["payload"]


def test_auditor_cannot_add_note_without_opening_transaction(atomic_recorders) -> None:
    engine = Engine(TransactionConnection(incident()))
    with pytest.raises(OperationError) as error:
        add_incident_note(
            engine, incident_id="inc_demo", expected_version=4, note="no",
            actor_user_id="usr_auditor", actor_role="auditor", request_id="req_no",
        )
    assert error.value.code == "forbidden"
    assert engine.begins == 0


def test_maintenance_is_station_allowlisted_and_atomic(atomic_recorders) -> None:
    saved = SimpleNamespace(
        id="mnt_" + "b" * 32, run_id="run_01ABCDEF", incident_id="inc_demo",
        station_id="PKG-01", incident_version=5,
        action_code="SIM_INSPECT_ALIGNMENT_TREND", notes="Checked simulated alignment",
        outcome_code="SIM_ADJUSTED", recorded_by="usr_engineer",
        recorded_by_username="engineer", recorded_by_role="engineer",
        recorded_at=NOW, audit_id="aud_" + "a" * 32,
    )
    engine = Engine(TransactionConnection(incident(), created=saved))
    value = create_maintenance(
        engine, incident_id="inc_demo", expected_version=4, station_id="PKG-01",
        action_code=SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND,
        notes="Checked simulated alignment", outcome_code="SIM_ADJUSTED",
        actor_user_id="usr_engineer", actor_role="engineer", request_id="req_mnt",
    )
    assert value.simulated is True
    assert value.action_code == SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND
    assert value.incident_version == 5
    assert engine.commits == 1
    sql = "\n".join(call[0] for call in engine.connection.calls)
    assert "stage5:insert-maintenance" in sql
    assert "stage5:update-incident-maintenance" in sql
    insert_values = next(
        values for statement, values in engine.connection.calls
        if "stage5:insert-maintenance" in statement
    )
    assert insert_values["incident_version"] == 5
    audit, outbox = atomic_recorders
    assert audit[0][0] is engine.connection and outbox[0][0] is engine.connection
    assert "notes" not in audit[0][1]["details"]
    assert "notes" not in outbox[0][1]["payload"]


def test_maintenance_role_and_station_action_matrix_fail_before_writes(atomic_recorders) -> None:
    operator_engine = Engine(TransactionConnection(incident()))
    with pytest.raises(OperationError) as role_error:
        create_maintenance(
            operator_engine, incident_id="inc_demo", expected_version=4, station_id="PKG-01",
            action_code=SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND, notes=None, outcome_code=None,
            actor_user_id="usr_operator", actor_role="operator", request_id="req_1",
        )
    assert role_error.value.code == "forbidden"
    assert operator_engine.begins == 0

    wrong_station_engine = Engine(TransactionConnection(incident()))
    with pytest.raises(OperationError) as action_error:
        create_maintenance(
            wrong_station_engine, incident_id="inc_demo", expected_version=4, station_id="TST-02",
            action_code=SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND, notes=None, outcome_code=None,
            actor_user_id="usr_admin", actor_role="admin", request_id="req_2",
        )
    assert action_error.value.code == "action_not_allowed"
    assert wrong_station_engine.begins == 0
    assert atomic_recorders == ([], [])
