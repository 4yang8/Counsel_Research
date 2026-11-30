"""20261114 public reaction tracking. Old frozen prompts keep the old runtime contract."""
import copy
from runtime.experiment_schema import obj, array, enum, TEXT, TURN, validate
from . import followup

REVISION = 'process_revision: 20261114'
ZERO = {'type': 'integer', 'minimum': 0}
INTERVENTION = obj(kind=enum('suggest', 'interpret', 'task'), quote=TEXT)
CHECK = obj(kind=enum('none', 'check_in', 'rupture_explore'), target_turn=ZERO)
CLOSURE = obj(question=TEXT, reason=TEXT, evidence=array(followup.EVIDENCE, 8))
UPDATE = obj(event_turn=TURN, status=enum('unconfirmed', 'asked', 'answered', 'deferred'),
             public_response=TEXT, confirmed_response=TEXT, open_questions=array(TEXT, 12),
             related_topics=array(TEXT, 12), closed_questions=array(CLOSURE, 12),
             next_action=enum('clarify', 'adjust', 'acknowledge', 'defer', 'finish'),
             evidence=array(followup.EVIDENCE, 8))
LEDGER = obj(updates=array(UPDATE, 20))
ASSESSMENT = obj(event_turn=ZERO, response_present={'type': 'boolean'}, meaning_sufficient={'type': 'boolean'},
                 confirmed_response=TEXT, unconfirmed_parts=array(TEXT, 12))
PLAN = obj(priority=enum('followup', 'new_work'), event_turn=ZERO, reason=TEXT, next_focus=TEXT,
           open_question=TEXT, method=enum('clarify', 'adjust', 'acknowledge', 'defer', 'new_work'))
REVIEW = obj(decision=enum('keep', 'revise'), reason=TEXT, correction=TEXT)


def speech_schema(base, dual=False):
    s=followup.speech_schema(base, dual)
    s['properties'].update(followup_updates=array(UPDATE,20), interventions=array(INTERVENTION,8), reaction_check=CHECK)
    s['required'] += ['interventions','reaction_check']
    return s


def candidate_schema(base):
    s=copy.deepcopy(base)
    s['properties']['response_assessment']=ASSESSMENT
    s['required'].append('response_assessment')
    return s


def normalize(events):
    result=copy.deepcopy(events)
    for e in result:
        e.setdefault('confirmed_response',e.get('public_response',''))
        e.setdefault('open_questions',[e['unresolved']] if e.get('unresolved') and e['unresolved']!='없음' else [])
        e.setdefault('related_topics',[])
        e.setdefault('closed_questions',[])
        e.setdefault('next_action','clarify' if e['open_questions'] else 'finish')
    return result


def summary(events):
    return [{k:copy.deepcopy(e.get(k)) for k in ('event_turn','utterance','interventions','status',
             'last_question_turn','public_response','confirmed_response','open_questions','related_topics',
             'next_action','checks')} for e in normalize(events)
            if e['status']!='answered' or e['open_questions']]


def apply_updates(events, updates, public):
    result=normalize(events);lookup={e['event_turn']:e for e in result};seen=set()
    for u in updates:
        validate(u,UPDATE);t=u['event_turn']
        if t not in lookup or t in seen:raise ValueError('공개 반응 갱신 대상이 없거나 중복됐습니다.')
        seen.add(t);prior=lookup[t]
        old=set(prior['open_questions']);remaining=set(u['open_questions'])
        if len(remaining)!=len(u['open_questions']) or any(not q.strip() for q in remaining):
            raise ValueError('미확인점은 중복 없는 구체적인 내용이어야 합니다.')
        closed={c['question'] for c in u['closed_questions']}
        if len(closed)!=len(u['closed_questions']) or closed != old-remaining:
            raise ValueError('기존 미확인점을 삭제/변경할 때는 각 종료 근거가 필요합니다.')
        # Reuse old turn/evidence checks; public answer is not semantic resolution.
        legacy={k:copy.deepcopy(u[k]) for k in ('event_turn','status','public_response','evidence')}
        legacy['unresolved']='; '.join(u['open_questions'])
        followup.apply_updates([prior],[legacy],public)
        for c in u['closed_questions']:
            if not c['reason'].strip() or not c['evidence']:
                raise ValueError('미확인점 종료에는 이유와 공개 답변 근거가 필요합니다.')
            proof={**legacy,'status':'answered','evidence':c['evidence']}
            followup.apply_updates([prior],[proof],public)
        if u['next_action']=='finish' and remaining:
            raise ValueError('남은 미확인점은 보류할 수 있지만 완료로 지울 수 없습니다.')
        history=prior['closed_questions']+copy.deepcopy(u['closed_questions'])
        prior.update(copy.deepcopy(u),unresolved=legacy['unresolved'],closed_questions=history,
                     updated_after_client_turn=sum(m['role']=='client' for m in public))
    return result


