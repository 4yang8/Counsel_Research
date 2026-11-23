"""One counselor turn per independent trial; use production transport, schemas and memo transitions."""
import argparse
import copy
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from app import server
from counselor.P3rs.runtime import record
from counselor.rs_variants import process_ids, runtime
from runtime import paired_lab
from runtime.experiment_schema import obj, TEXT, validate

VERSION = "P3rs_ledger"
PROMPTS = {p.stem: p.read_text() for p in (HERE / "prompts").glob("*.md")}
CASES = json.loads((HERE / "checkpoints.json").read_text())
DECISION = obj(next_step=TEXT, agreed_scope=TEXT, open_point=TEXT)
TRIAL = ContextVar("trial")
ORIGINAL_CALL = runtime.call


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def session(case, arm):
    bundle = {k: PROMPTS[k] for k in ("system", "ledger", "user")}
    if arm != "baseline":
        bundle["system"] += "\n" + PROMPTS["rule"]
    if arm == "structured":
        bundle["ledger"] += "\n" + PROMPTS["rule"] + "\n" + PROMPTS["planning"]
    public, records, pending, unchecked, events = [], [], [], [], []
    for move, speech, reply, _private in case["turns"]:
        interventions = [{"kind": move, "quote": speech}] if move in ("task", "interpret", "suggest") else []
        target = len(records) if move == "check_in" else 0
        updates = []
        if records and records[-1]["move"] == "check_in":
            previous = events[-1]
            evidence = [{"turn": len(records), "role": "client", "quote": public[-1]["content"]}]
            updates.append(dict(event_turn=previous["event_turn"], status="answered",
                                public_response=public[-1]["content"], confirmed_response="내담자가 느낌이 남는다는 부분에 동의함",
                                related_topics=[], next_action="finish", evidence=evidence, question_updates=[],
                                new_questions=[], question_closures=[dict(question_id=q["question_id"],
                                reason="어느 부분에 동의하는지 답했다.", evidence=evidence) for q in previous["question_items"]]))
        parsed = dict(move=move, utterance=speech, marker=runtime.EMPTY_MARKER, rupture_turn=0, check_turn=target,
                      reaction_check={"kind": "check_in" if target else "none", "target_turn": target},
                      interventions=interventions, followup_updates=updates)
        row, pending, unchecked = record(parsed, public, pending, unchecked)
        events = process_ids.finish(events, parsed, public)
        records.append(row)
        public.extend([{"role": "counselor", "content": speech}, {"role": "client", "content": reply}])
    return dict(counselor_version=VERSION, public_dialogue=public,
                settings=dict(counselor_version=VERSION, counselor_system_prompt=bundle["system"], rs_prompt_bundle=bundle),
                counselor_checkpoint=dict(version=VERSION, records=records, pending=pending, unchecked=unchecked, events=events))


def constrain_updates(schema, phase, events, limit_patches=False):
    """Restrict patch targets to the public memo at this stage; keep production validation."""
    schema = copy.deepcopy(schema)
    rows = schema["properties"]["updates" if phase == "ledger" else "followup_updates"]
    if not events:
        rows["maxItems"] = 0
        return schema
    if limit_patches:
        # Each existing event accepts at most one patch in this stage.
        rows["maxItems"] = min(rows["maxItems"], len(events))
    fields = rows["items"]["properties"]
    fields["event_turn"] = {**fields["event_turn"], "enum": [event["event_turn"] for event in events]}
    open_ids = [q["question_id"] for e in events for q in e["question_items"] if q["status"] == "open"]
    for key in ("question_updates", "question_closures"):
        if open_ids:
            question = fields[key]["items"]["properties"]
            question["question_id"] = {**question["question_id"], "enum": open_ids}
        else:
            fields[key]["maxItems"] = 0
    return schema


def experimental_call(config, backend, build, emit, cancelled, system, user, schema, phase, **kwargs):
    """Only the experimental ledger has an extra field. Main sees the resulting decision."""
    arm, result = TRIAL.get()
    if config.get("memo_guard"):
        schema = constrain_updates(schema, phase, kwargs["feedback_data"]["events"], config.get("limit_patches", False))
    if arm == "structured":
        if phase == "ledger":
            schema = copy.deepcopy(schema)
            schema["properties"]["decision"] = DECISION
            schema["required"].append("decision")
        elif phase == "main":
            user += "\n\n이번 행동 판단\n" + json.dumps(result["decision"], ensure_ascii=False)
    parsed, usage = ORIGINAL_CALL(config, backend, build, emit, cancelled, system, user, schema, phase, **kwargs)
    if arm == "structured" and phase == "ledger":
        validate(parsed, schema)
        result["decision"] = parsed.pop("decision")
    return parsed, usage


