#!/usr/bin/env python3
"""Describe saved generation traces, without model calls. Rates are percentages.

late_hollow_pct is a length proxy (<65 stripped characters, counselor T16–T30).
early_core_notes_retained sums notes still present at T30 (every kind/status,
origin T1–T10); its denominator and per-dialogue mean use observed T30 snapshots.
Skill source percentages use load events, including both sources on the same turn.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from counselor.proposal_routing import proposal_streaks
from runtime.session_farewell import check_early_goodbye
from storage.batch_store import read_document, SCHEMA

PATTERNS = {
    'abstract_meta': r'확인\s*루프|메커니즘|프레이밍|봉인의\s*외곽선|경계의\s*층위|메타인지|필터\s*작동',
    'somatic': r'몸의?\s*감각|손끝|가슴이?\s*(?:답답|조이|뛰)|숨이?\s*(?:막히|막혀|가빠)|호흡|어깨.{0,6}긴장',
    'binary_options': r'두\s*가지.{0,30}(?:중|선택|있)|(?:아니면|혹은).{1,60}(?:까요|세요|나요|\?)|둘\s*중',
    'retreat': r'그냥\s*두(?:세요|셔도)|안\s*해도\s*돼|정할\s*필요\s*없|그거면\s*돼',
    'question': r'\?|(?:나요|까요|세요|어때요|어떠세요)\s*\?$|(?:나요|까요|어때요|어떠세요)[.\s]*$',
    'suggestion': r'해\s*보(?:면|는|세요|실)|해\s*볼(?:까|래)|해보시|어떨까요|권해|제안|해\s*보셔',
}
PATTERNS = {k:re.compile(v) for k,v in PATTERNS.items()}
BARE_CLOSING_COUNSELORS = {'P4_edit7_harness4', 'P4_neon7_harness5'}
NEW_HARNESSES = {'Q4_neon6_harness5', *BARE_CLOSING_COUNSELORS}


def is_harness(version):
    return version in NEW_HARNESSES or version.endswith(('_harness', '_harness2', '_harness3'))


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sessions(path):
    jobs = sorted(path.rglob('job.json')) if path.is_dir() else []
    if path.name == 'job.json':
        jobs = [path]
    if jobs:
        for job_path in jobs:
            job = read(job_path)
            for row in job.get('rows', []):
                if row.get('branch') not in ('provided','withheld'):
                    continue
                target = job_path.parent / (row.get('dialogue_file') or '')
                doc = read_document(target) if target.is_file() else {}
                yield row['version'], job['request']['counselor_version'], row['branch'], row, doc
        return
    for file in ([path] if path.is_file() else sorted(path.rglob('*.json'))):
        if file.name in ('memory_state.json', 'batch.json', 'model_servers.json'):
            continue
        raw = read(file)
        if not isinstance(raw, dict):
            continue
        doc = read_document(file) if raw.get('schema') == SCHEMA else raw
        session = doc.get('session', doc)
        if not isinstance(session, dict) or 'public_dialogue' not in session or 'client_version' not in session:
            continue
        branch = (session.get('compare') or {}).get('branch') or session.get('settings',{}).get('compare_memory_mode')
        if branch in ('provided', 'withheld'):
            if 'session' not in doc:
                state = file.parent/'memory_state.json'
                if not state.exists() and session.get('client_storage_dir') and session.get('session_id'):
                    state = Path(session['client_storage_dir'])/session['client_version']/session['session_id']/'memory_state.json'
                doc = dict(session=session,client_state=read(state) if state.is_file() else {})
            yield session['client_version'], session['counselor_version'], branch, {}, doc


def pct(n,d):
    return round(100*n/d, 2) if d else None


def mean(n,d):
    return round(n/d, 3) if d else None


def observe(counts, reasons, moves, row, doc):
    session = doc.get('session', {})
    public = session.get('public_dialogue', [])
    actors = Counter()
    for utterance in public:
        actor, line = utterance['role'], utterance['content']
        actors[actor] += 1
        for key, regex in PATTERNS.items():
            if key not in ('question','suggestion') or actor == 'counselor':
                counts[key] += bool(regex.search(line))
        counts['long'] += len(line) >= 300
        if actors[actor] < 25:
            try:
                bare_closing = actor == 'counselor' and session.get('counselor_version') in BARE_CLOSING_COUNSELORS
                sendoff = bare_closing or (actor == 'client' and session.get('client_version') == 'Q4_neon6_harness5')
                check_early_goodbye(line, include_sendoff=sendoff, include_bare_closing=bare_closing)
            except ValueError:
                counts['early_goodbye'] += 1
        if actor == 'counselor':
            counts['counselor_chars'] += len(line)
            if 16 <= actors[actor] <= 30:
                counts['late_observed'] += 1
                counts['late_short'] += len(line.strip()) < 65
    turns = actors['client']
    counts.update(actors)
    counts['sessions'] += 1
    target = row.get('target_turns') or session.get('planned_turns')
    status = row.get('status')
    known = bool(status or target)
    counts['known_status'] += known
    counts['complete'] += int(status=='completed' if status else bool(target and turns>=target))
    clients = (doc.get('client_state') or {}).get('records', [])
    counselors = (session.get('counselor_checkpoint') or {}).get('records', [])
    compare = session.get('compare') or {}
    branch = row.get('branch') or compare.get('branch') or session.get('settings', {}).get('compare_memory_mode')
    fork = compare.get('fork_turn', 1) if compare.get('parent_session') else 1
    if branch == 'withheld':
        counts['expected_withheld_turns'] += max(0, turns - fork + 1)
    for actor, rows, field in [('client', clients, 'private_notes'), ('counselor', counselors, 'public_clinical_notes')]:
        for record in rows:
            trace = record.get('pipeline', {})
            if actor == 'client' and record.get('turn') == 30 and 'private_notes' in record:
                counts['t30_note_sessions'] += 1
                counts['retained_at_t30'] += sum(n['origin_turn'] <= 10 for n in record['private_notes'])
            if actor == 'counselor' and 'skill_events' in trace:
                counts['skill_source_turns'] += 1
                for event in trace['skill_events']:
                    counts['source/' + event['skill_source']] += 1
            if 'compaction_triggered' in trace:
                counts[actor + '_harness_turns'] += 1
                counts[actor + '_compactions'] += int(trace['compaction_triggered'])
                for op in trace.get('note_ops', []):
                    counts[actor + '_note_' + op['op']] += 1
                for key in trace.get('loaded_skills', []):
                    counts['skill/' + key] += 1
            if actor == 'client' and branch == 'withheld' and record.get('turn', fork) >= fork:
                if 'private_notes_injected' in trace:
                    counts['audited_notes_turns'] += 1
                    counts['withheld_notes'] += trace['private_notes_injected']
        if rows and field in rows[-1]:
            for note in rows[-1][field]:
                counts[actor + '_final_' + note['status']] += 1
    pipelines = [r.get('pipeline', {}) for r in clients + counselors]
    # Includes local retries. Prefer the transport log when present for independent sessions.
    attempts = doc.get('model_attempts', [])
    if attempts and not doc.get('common_prefix') and (session.get('compare') or {}).get('fork_turn',1)==1:
        calls = sum(len(a['model_calls']) for a in attempts if isinstance(a.get('model_calls'), list))
    elif pipelines and all('llm_calls' in p for p in pipelines):
        calls = sum(p['llm_calls'] for p in pipelines)
    else:
        calls = None
    if calls is not None:
        counts['calls'] += calls
        counts['call_turns'] += turns
    for r in clients:
        p = r.get('pipeline', {})
        is_common_read = (is_harness(session.get('client_version', '')) and branch == 'withheld'
                          and r.get('turn', fork) < fork)
        if isinstance(p.get('tool_calls'),list) and not is_common_read:
            counts['inspect_turns'] += 1
            counts['private_reads'] += sum(c['name']=='inspect_private_turn' for c in p['tool_calls'])
        if 'code_gate_retries' in p:
            counts['gate_turns'] += 1
            counts['gate_retries'] += p['code_gate_retries']
        decision = p.get('review_decision') or p.get('review', {}).get('decision')
        if decision in ('revise','keep'):
            counts['reviews'] += 1
            counts['revised'] += decision == 'revise'
    boards = []
    for r in counselors:
        p = r.get('pipeline', {})
        board = r.get('working_board')
        if board is None:
            board = next((s['output'] for s in p.get('stages',[]) if s.get('stage')=='working_board' and 'output' in s), {})
        if 'active_proposals' in board:
            counts['board_turns'] += 1
            for item in proposal_streaks(board, boards):
                counts['max_streak'] = max(counts['max_streak'], item['turns'])
        boards.append(board)
        if p.get('route') in ('fast','full'):
            counts[p['route']] += 1
            reasons.update(p.get('route_reasons', []))
            counts['saturated_turns'] += any(s['kind']=='proposal_tuning_saturated' for s in p.get('runtime_signals', []))
        if r.get('move'):
            moves[r['move']] += 1


def summary(key, c, reasons, moves):
    client, counselor, branch = key
    n = c['fast'] + c['full']
    utterances = c['client'] + c['counselor']
    audit_turns = c['expected_withheld_turns'] if is_harness(client) else c['client']
    if branch == 'withheld':
        check = ('violation' if c['private_reads'] else
                 'verified_zero' if c['inspect_turns'] and c['inspect_turns']==audit_turns else 'incomplete_trace')
    else:
        check = 'not_applicable'
    extra = {}
    if c['late_observed']:
        extra['late_hollow_pct'] = pct(c['late_short'], c['late_observed'])
        extra['late_counselor_turns'] = c['late_observed']
    if c['t30_note_sessions']:
        extra['early_core_notes_retained'] = c['retained_at_t30']
        extra['early_core_note_sessions'] = c['t30_note_sessions']
        extra['early_core_notes_mean'] = mean(c['retained_at_t30'], c['t30_note_sessions'])
    if c['skill_source_turns']:
        sources = {key:c['source/' + key] for key in ('model_tool', 'auto_hybrid')}
        extra['skill_source_counts'] = sources
        extra['skill_source_pct'] = {key:pct(n, sum(sources.values())) for key,n in sources.items()}
    if is_harness(client) or is_harness(counselor):
        for actor in ('client', 'counselor'):
            if c[actor + '_harness_turns']:
                extra[actor + '_compactions'] = c[actor + '_compactions']
                extra[actor + '_note_ops'] = {op:c[actor + '_note_' + op] for op in ('add','update','resolve')}
                extra[actor + '_final_notes'] = {s:c[actor + '_final_' + s] for s in ('active','resolved')}
        extra['skill_usage_pct'] = {k[6:]:pct(v,c['counselor_harness_turns']) for k,v in c.items() if k.startswith('skill/')}
        if branch == 'withheld':
            extra['withheld_private_notes_injected'] = c['withheld_notes'] if c['audited_notes_turns'] else None
            extra['withheld_notes_check'] = ('violation' if c['withheld_notes'] else 'verified_zero'
                if c['audited_notes_turns'] and c['audited_notes_turns'] == c['expected_withheld_turns'] else 'incomplete_trace')
    return dict(client=client, counselor=counselor, branch=branch, sessions=c['sessions'],
                completion_pct=pct(c['complete'],c['known_status']), mean_turns=mean(c['client'],c['sessions']),
                calls_per_turn=mean(c['calls'],c['call_turns']), fast_pct=pct(c['fast'],n), full_pct=pct(c['full'],n),
                routed_turns=n, route_reasons=dict(reasons), saturated_turns=c['saturated_turns'] if n else None,
                max_proposal_streak=c['max_streak'] if c['board_turns'] else None,
                code_gate_retries=c['gate_retries'] if c['gate_turns'] else None, review_revise_pct=pct(c['revised'],c['reviews']),
                private_reads_per_turn=mean(c['private_reads'],c['inspect_turns']), private_reads=c['private_reads'] if c['inspect_turns'] else None,
                withheld_private_check=check, private_trace_turns=c['inspect_turns'], client_turns=c['client'],
                **{key+'_pct':pct(c[key],utterances) for key in ('abstract_meta','somatic','binary_options','retreat','long')},
                early_goodbyes=c['early_goodbye'], counselor_mean_chars=mean(c['counselor_chars'],c['counselor']),
                moves=dict(moves), move_pct={m:pct(v,sum(moves.values())) for m,v in moves.items()},
                question_pct=pct(c['question'],c['counselor']), suggestion_pct=pct(c['suggestion'],c['counselor']), **extra)


def diagnose(path):
    counts, reasons, moves = (defaultdict(Counter) for _ in range(3))
    for client, counselor, branch, row, doc in sessions(path):
        key = client, counselor, branch
        observe(counts[key], reasons[key], moves[key], row, doc)
    if not counts:
        raise ValueError('제공·미제공 세션이나 배치 행이 없습니다.')
    groups = [summary(k, counts[k], reasons[k], moves[k]) for k in sorted(counts)]
    comparisons = []
    for client, counselor in sorted({k[:2] for k in counts}):
        pair = {r['branch']:r for r in groups if (r['client'],r['counselor'])==(client,counselor)}
        if len(pair)==2:
            a,b = pair['provided'],pair['withheld']
            delta = {k:round(a[k]-b[k],3) if a[k] is not None and b[k] is not None else None
                     for k in ('question_pct','suggestion_pct','counselor_mean_chars')}
            comparisons.append(dict(client=client,counselor=counselor,provided_minus_withheld=delta))
    return dict(groups=groups,comparisons=comparisons)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path)
    parser.add_argument('--json-out',type=Path)
    args = parser.parse_args(argv)
    result = diagnose(args.batch)
    print('지표\t' + '\t'.join(f"{r['client']} × {r['counselor']} ({r['branch']})" for r in result['groups']))
    for k in dict.fromkeys(k for r in result['groups'] for k in list(r)[3:]):
        print(k, *['N/A' if r.get(k) is None else json.dumps(r[k],ensure_ascii=False) for r in result['groups']], sep='\t')
    for diff in result['comparisons']:
        print('제공−미제공',json.dumps(diff,ensure_ascii=False))
    if args.json_out:
        args.json_out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n', encoding='utf-8')
    return int(any(r['branch']=='withheld' and (r['private_reads'] or r.get('withheld_private_notes_injected')) for r in result['groups']))


if __name__ == '__main__':
    raise SystemExit(main())
