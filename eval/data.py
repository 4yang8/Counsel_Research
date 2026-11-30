"""Read-only adapter for committed compare-fork dialogue snapshots. No simulator imports."""
import hashlib
import copy
import fcntl
from contextlib import ExitStack
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def discover(root, counselors=(), clients=(), batches=(), storage_roots=None, allow_partial=False, progress=None):
    """Latest by creation time, per counselor/client pair, never by file mtime.

    Strict mode requires completed batches. Partial mode selects compare batches
    regardless of job status; extraction validates each committed dialogue.
    """
    candidates, excluded = defaultdict(list), []
    found_ids = set()
    paths = {p.resolve() for storage in (storage_roots or [root / 'runs'])
             for p in [*(Path(storage) / 'profile_batches').glob('*/job.json'), *(Path(storage) / 'batches').glob('*/*/job.json')]}
    if progress: progress(0,len(paths))
    for path_index,path in enumerate(sorted(paths),1):
        job = read(path)
        if progress: progress(path_index,len(paths))
        bid = job['id']
        found_ids.add(bid)
        if batches and bid not in batches:
            continue
        counselor = job.get('request', {}).get('counselor_version')
        versions = job.get('versions', [])
        if counselors and counselor not in counselors:
            continue
        if clients and not set(clients).intersection(versions):
            continue
        reason = None
        if job.get('mode') != 'compare':
            reason = 'unsupported_mode: currently compare-fork only'
        elif not allow_partial and (job.get('status') != 'completed' or not job.get('rows') or any(r.get('status') != 'completed' for r in job['rows'])):
            reason = 'incomplete_or_failed'
        elif len(versions) != 1 or not counselor:
            reason = 'ambiguous_version'
        if reason:
            excluded.append({'batch': bid, 'reason': reason})
            continue
        stamp = datetime.fromisoformat(job['created_at']).timestamp()
        candidates[(counselor, versions[0])].append((stamp, bid, path, job))
    missing = set(batches) - found_ids
    if missing:
        raise ValueError('Unknown batch IDs: ' + ', '.join(sorted(missing)))
    selected = []
    for key, items in sorted(candidates.items()):
        items.sort(key=lambda x: (x[0], x[1]), reverse=True)
        chosen = items if batches else items[:1]
        for _, _, path, job in chosen:
            selected.append((path, job))
        for _, bid, _, _ in ([] if batches else items[1:]):
            excluded.append({'batch': bid, 'reason': 'older_for_same_version_pair'})
    if batches:
        chosen_ids = {j['id'] for _, j in selected}
        if set(batches) != chosen_ids:
            raise ValueError('Explicit batches are not all eligible: ' + str(excluded))
    if not selected:
        raise ValueError('No eligible compare batches match the filters.')
    return selected, excluded



def read_compact(path):
    prefixes=('session.public_dialogue','session.steps','session.counselor_checkpoint.records','client_state.records','client_state.public_dialogue')
    def at(value,dotted):
        for key in dotted.split('.'):
            if not isinstance(value,dict):return None
            value=value.get(key)
        return value
    def put(value,dotted,data):
        keys=dotted.split('.')
        for key in keys[:-1]:value=value.setdefault(key,{})
        value[keys[-1]]=data
    path=Path(path);doc=json.loads(path.read_text(encoding='utf-8'))
    if doc.get('schema')!='counsel_batch_dialogue_v1':raise ValueError('지원하지 않는 대화 저장 형식')
    texts=doc.pop('text_catalog',{})
    def restore_text(value):
        if isinstance(value,dict):
            if set(value)=={'$text'}:return texts[value['$text']]
            return {k:restore_text(v) for k,v in value.items()}
        if isinstance(value,list):return [restore_text(v) for v in value]
        return value
    doc=restore_text(doc)
    catalog=doc.pop('request_catalog',{})
    def restore(value):
        if isinstance(value,dict):
            if set(value)=={'$request'}:return copy.deepcopy(catalog[value['$request']])
            return {k:restore(v) for k,v in value.items()}
        if isinstance(value,list):return [restore(v) for v in value]
        return value
    doc=restore(doc)
    shared=doc.get('common_prefix')
    if shared:
        name=shared['file']
        if Path(name).name!=name or name==path.name:raise ValueError('공통 대화 참조 경로 오류')
        parent=path.parent/name
        raw=json.loads(parent.read_text(encoding='utf-8'))
        if raw.get('common_prefix'):raise ValueError('공통 대화에 재귀 참조가 있습니다.')
        base=read_compact(parent)
        for key,n in shared['lengths'].items():
            prior=at(base,key);tail=at(doc,key)
            if key not in prefixes or not isinstance(n,int) or n<0 or not isinstance(prior,list) or len(prior)<n or not isinstance(tail,list):
                raise ValueError('공통 구간 복원 오류')
            put(doc,key,copy.deepcopy(prior[:n])+tail)
    return doc


