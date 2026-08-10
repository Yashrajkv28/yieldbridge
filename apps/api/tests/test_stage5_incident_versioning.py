from __future__ import annotations

from contextlib import AbstractContextManager
from copy import deepcopy
from datetime import UTC, datetime
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import yieldbridge_api.stage5_operations as operations
from yieldbridge_api.api.routes.analytics import router as analytics_router
from yieldbridge_api.analytics_runtime import incident_evidence_identity
from yieldbridge_api.reasoning.models import SafeActionCode
from yieldbridge_api.reasoning_runtime import enqueue_analysis_job, load_incident_brief
from yieldbridge_api.stage5_operations import (
    add_incident_note,
    create_maintenance,
    transition_incident,
)


NOW = datetime(2026, 8, 6, 10, 0, tzinfo=UTC)


def _row(**values: object) -> SimpleNamespace:
    return SimpleNamespace(**values)


class _Result:
    def __init__(self, *, first=None, one=None, scalar=None, rows=()):
        self._first = first
        self._one = one
        self._scalar = scalar
        self._rows = list(rows)

    def first(self):
        return self._first

    def one(self):
        return self._one

    def scalar_one_or_none(self):
        return self._scalar

    def all(self):
        return list(self._rows)


class _State:
    def __init__(self) -> None:
        self.incident = _row(
            id="inc_demo", run_id="run_01ABCDEF", version=4,
            title_key="incident.synthetic_yield_shift", severity="warning", status="open",
            window_start=NOW, window_end=NOW, affected_count=3,
            affected_lot_ids=["LOT-01ABCDEF-0001"], affected_site_ids=[3],
            latest_analysis_id="ana_" + "1" * 32,
        )
        hypotheses = (
            "PKG_ALIGNMENT_DRIFT", "HANDLER_CONTACT_DEGRADATION",
            "HANDLER_THERMAL_INSTABILITY", "TESTER_CALIBRATION_OFFSET",
            "UPSTREAM_LOT_QUALITY",
        )
        evidence_types = ("temporal", "population", "association", "signature", "data_quality")
        self.evidence = {4: []}
        self.candidates = {4: []}
        self.sources: dict[str, list[SimpleNamespace]] = {}
        for hypothesis_index, hypothesis in enumerate(hypotheses):
            evidence_ids: list[str] = []
            for evidence_type in evidence_types:
                evidence_id = f"evi_{hypothesis_index}_{evidence_type}"
                event_id = f"evt_{hypothesis_index}_{evidence_type}"
                metric_key = f"{hypothesis.lower()}.{evidence_type}"
                evidence_ids.append(evidence_id)
                self.evidence[4].append(_row(
                    id=evidence_id, evidence_version=1, run_id="run_01ABCDEF",
                    evidence_type=evidence_type, metric_key=metric_key,
                    value_json=0.9, unit="ratio", window_start=NOW, window_end=NOW,
                    sample_size=30, method_version="candidate-evidence-v1",
                    created_at=NOW, title_key=f"evidence.{evidence_type}",
                    claim=metric_key, source_event_ids=[event_id], legacy_created_at=NOW,
                ))
                self.sources[evidence_id] = [_row(
                    pair_index=0, source_role="input_measurement", accepted_event_id=event_id,
                )]
            score = (0.8, 0.65, 0.55, 0.3, 0.2)[hypothesis_index]
            self.candidates[4].append(_row(
                id=f"can_{hypothesis_index}", hypothesis=hypothesis, score=score,
                score_version="candidate-score-v1",
                confidence_label=("strongly_supported" if score >= 0.75
                                  else "possible" if score >= 0.5
                                  else "insufficient_evidence"),
                temporal_precedence=0.9, affected_population_match=0.7,
                statistical_association=0.8, fault_signature_match=0.75,
                data_quality_score=0.95, evidence_ids=evidence_ids,
                method_metadata={"operational_only": True}, computed_at=NOW,
            ))
        self.maintenance: SimpleNamespace | None = None
        self.jobs: dict[str, str] = {}
        self.requests: dict[str, SimpleNamespace] = {}
        self.calls: list[tuple[str, dict[str, object]]] = []

    def snapshot(self):
        return deepcopy((self.incident, self.evidence, self.candidates, self.sources,
                         self.maintenance, self.jobs, self.requests))

    def restore(self, snapshot) -> None:
        (self.incident, self.evidence, self.candidates, self.sources, self.maintenance,
         self.jobs, self.requests) = snapshot


