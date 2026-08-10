"""Deterministic same-run incident grouping with explicit version rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from typing import Sequence

from .models import AnomalyRecord


@dataclass(frozen=True, slots=True)
class IncidentGroup:
    incident_id: str
    run_id: str
    version: int
    window_start: datetime
    window_end: datetime
    signal_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.incident_id or not self.run_id or self.version < 1:
            raise ValueError("valid incident identity/version is required")
        if self.window_start > self.window_end:
            raise ValueError("incident window is reversed")
        if (
            self.window_start.tzinfo is None
            or self.window_end.tzinfo is None
            or self.window_start.utcoffset() != timedelta(0)
            or self.window_end.utcoffset() != timedelta(0)
        ):
            raise ValueError("incident window must be UTC")
        if not self.signal_ids or tuple(sorted(self.signal_ids)) != self.signal_ids:
            raise ValueError("incident signal IDs must be nonempty and sorted")
        if len(self.signal_ids) != len(set(self.signal_ids)):
            raise ValueError("incident signal IDs must be unique")


def _stable_new_id(run_id: str, signal_ids: tuple[str, ...], unavailable: set[str]) -> str:
    """Derive a stable ID while never reusing an existing/sibling identity."""

    nonce = 0
    while True:
        material = json.dumps(
            {
                "group_version": "incident-group-v1",
                "nonce": nonce,
                "run_id": run_id,
                "signal_ids": signal_ids,
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        candidate = "inc_" + sha256(material).hexdigest()[:24].upper()
        if candidate not in unavailable:
            return candidate
        nonce += 1


def _connected_groups(signals: Sequence[AnomalyRecord], max_transit: timedelta) -> list[list[AnomalyRecord]]:
    ordered = sorted(signals, key=lambda item: (item.window_start, item.window_end, item.signal_id))
    groups: list[list[AnomalyRecord]] = []
    current: list[AnomalyRecord] = []
    current_end: datetime | None = None
    for signal in ordered:
        if current_end is None or signal.window_start <= current_end + max_transit:
            current.append(signal)
            current_end = signal.window_end if current_end is None else max(current_end, signal.window_end)
        else:
            groups.append(current)
            current = [signal]
            current_end = signal.window_end
    if current:
        groups.append(current)
    return groups


def regroup_incidents(
    signals: Sequence[AnomalyRecord],
    *,
    max_transit: timedelta,
    existing: Sequence[IncidentGroup] = (),
) -> tuple[IncidentGroup, ...]:
    """Group by same run and temporal connectivity.

    New groups start at version 1.  Unchanged membership preserves identity and
    version.  Each existing identity is deterministically assigned to at most
    one successor (largest overlap, then earliest successor).  Changed retained
    groups increment once; other split successors receive stable new IDs.
    """

    if max_transit < timedelta(0):
        raise ValueError("max_transit must be non-negative")
    if len({item.signal_id for item in signals}) != len(signals):
        raise ValueError("signal IDs must be globally unique")
    if len({item.incident_id for item in existing}) != len(existing):
        raise ValueError("existing incident IDs must be unique")
    existing_signal_keys = [
        (item.run_id, signal_id) for item in existing for signal_id in item.signal_ids
    ]
    if len(existing_signal_keys) != len(set(existing_signal_keys)):
        raise ValueError("an existing signal cannot belong to multiple incidents")

    result: list[IncidentGroup] = []
    unavailable_ids = {item.incident_id for item in existing}
    for run_id in sorted({item.run_id for item in signals}):
        run_signals = tuple(item for item in signals if item.run_id == run_id)
        run_existing = tuple(item for item in existing if item.run_id == run_id)
        connected = _connected_groups(run_signals, max_transit)
        successor_ids = [tuple(sorted(item.signal_id for item in group)) for group in connected]
        assigned: dict[int, list[IncidentGroup]] = {index: [] for index in range(len(connected))}

        for prior in sorted(run_existing, key=lambda item: item.incident_id):
            prior_set = set(prior.signal_ids)
            candidates = [
                (
                    len(prior_set.intersection(signal_ids)),
                    connected[index][0].window_start,
                    signal_ids,
                    index,
                )
                for index, signal_ids in enumerate(successor_ids)
                if prior_set.intersection(signal_ids)
            ]
            if candidates:
                # Maximal overlap retains ownership; temporal/ID order breaks ties.
                winner = min(candidates, key=lambda item: (-item[0], item[1], item[2]))
                assigned[winner[3]].append(prior)

        for index, group in enumerate(connected):
            signal_ids = successor_ids[index]
            signal_set = set(signal_ids)
            owners = tuple(assigned[index])
            exact = next((item for item in owners if set(item.signal_ids) == signal_set), None)
            if exact is not None and len(owners) == 1:
                incident_id = exact.incident_id
                version = exact.version
            elif owners:
                incident_id = min(item.incident_id for item in owners)
                version = max(item.version for item in owners) + 1
            else:
                incident_id = _stable_new_id(run_id, signal_ids, unavailable_ids)
                version = 1
            unavailable_ids.add(incident_id)
            result.append(
                IncidentGroup(
                    incident_id=incident_id,
                    run_id=run_id,
                    version=version,
                    window_start=min(item.window_start for item in group),
                    window_end=max(item.window_end for item in group),
                    signal_ids=signal_ids,
                )
            )
    return tuple(sorted(result, key=lambda item: (item.run_id, item.window_start, item.incident_id)))
