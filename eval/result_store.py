"""One durable JSON per dialogue; call scratch files stay outside the results tree."""
from functools import lru_cache
from pathlib import Path
import re
import threading

from data import read, write, packet

_guard = threading.Lock()
_locks = {}


def lock_for(path):
    with _guard:
        return _locks.setdefault(str(path.resolve()), threading.Lock())


@lru_cache(maxsize=4)
def manifest_at(run):
    # Manifest inputs/prompts are immutable during judging; avoid rereading all
    # frozen dialogues on every model call (especially on shared filesystems).
    return _primed[run] if run in _primed else read(Path(run)/'manifest.json')


def documents(run, manifest):
    return manifest['documents'] if manifest.get('format_version', 1) >= 2 else read(Path(run)/'normalized.json')


@lru_cache(maxsize=4)
def document_index(run):
    return {d['id']:d for d in documents(run, manifest_at(run))}


def safe(value):
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(value))[:120] or 'item'


def initialize(run, manifest, docs, progress=None):
    run=Path(run)
    paths={}
    sizes = {}
    for task in manifest['tasks']:
        kinds = sizes.setdefault(task['document'], {})
        kinds[task['kind']] = max(kinds.get(task['kind'],0), task['repeat']+1)
    if progress: progress(0,len(docs)+1)
    for index,d in enumerate(docs,1):
        folder=f'{safe(d["counselor"])}__{safe(d["client"])}__{safe(d["batch"])}'
        relative=f'{folder}/{safe(d["profile"])}__{safe(d["branch"])}__{d["id"]}.json'
        paths[d['id']]=relative
        metadata={k:d[k] for k in ('id','batch','client','counselor','profile','branch','session','fork_turn','total_turns','planned_turns','observed_counselor_turns','generation_complete','generation_status','sources') if k in d}
        write(run/relative, {'format_version':2,'rubric_version':manifest.get('rubric_version'),'document':metadata,
              'agent':manifest['config'].get('agent','codex'),'model':manifest['config']['model'],'effort':manifest['config']['effort'],
              'evaluations':{k:[{'status':'pending'} for _ in range(n)] for k,n in sizes.get(d['id'], {}).items()}})
        if progress: progress(index,len(docs)+1)
    for task in manifest['tasks']:
        task['result_file']=paths[task['document']]
    manifest.update(format_version=2, documents=docs)
    write(run/'manifest.json',manifest)
    from output_layout import write_targets
    write_targets(run,manifest,docs)
    if progress: progress(len(docs)+1,len(docs)+1)
    _primed.clear();manifest_at.cache_clear();document_index.cache_clear()


def input_packet(run, task):
    if 'result_file' in task:
        doc=document_index(str(Path(run).resolve()))[task['document']]
        if task['kind'] in ('scope','scope_strict'):
            from scope_analysis import input_packet as scope_packet
            return scope_packet(doc,task)
        if task['kind'].startswith('area5_'):
            from area5 import input_packet as whole_packet
            payload = whole_packet(doc,task)
            if task.get('depends_on'):
                tasks = manifest_at(str(Path(run).resolve()))['tasks']
                dependency = next(t for t in tasks if t['id'] == task['depends_on'])
                state = task_state(run,dependency)
                if state['status'] != 'completed':
                    raise ValueError('고정 앵커 추출 미완료')
                from area5_schema import GROUPS
                payload['fixed_anchors'] = {k:state['result'][k] for k in GROUPS.values()}
            return payload
        if task['kind'].startswith('area6_'):
            from area6 import input_packet as pair_packet
            return pair_packet(document_index(str(Path(run).resolve())), task)
        if task['kind'].startswith('area_final_'):
            from area_final import PAIR_KINDS, pair_input_packet, single_input_packet
            if task['kind'] in PAIR_KINDS:
                return pair_input_packet(document_index(str(Path(run).resolve())), task)
            payload = single_input_packet(doc, task)
            if task.get('depends_on'):
                tasks = manifest_at(str(Path(run).resolve()))['tasks']
                dependency = next(t for t in tasks if t['id'] == task['depends_on'])
                state = task_state(run, dependency)
                if state['status'] != 'completed':
                    raise ValueError('고정 앵커 추출 미완료')
                from area_final_schema import PUBLIC_KIND_CONFIG
                active_groups = PUBLIC_KIND_CONFIG[task['kind']][0]
                payload['fixed_anchors'] = {k: state['result'][k] for k in active_groups.values()}
            return payload
        if task['kind'] in ('real','real_strict'):
            from real import input_packet as real_packet
            return real_packet(doc,task)
        if task['kind'] in ('anchors','trajectory') or task['kind'].startswith(('a3_','core_')):
            if task['kind'].startswith('core_'):
                from core import input_packet as area2_packet
            elif task['kind'].startswith('a3_'):
                from area3 import input_packet as area2_packet
            else:
                from area2 import input_packet as area2_packet
            anchor_result=None
            if task.get('depends_on'):
                manifest=manifest_at(str(Path(run).resolve()))
                dependency=next(t for t in manifest['tasks'] if t['id']==task['depends_on'])
                state=task_state(run,dependency)
                if state.get('status')!='completed':
                    raise ValueError('Anchor selection is not completed; branch tracking is blocked')
                anchor_result=state['result']
            return area2_packet(doc,task,anchor_result)
        return packet(doc,task['kind'],task['id'])
    return read(Path(run)/'packets'/f'{task["id"]}.json')


def task_state(run, task):
    if 'result_file' in task:
        return read(Path(run)/task['result_file'])['evaluations'][task['kind']][task['repeat']]
    base=Path(run)/'judgments'/task['id']
    state=read(base/'status.json') if (base/'status.json').exists() else {'status':'pending'}
    if (base/'result.json').exists():state['result']=read(base/'result.json')
    return state


def save_task(run, task, value):
    if 'result_file' not in task:
        raise ValueError('Legacy evaluation: start a new run for compact dialogue results.')
    path=Path(run)/task['result_file']
    # A run-level process lock excludes other runners. This per-dialogue lock
    # prevents public/private or repeat threads from overwriting each other.
    with lock_for(path):
        result=read(path)
        result['evaluations'][task['kind']][task['repeat']]=value
        write(path,result)


def prime_inputs(run, manifest):
    """Load a local frozen manifest once before starting parallel judges."""
    key=str(Path(run).resolve())
    manifest_at.cache_clear(); document_index.cache_clear()
    # Cache functions normally read once; prime via explicit in-memory overrides.
    _primed.clear()
    _primed[key]=manifest
    document_index(key)

_primed={}
