"""Public-only follow-up notes for the 20261113 process revision.

Asked, publicly answered, and resolved are deliberately different concepts.
No private client data or inferred hidden truth is accepted by this module.
"""
import copy
from runtime.experiment_schema import obj, array, enum, TEXT, TURN, validate

REVISION = 'process_revision: 20261113'
EVIDENCE = obj(turn=TURN, role=enum('counselor','client'), quote=TEXT)
UPDATE = obj(event_turn=TURN, status=enum('unconfirmed','asked','answered','deferred'),
             public_response=TEXT, unresolved=TEXT, evidence=array(EVIDENCE,8))
DECISION = obj(selected=enum('intervention','checking','other'), reason=TEXT, deferred_reason=TEXT)
PLAN = obj(priority=enum('followup','new_work'), event_turn={'type':'integer','minimum':0},
           reason=TEXT, next_focus=TEXT)


def speech_schema(base, dual=False):
    schema=copy.deepcopy(base)
    schema['properties']['followup_updates']=array(UPDATE,20)
    schema['required'].append('followup_updates')
    if dual:
        schema['properties']['selection_reason']=DECISION
        schema['required'].append('selection_reason')
    return schema


def summary(events):
    # Small public-only summaries, not raw stage transcripts.
    return [{k:copy.deepcopy(e.get(k)) for k in
             ('event_turn','utterance','status','last_question_turn','public_response','unresolved','checks')}
            for e in events if e.get('status')!='answered' or e.get('unresolved')]


def apply_updates(events, updates, public):
    result=copy.deepcopy(events);lookup={e['event_turn']:e for e in result};seen=set()
    utterances={role:[m['content'] for m in public if m['role']==role] for role in ('client','counselor')}
    for u in updates:
        validate(u,UPDATE)
        t=u['event_turn']
        if t not in lookup or t in seen or not u['evidence']:
            raise ValueError('후속 메모는 기존 사건을 공개 근거와 함께 한 번씩 갱신해야 합니다.')
        seen.add(t)
        for ev in u['evidence']:
            if not 1<=ev['turn']<=len(utterances[ev['role']]):
                raise ValueError('후속 메모에 없는 공개 턴을 인용했습니다.')
        if u['status']=='answered':
            after=lookup[t].get('last_question_turn') or t
            if not any(e['role']=='client' and e['turn']>=after for e in u['evidence']):
                raise ValueError('질문 후 공개 답변 근거 없이 answered로 바꿀 수 없습니다.')
        lookup[t].update(copy.deepcopy(u),updated_after_client_turn=len(utterances['client']))
    return result


def finish(events, parsed, public):
    result=apply_updates(events,parsed.get('followup_updates',[]),public)
    counselor=[m['content'] for m in public if m['role']=='counselor']
    latest=sum(m['role']=='client' for m in public);turn=len(counselor)+1
    target=parsed['check_turn'] if parsed['move']=='check_in' else parsed['rupture_turn'] if parsed['move']=='rupture_explore' else 0
    if target:
        if not 1<=target<=latest:raise ValueError('후속 확인의 대상이 공개 대화에 없습니다.')
        event=next((e for e in result if e['event_turn']==target),None)
        if event is None:
            event={'event_turn':target,'utterance':counselor[target-1],'move':'other','public_response':'',
                   'unresolved':'이 말에 대한 공개 반응','evidence':[],'checks':[]}
            result.append(event)
        event.update(status='asked',last_question_turn=turn)
        event.setdefault('checks',[]).append(turn)
    if parsed['move'] in ('suggest','interpret','task'):
        result.append({'event_turn':turn,'utterance':parsed['utterance'].strip(),'move':parsed['move'],
                       'status':'unconfirmed','public_response':'','unresolved':'이 말이 어떻게 받아들여졌는지',
                       'evidence':[],'checks':[]})
    return result
