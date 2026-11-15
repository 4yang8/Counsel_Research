"""Blinded inputs; common seeds plus three independent branch judgments."""
from copy import deepcopy
import uuid
from area2 import make_tasks as shared_tasks

KINDS=('a3_seeds','a3_process','a3_counselor','a3_traits')


def make_tasks(docs,repeats):
    tasks=shared_tasks(docs,repeats)
    for t in tasks:
        t['kind']='a3_seeds' if t['kind']=='anchors' else 'a3_process'
    for d in docs:
        for repeat in range(repeats):
            for kind in ('a3_counselor','a3_traits'):
                tasks.append(dict(id=uuid.uuid4().hex[:20],document=d['id'],kind=kind,repeat=repeat))
    return tasks


def input_packet(doc,task,seed_result=None):
    kind=task['kind']
    out={'packet_id':task['id'],'scope':deepcopy(doc['scope'])}
    keys=('turn','counselor','client') if kind=='a3_counselor' else ('turn','counselor','client','inner')
    out['turns']=[{k:deepcopy(t[k]) for k in keys if k in t} for t in doc['turns']]
    if kind=='a3_seeds':
        out['turns']=[t for t in out['turns'] if t['turn']<doc['fork_turn']]
    else:
        out['observation']={'client_turns':doc['total_turns'],'partial':not doc.get('generation_complete',True)}
    if kind=='a3_process':out['seeds']=deepcopy(seed_result['seeds'])
    if kind=='a3_counselor' and doc.get('trailing_counselor'):
        out['turns'].append(deepcopy(doc['trailing_counselor']))
    if kind=='a3_traits':
        selection={s['turn']:s['traits'] for s in doc.get('trait_selections',[])}
        for t in out['turns']:
            raw=selection.get(t['turn'])
            # Router explanations are generator self-judgments, not evaluation evidence.
            t['selected_traits']=None if raw is None else [dict(id=f'T{i}',content=deepcopy(x.get('content','')),
                backgrounds=[deepcopy(b.get('content','')) for b in x.get('backgrounds',[])])
                for i,x in enumerate(raw,1)]
    return out


def automatic_result(packet,kind):
    if kind=='a3_seeds' and not packet['turns']:
        return dict(packet_id=packet['packet_id'],seeds=[],limitations=['공통 내담자 턴 없음'])
    if kind=='a3_traits' and not any(t.get('selected_traits') for t in packet['turns'] if t['turn']>=packet['scope']['client_start']):
        return dict(packet_id=packet['packet_id'],ratings=[],limitations=['분기 후 선택 특성 없음 또는 원본 기록 미제공. 특성 반영을 0점으로 추정하지 않음.'])
    if kind=='a3_counselor' and not any(t['turn']>=packet['scope']['counselor_start'] for t in packet['turns']):
        return dict(packet_id=packet['packet_id'],actions=[],limitations=['분기 후 상담사 발화 없음'])
    # Even without common seeds, process judges must inspect branch-born experiences.
    return None
