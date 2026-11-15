"""Shared pre-fork anchor selection and independently blinded branch tracking."""
from collections import defaultdict
from copy import deepcopy
import uuid

from area2_schema import RUBRIC_VERSION


def make_tasks(docs,repeats):
    groups=defaultdict(list)
    for d in docs:groups[d['batch'],d['profile']].append(d)
    tasks=[]
    for group in groups.values():
        owner=sorted(group,key=lambda d:d['id'])[0]
        prefix=[t for t in owner['turns'] if t['turn']<owner['fork_turn']]
        for d in group:
            if d['fork_turn']!=owner['fork_turn'] or [t for t in d['turns'] if t['turn']<d['fork_turn']]!=prefix:
                raise ValueError('Area 2 requires identical pre-fork public and inner records for each pair')
        for repeat in range(repeats):
            anchor={'id':uuid.uuid4().hex[:20],'document':owner['id'],'kind':'anchors','repeat':repeat}
            tasks.append(anchor)
            for d in group:
                tasks.append({'id':uuid.uuid4().hex[:20],'document':d['id'],'kind':'trajectory','repeat':repeat,'depends_on':anchor['id']})
    return tasks


def input_packet(doc,task,anchor_result=None):
    # Never pass identity, branch, version, paths, injected-memory lists or metadata.
    turns=[{k:deepcopy(t[k]) for k in ('turn','counselor','client','inner') if k in t} for t in doc['turns']]
    out={'packet_id':task['id'],'scope':deepcopy(doc['scope'])}
    if task['kind']=='anchors':
        out['turns']=[t for t in turns if t['turn']<doc['fork_turn']]
    else:
        out.update(turns=turns,anchors=deepcopy(anchor_result['anchors']),
                   observation={'client_turns':doc['total_turns'],'partial':not doc.get('generation_complete',True)})
    return out


def automatic_result(packet,kind):
    if kind=='anchors' and not packet['turns']:
        return {'packet_id':packet['packet_id'],'anchors':[],'omitted_candidates':[],'limitations':['공통 내담자 턴이 없어 추적 경험을 선정할 수 없음.']}
    if kind=='trajectory' and not packet['anchors']:
        return {'packet_id':packet['packet_id'],'traces':[],'limitations':['선정된 공통 경험이 없어 후속 추적 대상 없음.']}
    return None
