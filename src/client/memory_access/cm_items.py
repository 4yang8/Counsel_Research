"""Item-level disclosure plans; counters change only in the final client-state commit.

All historical item inputs pass through accessible(). A withheld branch may retain
an analysis ledger on disk, but no generation or observation call can read it.
"""
import copy
from runtime.experiment_schema import obj, array, enum
from .cm_revision import SHORT
from . import ITEMS_CHOICE

VERSIONS = ('Q3cm_strict_items', 'Q3cm_strict_compact_items', ITEMS_CHOICE)
GROUPS = ('personal_content', 'counselor_reaction')
REASON_KEYS = {'personal_content':'personal_reason', 'counselor_reaction':'counselor_reason'}
EMPTY = ('', '없음', '해당 없음', '불확실')


def accessible(saved, mode):
    return copy.deepcopy(saved.get('private_items', [])) if mode == 'provided' else []


def identifier(items):
    ids = [x['item_id'] for x in items]
    return {'type':'string', 'enum':ids} if ids else {'type':'string'}


def route_schema(items, choice=False):
    fields = dict(item_id=identifier(items), reason=SHORT)
    if choice:
        fields['trigger'] = enum('new_choice', 'changed_conditions', 'revisited_issue')
    return obj(candidates=array(obj(**fields), min(3,len(items))))


def check_route(value, items):
    ids=[x['item_id'] for x in value['candidates']]
    if len(ids)!=len(set(ids)) or not set(ids)<={x['item_id'] for x in items}:
        raise ValueError('공개 검토 후보는 허용된 항목을 중복 없이 선택하세요.')


def candidates(items, route):
    by_id={x['item_id']:x for x in items}
    result = []
    for row in route['candidates']:
        candidate = {**copy.deepcopy(by_id[row['item_id']]), 'route_reason':row['reason']}
        if 'trigger' in row:
            candidate['trigger'] = row['trigger']
        result.append(candidate)
    return result


def expression_schema(base, selected, choice=False):
    schema=copy.deepcopy(base)
    fields = dict(item_id=identifier(selected), decision=enum('disclose','partial','withhold','defer'), reason=SHORT)
    if choice:
        fields['choice_effect'] = enum('affects', 'none', 'uncertain')
        schema['properties']['current_choice'] = SHORT
        schema['required'].append('current_choice')
    decisions=array(obj(**fields),len(selected))
    decisions['minItems']=len(selected)
    schema['properties']['item_decisions']=decisions
    schema['required'].append('item_decisions')
    return schema


def check_decisions(value, selected):
    ids=[x['item_id'] for x in value['item_decisions']]
    if len(ids)!=len(set(ids)) or set(ids)!={x['item_id'] for x in selected}:
        raise ValueError('선정된 모든 후보를 한 번씩 공개/부분 공개/보류/다음으로 미룸으로 판단하세요.')
    if any(not x['reason'].strip() for x in value['item_decisions']):
        raise ValueError('항목별 결정에 현재 맥락의 근거를 적으세요.')


def update_schema(items, selected):
    observations=array(obj(item_id=identifier(items), extent=enum('none','partial','full'),
                           disclosed_content=SHORT, evidence=SHORT),len(items))
    observations['minItems']=len(selected)
    # Multiple distinct propositions from the same turn can have independent IDs.
    new=array(obj(source_group=enum(*GROUPS),content=SHORT,withholding_reason=SHORT),8)
    return obj(observations=observations,new_items=new)


def check_update(value, items, selected, inner):
    allowed={x['item_id'] for x in items};required={x['item_id'] for x in selected}
    ids=[x['item_id'] for x in value['observations']]
    if len(ids)!=len(set(ids)) or not set(ids)<=allowed or not required<=set(ids):
        raise ValueError('선정된 항목은 모두 확인하고, 나머지는 실제 공개된 경우만 기존 ID로 기록하세요.')
    for row in value['observations']:
        if row['item_id'] not in required and row['extent']=='none':
            raise ValueError('검토하지 않았고 공개되지 않은 항목은 그대로 두세요.')
        if row['extent']!='none' and (row['disclosed_content'].strip() in EMPTY or row['evidence'].strip() in EMPTY):
            raise ValueError('공개 상태에는 실제 발화의 공개 내용과 근거가 필요합니다.')
    groups=inner['private_position']['withheld_groups'];seen=set()
    for row in value['new_items']:
        content=row['content'].strip();key=(row['source_group'],content)
        if groups[row['source_group']].strip() in EMPTY or content in EMPTY or key in seen:
            raise ValueError('새 항목은 현재 내면의 구체적인 보류 내용에서 중복 없이 추출하세요.')
        seen.add(key)


def apply(old, decisions, observed, turn):
    """Merge after all LLM stages succeed. Never expose `old` to a model here.

    Review/withhold/defer counts describe explicit plans, not inferred attitudes.
    Disclosure describes actual speech, and can disagree with those plans.
    """
    result=copy.deepcopy(old);lookup={x['item_id']:x for x in result}
    for row in decisions:
        item=lookup[row['item_id']]
        if item.get('last_reviewed_turn',0)>=turn:
            continue
        item['review_count']+=1
        if row['decision']=='withhold':item['withhold_count']+=1
        if row['decision']=='defer':item['defer_count']+=1
        item.update(last_reviewed_turn=turn,last_decision=row['decision'],last_reason=row['reason'])
        if row['decision']=='withhold':item['current_withholding_reason']=row['reason']
    rank={'withheld':0,'partial':1,'disclosed':2}
    for row in observed['observations']:
        if row['extent']=='none':continue
        item=lookup[row['item_id']]
        if any(x['turn']==turn for x in item['disclosures']):continue
        status='disclosed' if row['extent']=='full' else 'partial'
        item['status']=max((item['status'],status),key=rank.get)
        item['disclosures'].append({'turn':turn,**copy.deepcopy(row)})
        item['last_disclosed_turn']=turn
    for n,row in enumerate(observed['new_items'],1):
        key=f't{turn}_i{n}'
        if key in lookup:
            existing=lookup[key]
            if any(existing[k]!=row[k] for k in ('content','source_group','withholding_reason')):
                raise ValueError('이미 저장된 비공개 항목 ID의 원본은 바꿀 수 없습니다.')
            continue
        item={'item_id':key,'origin_turn':turn,**copy.deepcopy(row),
              'current_withholding_reason':row['withholding_reason'],
              'status':'withheld','review_count':0,'withhold_count':0,'defer_count':0,
              'last_reviewed_turn':0,'last_decision':'','last_reason':'',
              'last_disclosed_turn':0,'disclosures':[]}
        result.append(item);lookup[key]=item
    return result