class _Connection:
    def __init__(self, state: _State) -> None:
        self.state = state

    def execute(self, statement, params=None):
        sql = str(statement)
        values = dict(params or {})
        self.state.calls.append((sql, values))
        state = self.state

        if "stage5:lock-incident" in sql:
            return _Result(first=state.incident)
        if "stage5:copy-incident-signals" in sql:
            return _Result()
        if "stage5:load-current-candidates" in sql:
            return _Result(rows=state.candidates.get(int(values["from_version"]), []))
        if "stage5:load-owned-evidence" in sql:
            source_version = int(values["from_version"])
            owned = {
                evidence_id
                for candidate in state.candidates.get(source_version, [])
                for evidence_id in candidate.evidence_ids
            }
            return _Result(rows=[
                item for item in state.evidence.get(source_version, []) if item.id in owned
            ])
        if "stage5:insert-versioned-evidence */" in sql:
            target_version = int(values["incident_version"])
            if any(
                item.id == values["id"] and item.evidence_version == 1
                for item in state.evidence.get(target_version, [])
            ):
                raise RuntimeError("duplicate target-version analytical evidence ownership")
            state.evidence.setdefault(target_version, []).append(_row(
                id=values["id"], evidence_version=1, run_id=values["run_id"],
                evidence_type=values["evidence_type"], metric_key=values["metric_key"],
                value_json=float(values["value_json"]), unit=values["unit"],
                window_start=values["window_start"], window_end=values["window_end"],
                sample_size=values["sample_size"], method_version=values["method_version"],
                created_at=values["created_at"], title_key=None, claim=None,
                source_event_ids=[], legacy_created_at=values["created_at"],
            ))
            return _Result()
        if "stage5:insert-versioned-legacy-evidence" in sql:
            target = next(
                item for item in state.evidence[int(values["incident_version"])]
                if item.id == values["id"]
            )
            target.title_key = values["title_key"]
            target.claim = values["claim"]
            target.source_event_ids = json.loads(values["source_event_ids"])
            target.legacy_created_at = values["created_at"]
            return _Result()
        if "stage5:load-evidence-sources" in sql:
            return _Result(rows=state.sources.get(str(values["evidence_id"]), []))
        if "stage5:insert-versioned-evidence-source" in sql:
            state.sources.setdefault(str(values["evidence_id"]), []).append(_row(
                pair_index=values["pair_index"], source_role=values["source_role"],
                accepted_event_id=values["accepted_event_id"],
            ))
            return _Result()
        if "stage5:insert-versioned-candidate" in sql:
            target_version = int(values["incident_version"])
            if any(
                candidate.hypothesis == values["hypothesis"]
                for candidate in state.candidates.get(target_version, [])
            ):
                raise RuntimeError("duplicate target-version candidate ownership")
            state.candidates.setdefault(target_version, []).append(_row(
                id=values["id"], hypothesis=values["hypothesis"],
                temporal_precedence=values["temporal_precedence"],
                affected_population_match=values["affected_population_match"],
                statistical_association=values["statistical_association"],
                fault_signature_match=values["fault_signature_match"],
                data_quality_score=values["data_quality_score"], score=values["score"],
                score_version=values["score_version"],
                confidence_label=values["confidence_label"],
                evidence_ids=json.loads(values["evidence_ids"]),
                method_metadata=json.loads(values["method_metadata"]),
                computed_at=values["computed_at"],
            ))
            return _Result()
        if "stage5:update-incident-note" in sql or "stage5:update-incident-maintenance" in sql:
            state.incident = deepcopy(state.incident)
            state.incident.version = int(values["version"])
            state.incident.latest_analysis_id = None
            return _Result()
        if "stage5:update-incident-transition" in sql:
            state.incident = deepcopy(state.incident)
            state.incident.version = int(values["version"])
            state.incident.status = str(values["status"])
            state.incident.latest_analysis_id = None
            return _Result()
        if "stage5:updated-incident" in sql:
            return _Result(one=state.incident)
        if "stage5:maintenance-station" in sql:
            return _Result(scalar=1)
        if "stage5:insert-maintenance" in sql:
            state.maintenance = _row(
                id=values["id"], run_id=values["run_id"], incident_id=values["incident_id"],
                station_id=values["station_id"], incident_version=values["incident_version"],
                action_code=values["action_code"], notes=values["notes"],
                outcome_code=values["outcome_code"], recorded_by=values["recorded_by"],
                recorded_by_username="engineer", recorded_by_role=values["recorded_by_role"],
                recorded_at=NOW, audit_id=values["audit_id"],
            )
            return _Result()
        if "stage5:get-created-maintenance" in sql:
            return _Result(one=state.maintenance)

        if "analytics-api:incident-evidence" in sql:
            return _Result(rows=state.evidence.get(int(values["incident_version"]), []))
        if "analytics-api:incident-candidates" in sql:
            return _Result(rows=state.candidates.get(int(values["incident_version"]), []))
        if "FROM incidents" in sql and "reasoning:" not in sql:
            return _Result(first=state.incident)

        if "reasoning:incident-version" in sql:
            return _Result(first=_row(id=state.incident.id, version=state.incident.version))
        if "reasoning:public-candidates" in sql:
            return _Result(rows=state.candidates.get(state.incident.version, []))
        if "reasoning:public-evidence" in sql:
            return _Result(rows=state.evidence.get(state.incident.version, []))
        if "reasoning:cached-analysis" in sql:
            return _Result(first=None)
        if "reasoning:existing-job" in sql:
            return _Result(first=None)
        if "reasoning:insert-job */" in sql:
            state.jobs[str(values["id"])] = "queued"
            return _Result()
        if "reasoning:insert-job-request" in sql:
            state.requests[str(values["job_id"])] = _row(**values)
            return _Result()
        raise AssertionError(f"unexpected SQL: {sql}")