def validate_speech(parsed, public, *, general_check=False):
    check=parsed['reaction_check'];latest=sum(m['role']=='client' for m in public)
    if check['kind']=='none':
        if check['target_turn']!=0:raise ValueError('반응 확인이 없으면 대상은 0입니다.')
    elif not 1<=check['target_turn']<=latest+1:
        raise ValueError('반응 확인 대상이 현재 공개 발화 범위를 벗어났습니다.')
    if check['kind']=='rupture_explore' and check['target_turn']>latest:
        raise ValueError('아직 없는 내담자 반응을 탐색할 수 없습니다.')
    for i in parsed['interventions']:
        if not i['quote'].strip():raise ValueError('개입 내용이 비어 있습니다.')
    if parsed['move'] in ('suggest','interpret','task') and not parsed['interventions']:
        raise ValueError('개입 행동에는 실제 개입 목록을 기록해야 합니다.')
    if parsed['move'] in ('check_in','rupture_explore') and not general_check:
        target=parsed['check_turn'] if parsed['move']=='check_in' else parsed['rupture_turn']
        if check!={'kind':parsed['move'],'target_turn':target}:raise ValueError('반응 확인 대상 기록이 서로 다릅니다.')


def finish(events, parsed, public):
    validate_speech(parsed,public)
    result=apply_updates(events,parsed['followup_updates'],public)
    counselor=[m['content'] for m in public if m['role']=='counselor'];turn=len(counselor)+1
    def new_event(t, utterance, interventions):
        return {'event_turn':t,'utterance':utterance,'interventions':copy.deepcopy(interventions),
                'move':interventions[0]['kind'] if interventions else 'other','status':'unconfirmed',
                'public_response':'','confirmed_response':'','open_questions':['이 말이 어떻게 받아들여졌는지'],
                'unresolved':'이 말이 어떻게 받아들여졌는지','related_topics':[],'closed_questions':[],
                'next_action':'clarify','evidence':[],'checks':[]}
    if parsed['interventions']:result.append(new_event(turn,parsed['utterance'].strip(),parsed['interventions']))
    check=parsed['reaction_check'];target=check['target_turn']
    if check['kind']!='none':
        e=next((e for e in result if e['event_turn']==target),None)
        if e is None:
            e=new_event(target,parsed['utterance'].strip() if target==turn else counselor[target-1],[]);result.append(e)
        e.update(status='asked',last_question_turn=turn);e['checks'].append(turn)
    return result


def required_updates(events, public):
    latest=sum(m['role']=='client' for m in public)
    return [e['event_turn'] for e in events if latest and
            (e['event_turn']==latest or e.get('last_question_turn')==latest) and
            e.get('updated_after_client_turn',0)<latest]


def validate_plan(plan,events):
    if plan['priority']=='new_work':
        if plan['event_turn'] or plan['open_question'] or plan['method']!='new_work':
            raise ValueError('새 작업은 사건/미확인점 없이 new_work로 기록합니다.')
        return
    e=next((e for e in events if e['event_turn']==plan['event_turn']),None)
    if not e or plan['open_question'] not in e['open_questions'] or plan['method']=='new_work':
        raise ValueError('후속 계획은 현재 사건의 실제 미확인점을 선택해야 합니다.')
