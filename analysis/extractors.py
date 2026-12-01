"""Load batch dialogue JSONs and extract clean pure-text streams per turn."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any


SUPPORTED_STREAMS = ("inner", "episodic_index", "utterance", "withheld_content")


@dataclass
class BranchTrajectory:
    profile_id: str
    branch: str
    dialogue_file: str
    total_turns: int
    streams: dict[str, list[str]]
    turns: list[int]


@dataclass
class ProfilePair:
    profile_id: str
    provided: BranchTrajectory
    withheld: BranchTrajectory
    common_turns: int


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    if isinstance(value, list):
        parts = [_clean_text(v) for v in value]
        return ", ".join(p for p in parts if p)
    if isinstance(value, dict):
        parts = [_clean_text(v) for v in value.values()]
        return " ".join(p for p in parts if p)
    return str(value).strip()


def extract_inner_text(record: dict[str, Any]) -> str:
    """Extract pure Korean inner-state text without JSON keys or formatting noise."""
    inner = record.get("inner")
    if not isinstance(inner, dict):
        return _clean_text(inner)

    parts: list[str] = []
    appraisal = inner.get("appraisal")
    if isinstance(appraisal, dict):
        for key in ("interpretation", "immediate_feeling", "uncertainty"):
            txt = _clean_text(appraisal.get(key))
            if txt:
                parts.append(txt)

    turn_goal = inner.get("turn_goal")
    if isinstance(turn_goal, dict):
        txt = _clean_text(turn_goal.get("intention"))
        if txt:
            parts.append(txt)

    pos = inner.get("private_position")
    if isinstance(pos, dict):
        for key in ("actual_wish", "intended_message", "withheld_content", "withholding_reason"):
            txt = _clean_text(pos.get(key))
            if txt:
                parts.append(txt)

    plan = inner.get("response_plan")
    if isinstance(plan, dict):
        for key in ("action", "reason"):
            txt = _clean_text(plan.get(key))
            if txt:
                parts.append(txt)

    if not parts:
        # Fallback for any legacy/unusual inner schema: values only, never keys
        parts.append(_clean_text(inner))
    return "\n".join(p for p in parts if p)


def extract_withheld_text(record: dict[str, Any]) -> str:
    """Extract only the withheld thoughts and withholding reasons."""
    inner = record.get("inner")
    if not isinstance(inner, dict):
        return ""
    pos = inner.get("private_position")
    if not isinstance(pos, dict):
        return ""
    parts = [
        _clean_text(pos.get("withheld_content")),
        _clean_text(pos.get("withholding_reason")),
    ]
    return "\n".join(p for p in parts if p)


def extract_episodic_index_text(record: dict[str, Any]) -> str:
    """Extract private memory index text without duplicating verbatim utterance."""
    ep = record.get("episodic_index")
    if not isinstance(ep, dict):
        return _clean_text(ep)

    parts: list[str] = []
    private_gist = _clean_text(ep.get("private_gist"))
    if private_gist:
        parts.append(private_gist)

    tags = ep.get("tags")
    if isinstance(tags, list):
        clean_tags = [_clean_text(t) for t in tags if _clean_text(t)]
        if clean_tags:
            parts.append(", ".join(clean_tags))

    if not parts:
        public_gist = _clean_text(ep.get("public_gist"))
        if public_gist:
            parts.append(public_gist)
    return "\n".join(parts)


def extract_utterance_text(record: dict[str, Any]) -> str:
    return _clean_text(record.get("utterance"))


def extract_stream_text(record: dict[str, Any], stream: str) -> str:
    if stream == "inner":
        return extract_inner_text(record)
    if stream == "episodic_index":
        return extract_episodic_index_text(record)
    if stream == "utterance":
        return extract_utterance_text(record)
    if stream == "withheld_content":
        return extract_withheld_text(record)
    raise ValueError(f"Unsupported stream: {stream}. Expected one of {SUPPORTED_STREAMS}")


def _parse_dialogue_file(
    dialogue_path: Path,
    profile_id: str,
    branch: str,
    streams: list[str],
) -> BranchTrajectory:
    with dialogue_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    records = (data.get("client_state") or {}).get("records") or []
    records = sorted(records, key=lambda r: int(r.get("turn", 0)))

    extracted: dict[str, list[str]] = {s: [] for s in streams}
    turns: list[int] = []
    for idx, rec in enumerate(records, start=1):
        turns.append(int(rec.get("turn", idx)))
        for s in streams:
            txt = extract_stream_text(rec, s)
            # Keep non-empty placeholder only when an optional sub-field is blank
            extracted[s].append(txt if txt else "(없음)")

    return BranchTrajectory(
        profile_id=profile_id,
        branch=branch,
        dialogue_file=dialogue_path.name,
        total_turns=len(records),
        streams=extracted,
        turns=turns,
    )


def discover_combos(batch_dir: Path) -> list[str]:
    combos: list[str] = []
    if not batch_dir.is_dir():
        return combos
    for child in sorted(batch_dir.iterdir()):
        if child.is_dir() and (child / "job.json").is_file():
            combos.append(child.name)
    return combos


def load_combo_pairs(
    combo_dir: Path,
    streams: list[str],
    profiles_filter: list[str] | None = None,
    include_incomplete: bool = False,
    min_turns: int = 10,
) -> tuple[list[ProfilePair], list[dict[str, Any]]]:
    """Load paired (provided, withheld) trajectories for a single batch combo."""
    job_path = combo_dir / "job.json"
    if not job_path.is_file():
        raise FileNotFoundError(f"job.json not found in {combo_dir}")

    with job_path.open("r", encoding="utf-8") as fh:
        job = json.load(fh)

    items = None
    for val in job.values():
        if isinstance(val, list) and val and isinstance(val[0], dict) and "dialogue_file" in val[0]:
            items = val
            break
    if not items:
        raise ValueError(f"Could not locate dialogue items list in {job_path}")

    by_profile: dict[str, dict[str, dict[str, Any]]] = {}
    for item in items:
        pid = str(item.get("profile_id", ""))
        br = str(item.get("branch", ""))
        if not pid or br not in ("provided", "withheld"):
            continue
        if profiles_filter and pid not in profiles_filter:
            continue
        by_profile.setdefault(pid, {})[br] = item

    pairs: list[ProfilePair] = []
    skipped: list[dict[str, Any]] = []

    for pid in sorted(by_profile):
        branches = by_profile[pid]
        if "provided" not in branches or "withheld" not in branches:
            skipped.append({"profile_id": pid, "reason": "missing_branch"})
            continue

        p_item = branches["provided"]
        w_item = branches["withheld"]
        if not include_incomplete:
            bad = [
                f"{b}:{it.get('status')}"
                for b, it in (("provided", p_item), ("withheld", w_item))
                if it.get("status") != "completed"
            ]
            if bad:
                skipped.append({"profile_id": pid, "reason": "incomplete_status", "detail": ", ".join(bad)})
                continue

        p_path = combo_dir / p_item["dialogue_file"]
        w_path = combo_dir / w_item["dialogue_file"]
        if not p_path.is_file() or not w_path.is_file():
            skipped.append({"profile_id": pid, "reason": "missing_dialogue_file"})
            continue

        p_traj = _parse_dialogue_file(p_path, pid, "provided", streams)
        w_traj = _parse_dialogue_file(w_path, pid, "withheld", streams)
        common_turns = min(p_traj.total_turns, w_traj.total_turns)
        if common_turns < min_turns:
            skipped.append(
                {
                    "profile_id": pid,
                    "reason": "below_min_turns",
                    "detail": f"provided={p_traj.total_turns}, withheld={w_traj.total_turns}, min_turns={min_turns}",
                }
            )
            continue

        pairs.append(
            ProfilePair(
                profile_id=pid,
                provided=p_traj,
                withheld=w_traj,
                common_turns=common_turns,
            )
        )

    return pairs, skipped