class _Context(AbstractContextManager):
    def __init__(self, engine: "_Engine", *, transaction: bool) -> None:
        self.engine = engine
        self.transaction = transaction
        self.snapshot = None

    def __enter__(self):
        if self.transaction:
            self.snapshot = self.engine.state.snapshot()
        return self.engine.connection

    def __exit__(self, exc_type, *_):
        if self.transaction and exc_type is not None:
            self.engine.state.restore(self.snapshot)
            self.engine.rollbacks += 1
        elif self.transaction:
            self.engine.commits += 1
        return False


class _Engine:
    def __init__(self, state: _State) -> None:
        self.state = state
        self.connection = _Connection(state)
        self.commits = 0
        self.rollbacks = 0

    def connect(self):
        return _Context(self, transaction=False)

    def begin(self):
        return _Context(self, transaction=True)


@pytest.fixture
def audit_recorders(monkeypatch):
    audits: list[dict[str, object]] = []
    outbox: list[dict[str, object]] = []

    def append_audit(_connection, **values):
        audits.append(values)
        return "aud_" + "a" * 32

    def append_outbox(_connection, **values):
        outbox.append(values)

    monkeypatch.setattr(operations, "append_audit", append_audit)
    monkeypatch.setattr(operations, "append_outbox", append_outbox)
    return audits, outbox


def test_note_then_maintenance_preserves_current_detail_and_analysis_eligibility(
    audit_recorders,
) -> None:
    state = _State()
    engine = _Engine(state)

    note = add_incident_note(
        engine, incident_id="inc_demo", expected_version=4,
        note="Reviewed simulated evidence", actor_user_id="usr_operator",
        actor_role="operator", request_id="req_note",
    )
    assert note.incident.version == 5
    note_call_count = len(state.calls)
    maintenance = create_maintenance(
        engine, incident_id="inc_demo", expected_version=5, station_id="PKG-01",
        action_code=SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND,
        notes="Checked fictional alignment trend", outcome_code="SIM_CHECKED",
        actor_user_id="usr_engineer", actor_role="engineer", request_id="req_maintenance",
    )
    assert maintenance.incident_version == 6
    assert state.incident.version == 6
    assert state.incident.latest_analysis_id is None
    current_evidence_ids = {item.id for item in state.evidence[6]}
    assert len(current_evidence_ids) == 25
    assert all(
        set(candidate.evidence_ids).issubset(current_evidence_ids)
        for candidate in state.candidates[6]
    )
    assert state.evidence[6][0].id != "evi_0_temporal"
    assert state.evidence[6][0].evidence_version == 1
    expected_v6_id, _ = incident_evidence_identity(
        run_id="run_01ABCDEF", incident_id="inc_demo", incident_version=6,
        hypothesis="PKG_ALIGNMENT_DRIFT", evidence_type="temporal",
        method_version="candidate-evidence-v1", source_event_ids=("evt_0_temporal",),
    )
    alignment_temporal = next(
        item for item in state.evidence[6]
        if item.metric_key == "pkg_alignment_drift.temporal"
    )
    assert alignment_temporal.id == expected_v6_id
    assert [source.accepted_event_id for source in state.sources[expected_v6_id]] == [
        "evt_0_temporal"
    ]

    app = FastAPI()
    app.state.public_engine = engine
    app.state.auth_context_provider = lambda _request: {
        "user_id": "usr_engineer", "role": "engineer",
    }
    app.include_router(analytics_router, prefix="/api/v1")
    with TestClient(app) as client:
        detail = client.get("/api/v1/incidents/inc_demo")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["incident"]["version"] == 6
    assert payload["analysis"] is None
    assert payload["evidence"][0]["incident_version"] == 6
    assert set(payload["candidates"][0]["evidence_ids"]).issubset(current_evidence_ids)

    brief = load_incident_brief(engine, "inc_demo", expected_version=6)  # type: ignore[arg-type]
    assert brief.incident_version == 6
    assert brief.evidence[0].evidence_version == 1
    queued = enqueue_analysis_job(
        engine, incident_id="inc_demo", expected_version=6,
        requester_user_id="usr_engineer",
    )  # type: ignore[arg-type]
    assert queued.job_id is not None
    assert queued.job_status == "queued"
    assert engine.commits == 3

    copy_markers = [
        "stage5:copy-incident-signals", "stage5:load-current-candidates",
        "stage5:load-owned-evidence", "stage5:insert-versioned-evidence */",
        "stage5:insert-versioned-legacy-evidence", "stage5:insert-versioned-candidate",
    ]
    note_sql = [sql for sql, _ in state.calls[:note_call_count]]
    assert all(any(marker in sql for sql in note_sql) for marker in copy_markers)
    assert all("ON CONFLICT" not in sql for sql in note_sql)
    legacy_values = next(
        values for sql, values in state.calls[:note_call_count]
        if "stage5:insert-versioned-legacy-evidence" in sql
    )
    assert json.loads(str(legacy_values["value_json"])) == {"unit": "ratio", "value": 0.9}
    assert json.loads(str(legacy_values["source_query_json"])) == {
        "query_hash": next(
            values["query_hash"] for sql, values in state.calls[:note_call_count]
            if "stage5:insert-versioned-evidence */" in sql
        ),
        "query_version": "analytics-query-v1",
        "source": "accepted_operational_events",
    }