def state_path(root, session, sid):
    """Follow the committed pointer, supporting old attempts and client_state.

    Never guess the newest attempt: it may be a failed or uncommitted one.
    """
    storage = Path(session['client_storage_dir'])
    if not storage.is_absolute():
        storage = root / storage
    path = storage / session['client_version'] / sid / 'memory_state.json'
    if not path.is_file():
        raise ValueError(f'Committed client state missing: {path}')
    return path


def session_data(root, row, job, storage_dir=None, allow_partial=False, job_path=None, whole_dialogue=False):
    sid = row['session_id']
    if job.get('storage_format')=='counsel_batch_dialogue_v1':
        if job_path is None:
            matches=[p for p in (Path(storage_dir or root/'runs')/'batches').glob('*/*/job.json') if read(p).get('id')==job['id']]
            if len(matches)!=1:raise ValueError('Compact batch location is ambiguous')
            job_path=matches[0]
        sp=Path(job_path).parent/row['dialogue_file']
        # Single atomic snapshot includes committed public AND private state.
        session_raw=sp.read_bytes();doc=read_compact(sp)
        if sp.read_bytes()!=session_raw:raise ValueError('Source changed during snapshot: '+sid)
        session,state=doc['session'],doc['client_state']
        sources=[(sp,session_raw)]
        if doc.get('common_prefix'):
            cp=sp.parent/doc['common_prefix']['file'];sources.append((cp,cp.read_bytes()))
    else:
        sp = (Path(storage_dir) if storage_dir else root / 'runs') / 'paired' / sid / 'session.json'
        # Share the generator's existing state lock while snapshotting both files.
        # No lock file is created; legacy layouts use the byte-stability check.
        with ExitStack() as stack:
            lock_path = sp.parent / '.client_state.lock'
            if lock_path.is_file():
                lock = stack.enter_context(lock_path.open('rb'))
                fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
            for attempt in range(3):
                try:
                    session_raw = sp.read_bytes()
                    session = json.loads(session_raw)
                    mp = state_path(root, session, sid)
                    state_raw = mp.read_bytes()
                    if sp.read_bytes() != session_raw or mp.read_bytes() != state_raw:
                        raise ValueError('Source changed during snapshot: ' + sid)
                    state = json.loads(state_raw)
                    break
                except (OSError, ValueError):
                    if attempt == 2:
                        raise
        sources=[(sp,session_raw),(mp,state_raw)]
    n, total = int(job['options']['fork_turn']), int(job['options']['turns'])
    if (session['client_version'] != row['version'] or
            session['counselor_version'] != job['request']['counselor_version'] or
            session.get('compare', {}).get('branch') != row['branch'] or
            session['compare']['fork_turn'] != n):
        raise ValueError(f'Session/batch metadata mismatch: {sid}')
    public = session['public_dialogue']
    planned = total
    if not allow_partial and len(public) != 2 * planned:
        raise ValueError(f'Expected {planned} complete turns, got {len(public)} utterances: {sid}')
    total = len(public) // 2
    if total > planned or len(public) > 2 * planned:
        raise ValueError(f'Dialogue exceeds planned turns: {sid}')
    if total < (1 if whole_dialogue else n):
        raise ValueError(f'No committed post-fork client reply: {sid}')
    trailing = None
    if len(public) % 2:
        if public[-1]['role'] != 'counselor':
            raise ValueError(f'Unexpected trailing role: {sid}')
        trailing = {'turn': total + 1, 'counselor': public[-1]['content']}
    records = {r['turn']: r for r in state['records']}
    if len(records) != len(state['records']) or set(records) != set(range(1, total + 1)):
        raise ValueError(f'Missing/duplicate client turn records: {sid}')
    turns = []
    for t in range(1, total + 1):
        c, u = public[2*t-2:2*t]
        if c['role'] != 'counselor' or u['role'] != 'client':
            raise ValueError(f'Unexpected dialogue roles: {sid}/{t}')
        r = records[t]
        if r['utterance'] != u['content'] or r['counselor_utterance'] != c['content']:
            raise ValueError(f'Public/private alignment mismatch: {sid}/{t}')
        turns.append({'turn': t, 'counselor': c['content'], 'client': u['content'], 'inner': r['inner']})
    # Align steps with the suffix of public dialogue; opening is not a step.
    steps = session.get('steps', [])
    offset = len(public) - len(steps)
    if offset < 0:
        raise ValueError(f'Too many steps: {sid}')
    aligned = []
    for i, step in enumerate(steps, start=offset):
        if step['actor'] != public[i]['role'] or step['utterance'] != public[i]['content']:
            raise ValueError(f'Step alignment mismatch: {sid}/{i}')
        aligned.append((i // 2 + 1, step))
    labels, checks, usage, coverage = Counter(), [], Counter(), Counter()
    for t, step in aligned:
        start = 1 if whole_dialogue else (n + 1 if step['actor'] == 'counselor' else n)
        if t < start:
            continue
        coverage['steps'] += 1
        if isinstance(step.get('usage'), dict):
            coverage['steps_with_usage'] += 1
            for k, v in step['usage'].items():
                if isinstance(v, (int, float)):
                    usage[k] += v
        if step['actor'] == 'counselor':
            coverage['counselor_turns'] += 1
            meta = step.get('rupture')
            if meta:
                coverage['counselor_turns_with_labels'] += 1
                labels[meta['move']] += 1
                if meta.get('marker', {}).get('found'):
                    coverage['reported_markers'] += 1
                obs = meta.get('observer')
                if obs:
                    coverage['observer_calls'] += 1
                    coverage['observer_followed'] += int(obs.get('followed') is True)
                for kind, key, flag, target_key in [('check_in', 'check', 'is_check', 'counselor_turn'), ('rupture_explore', 'explore', 'is_explore', 'client_turn')]:
                    m = meta.get(key, {})
                    if m.get(flag):
                        target = m.get(target_key)
                        memory = records.get(t, {}).get('memory_input')
                        checks.append({'turn': t, 'kind': kind, 'target': target, 'valid': m.get('valid'),
                                       'gap': m.get('gap'), 'target_injected': None if memory is None or not target else target in [x['turn'] for x in memory]})
    memory = {}
    stances = Counter()
    for t, r in records.items():
        memory[t] = None if 'memory_input' not in r else [x['turn'] for x in r['memory_input']]
        if whole_dialogue or t >= n:
            pp = r['inner'].get('private_position', {})
            if 'counselor_stance' in pp and 'stance_expression' in pp:
                coverage['client_turns_with_stance_labels'] += 1
                stances[pp['counselor_stance'] + '/' + pp['stance_expression']] += 1
    return {
        'batch': job['id'], 'created_at': job['created_at'], 'profile': row['profile_id'],
        'profile_hash': row.get('profile_hash'), 'session': sid, 'branch': row['branch'],
        'counselor': session['counselor_version'], 'client': session['client_version'],
        'fork_turn': n, 'total_turns': total, 'turns': turns,
        'trait_selections': [{'turn':t,'traits':copy.deepcopy(r.get('selected_traits'))} for t,r in sorted(records.items())],
        'planned_turns': planned, 'observed_counselor_turns': total + int(trailing is not None),
        'trailing_counselor': trailing, 'generation_complete': total == planned,
        'generation_status': row.get('status'),
        'scope': {'client_start': 1 if whole_dialogue else n, 'counselor_start': 1 if whole_dialogue else n + 1},
        'memory_input': memory,
        'code': {'labels': dict(labels), 'checks': checks, 'coverage': dict(coverage), 'stance_labels': dict(stances), 'usage': dict(usage)},
        'sources': [{'path': str(p.relative_to(root)), 'sha256': hashlib.sha256(raw).hexdigest()} for p, raw in sources],
        'prompt_hashes': {k: digest(v) for k, v in session.get('settings', {}).items() if 'prompt' in k},
    }


def extract(root, selected, max_profiles=None, allow_partial=False, progress=None, *, whole_dialogue=False, skip_unpaired=False):
    docs, batches = [], []
    total=sum(2*len(sorted({r['profile_id'] for r in j['rows']})[:max_profiles]) for _,j in selected)
    finished=0
    if progress: progress(0,total)
    for path, job in selected:
        groups = defaultdict(dict)
        for row in job['rows']:
            pid, branch = row['profile_id'], row.get('branch')
            if branch in groups[pid]:
                raise ValueError(f'Duplicate branch {pid}/{branch}')
            groups[pid][branch] = row
        ids = sorted(groups)
        if max_profiles:
            ids = ids[:max_profiles]
        skipped, batch_docs = [], []
        expected = {'provided', 'withheld'}
        if job['options'].get('compare_design') != 'independent':
            expected.add('common')
        for pid in ids:
            if not allow_partial and not skip_unpaired and set(groups[pid]) != expected:
                raise ValueError(f'Incomplete fork pair: {job["id"]}/{pid}')
            pair = []
            for branch in ('provided', 'withheld'):
                row = groups[pid].get(branch)
                try:
                    if not row or not row.get('session_id'):
                        raise ValueError('No generated branch session')
                    pair.append(session_data(root, row, job, path.parent.parent.parent, allow_partial, job_path=path, whole_dialogue=whole_dialogue))
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    missing_branch = not row or not row.get('session_id')
                    if not allow_partial and not (skip_unpaired and missing_branch):
                        raise
                    skipped.append({'profile': pid, 'branch': branch,
                                    'session': (row or {}).get('session_id'), 'reason': str(exc)})
                finally:
                    finished+=1
                    if progress: progress(finished,total)
            if len(pair) == 2 and not whole_dialogue:
                a, b = pair
                n = a['fork_turn']
                if a['turns'][:n-1] != b['turns'][:n-1] or a['turns'][n-1]['counselor'] != b['turns'][n-1]['counselor']:
                    message = f'Fork common prefix differs: {job["id"]}/{pid}'
                    if not allow_partial:
                        raise ValueError(message)
                    skipped.extend({'profile':pid, 'branch':d['branch'], 'session':d['session'], 'reason':message} for d in pair)
                    pair = []
            batch_docs.extend(pair)
        docs.extend(batch_docs)
        batches.append({'id': job['id'], 'counselor': job['request']['counselor_version'],
                        'client': job['versions'][0], 'created_at': job['created_at'],
                        'turns': job['options']['turns'], 'fork_turn': job['options']['fork_turn'],
                        'profiles': sorted({d['profile'] for d in batch_docs}),
                        'profile_hashes': {d['profile']: d['profile_hash'] for d in batch_docs},
                        'generation_status': job.get('status'), 'skipped_dialogues': skipped,
                        'n_dialogues': len(batch_docs),
                        'n_partial_dialogues': sum(not d['generation_complete'] for d in batch_docs),
                        'generation': {k: job['request'].get(k) for k in ('model','generation','thinking_mode')},
                        'source': str(path.relative_to(root)), 'sha256': file_hash(path)})
    return docs, batches


def packet(doc, kind, packet_id):
    turns = [{k: v for k, v in t.items() if k != 'inner' or kind == 'private'} for t in doc['turns']]
    if kind == 'public' and doc.get('trailing_counselor'):
        turns.append(doc['trailing_counselor'])
    result = {'packet_id': packet_id, 'scope': doc['scope'], 'turns': turns}
    if 'planned_turns' in doc:
        result['observation'] = {'planned_turns': doc['planned_turns'],
                                 'client_turns': doc['total_turns'],
                                 'counselor_turns': doc['observed_counselor_turns'],
                                 'partial': not doc['generation_complete']}
    return result