def trial(config, folder, case, arm, rep):
    result = dict(case=case["id"], arm=arm, rep=rep, calls=[])
    token = TRIAL.set((arm, result))
    def emit(kind, **data):
        if kind != "agent_event":
            return
        event = data["event"]
        if event["type"] == "request":
            payload = event["payload"]
            encoded = json.dumps(payload, ensure_ascii=False)
            forbidden = [t[3] for t in case["turns"]] + [case["expect"]]
            if any(s in encoded for s in forbidden):
                raise ValueError("private/evaluator field in model payload")
            result["calls"].append(dict(stage=data["agent_id"], payload=payload))
        elif event["type"] == "chunk":
            call = result["calls"][-1]
            for choice in event["data"].get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta", {})
                for key, value in (("response", delta.get("content")), ("reasoning", delta.get("reasoning_content") or delta.get("reasoning"))):
                    if value:
                        call[key] = call.get(key, "") + value
                if choice.get("finish_reason"):
                    call["finish_reason"] = choice["finish_reason"]
        elif event["type"] == "done":
            result["calls"][-1].update({k: event[k] for k in ("response", "reasoning", "finish_reason")})
    try:
        utterance, cp, usage = paired_lab.counselor_step(config, session(case, arm), server, server.build_payload,
                                                          emit, lambda: False)
        result.update(utterance=utterance, move=cp["records"][-1]["move"], updated_events=cp["events"], usage=usage)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        TRIAL.reset(token)
    dump(folder / f"{case['id']}__{arm}__{rep}.json", result)
    return {k: v for k,v in result.items() if k in ("case","arm","rep","utterance","move","error")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--dataset", choices=["original", "five_pairs", "task_A_clarified"], default="original")
    ap.add_argument("--cases", nargs="+", help="IDs within the selected dataset (default: all)")
    ap.add_argument("--memo-guard", action="store_true", help="constrain memo patches to currently legal IDs")
    ap.add_argument("--limit-patches", action="store_true", help="also cap memo patches by number of existing events")
    ap.add_argument("--arms", nargs="+", choices=["baseline","rule","structured"], default=["baseline","rule","structured"])
    args = ap.parse_args()
    if args.limit_patches and not args.memo_guard:
        ap.error("--limit-patches requires --memo-guard")
    if min(args.repeats, args.workers) <= 0:
        ap.error("repeats and workers must be positive")
    config = server.read_config(ROOT / "config/app.json")
    config.update(vllm_url=args.url, model=args.model, memo_guard=args.memo_guard, limit_patches=args.limit_patches)
    folder = HERE / "results" / datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    cases = CASES if args.dataset == "original" else json.loads((HERE / "five_pairs.json").read_text())
    if args.dataset == "task_A_clarified":
        cases = [case for case in cases if case["id"] == "task_A"]
        cases[0]["turns"][-1][2] = "메모는 지금 제가 혼자 볼게요. 보면서 뭘 해보면 돼요?"
    if args.cases and set(args.cases) - {case["id"] for case in cases}:
        ap.error("unknown checkpoint for this dataset")
    selected = [case for case in cases if not args.cases or case["id"] in args.cases]
    jobs = [(case,arm,i+1) for case in selected for arm in args.arms for i in range(args.repeats)]
    random.Random(1121).shuffle(jobs)
    for case in selected:
        session(case, "baseline")
    dump(folder / "manifest.json", dict(settings=vars(args),generation=config["generation"],prompts=PROMPTS,checkpoints=selected,memo_guard_revision="id_only" if args.memo_guard else None))
    print(folder, flush=True)
    results = []
    with patch.object(runtime,"call",experimental_call), ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = [pool.submit(trial, config, folder, *job) for job in jobs]
        for future in as_completed(tasks):
            row = future.result()
            results.append(row)
            print(len(results), "/", len(tasks), row["case"], row["arm"], row.get("error",row.get("utterance")),flush=True)
    dump(folder / "summary.json", sorted(results,key=lambda r:(r["case"],r["arm"],r["rep"])))
    return int(any("error" in r for r in results))

if __name__ == "__main__":
    sys.exit(main())