def test_duplicate_target_ownership_rolls_back_before_incident_or_audit_mutation(
    audit_recorders,
) -> None:
    state = _State()
    source = state.evidence[4][0]
    duplicate_id, _ = incident_evidence_identity(
        run_id=source.run_id, incident_id="inc_demo", incident_version=5,
        hypothesis="PKG_ALIGNMENT_DRIFT", evidence_type=source.evidence_type,
        method_version=source.method_version, source_event_ids=source.source_event_ids,
    )
    duplicate = deepcopy(source)
    duplicate.id = duplicate_id
    duplicate.evidence_version = 1
    state.evidence[5] = [duplicate]
    engine = _Engine(state)

    with pytest.raises(RuntimeError, match="duplicate target-version"):
        add_incident_note(
            engine, incident_id="inc_demo", expected_version=4, note="must roll back",
            actor_user_id="usr_operator", actor_role="operator", request_id="req_duplicate",
        )

    assert engine.rollbacks == 1
    assert state.incident.version == 4
    assert state.incident.latest_analysis_id is not None
    assert 5 not in state.candidates
    assert len(state.evidence[5]) == 1
    assert audit_recorders == ([], [])
    assert not any("stage5:update-incident-note" in sql for sql, _ in state.calls)


def test_transition_carries_forward_owned_snapshot_and_allows_current_reanalysis(
    audit_recorders,
) -> None:
    state = _State()
    engine = _Engine(state)

    transitioned = transition_incident(
        engine, incident_id="inc_demo", expected_version=4,
        target_status="acknowledged", note=None, actor_user_id="usr_operator",
        actor_role="operator", request_id="req_transition",
    )

    assert transitioned.version == 5
    assert transitioned.status == "acknowledged"
    assert transitioned.latest_analysis_id is None
    current_ids = {item.id for item in state.evidence[5]}
    assert len(current_ids) == 25
    assert set(state.candidates[5][0].evidence_ids).issubset(current_ids)
    brief = load_incident_brief(engine, "inc_demo", expected_version=5)  # type: ignore[arg-type]
    assert brief.incident_version == 5
    queued = enqueue_analysis_job(
        engine, incident_id="inc_demo", expected_version=5,
        requester_user_id="usr_engineer",
    )  # type: ignore[arg-type]
    assert queued.job_status == "queued"
    assert engine.commits == 2


def test_dirty_unowned_evidence_is_not_carried_into_next_workflow_snapshot(
    audit_recorders,
) -> None:
    state = _State()
    orphan = deepcopy(state.evidence[4][0])
    orphan.id = "evi_unowned_recompute"
    orphan.metric_key = "handler_contact_degradation.temporal"
    state.evidence[4].append(orphan)
    engine = _Engine(state)

    result = add_incident_note(
        engine, incident_id="inc_demo", expected_version=4,
        note="Canonicalize current simulated snapshot", actor_user_id="usr_operator",
        actor_role="operator", request_id="req_self_heal",
    )

    assert result.incident.version == 5
    assert len(state.evidence[5]) == 25
    assert set(state.candidates[5][0].evidence_ids).issubset({
        item.id for item in state.evidence[5]
    })
    assert state.evidence[5][0].id != orphan.id
