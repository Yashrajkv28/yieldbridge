"""Read-only verifier for one current simulated incident evidence snapshot.

Run inside the API container so ``DATABASE_URL`` resolves on the private
Compose network. The verifier prints counts only; it never prints telemetry,
credentials, truth data, or bearer tokens.
"""

from __future__ import annotations

import argparse
import json
import os

from sqlalchemy import create_engine, text

from yieldbridge_api.analytics_runtime import (
    incident_candidate_identity,
    incident_evidence_identity,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("incident_id")
    parser.add_argument("incident_version", type=int)
    args = parser.parse_args()

    engine = create_engine(os.environ["DATABASE_URL"])
    params = {
        "incident_id": args.incident_id,
        "incident_version": args.incident_version,
    }
    with engine.connect() as connection:
        evidence_rows = connection.execute(
            text(
                """
                SELECT e.id,e.run_id,e.incident_id,e.incident_version,
                       e.evidence_type,e.metric_key,e.method_version,e.query_hash,
                       COALESCE((
                         SELECT array_agg(DISTINCT s.accepted_event_id ORDER BY s.accepted_event_id)
                         FROM analytical_evidence_sources s
                         WHERE s.evidence_id=e.id
                           AND s.evidence_version=e.evidence_version
                       ),ARRAY[]::text[]) AS source_event_ids
                FROM analytical_evidence e
                WHERE e.owner_type='incident'
                  AND e.incident_id=:incident_id
                  AND e.incident_version=:incident_version
                ORDER BY e.id
                """
            ),
            params,
        ).all()
        candidate_rows = connection.execute(
            text(
                """
                SELECT id,incident_id,incident_version,hypothesis,score_version
                FROM candidate_scores
                WHERE incident_id=:incident_id
                  AND incident_version=:incident_version
                ORDER BY id
                """
            ),
            params,
        ).all()

    bad_evidence_identity = sum(
        incident_evidence_identity(
            run_id=row.run_id,
            incident_id=row.incident_id,
            incident_version=row.incident_version,
            hypothesis=row.metric_key.rsplit(".", 1)[0].upper(),
            evidence_type=row.evidence_type,
            method_version=row.method_version,
            source_event_ids=tuple(row.source_event_ids),
        )
        != (row.id, row.query_hash)
        for row in evidence_rows
    )
    bad_candidate_identity = sum(
        incident_candidate_identity(
            incident_id=row.incident_id,
            incident_version=row.incident_version,
            hypothesis=row.hypothesis,
            score_version=row.score_version,
        )
        != row.id
        for row in candidate_rows
    )
    result = {
        "incident_version": args.incident_version,
        "evidence_count": len(evidence_rows),
        "candidate_count": len(candidate_rows),
        "bad_evidence_identity": bad_evidence_identity,
        "bad_candidate_identity": bad_candidate_identity,
    }
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 0 if bad_evidence_identity == 0 and bad_candidate_identity == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
