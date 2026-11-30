"""Public memo patches and explicit candidate adoption, runtime contract 20261115.

Old 20261114 checkpoints are normalized on a copy; historical turns stay intact.
Legacy text fields are derived views for readers, never model-controlled identity.
"""
import copy
from runtime.experiment_schema import obj, array, enum, TEXT, validate
from . import process, followup

REVISION = '20261115'
QUESTION = obj(question_id=TEXT, text=TEXT)
CLOSURE = obj(question_id=TEXT, reason=TEXT, evidence=array(followup.EVIDENCE, 8))
UPDATE = copy.deepcopy(process.UPDATE)
for key in ('open_questions', 'closed_questions'):
    del UPDATE['properties'][key]
UPDATE['properties'].update(question_updates=array(QUESTION, 12),
                            question_closures=array(CLOSURE, 12), new_questions=array(TEXT, 12))
UPDATE['required'] = list(UPDATE['properties'])
LEDGER = obj(updates=array(UPDATE, 20))
PLAN = copy.deepcopy(process.PLAN)
del PLAN['properties']['open_question']
PLAN['properties']['question_id'] = TEXT
PLAN['required'] = list(PLAN['properties'])
DECISION = obj(selected=enum('intervention', 'checking', 'other'),
               mode=enum('direct', 'modified', 'independent'), reason=TEXT,
               modification_reason=TEXT, deferred_reason=TEXT)

READ_CONTRACT = '''\n\n## 현재 출력 계약（20261115）
아래 계약은 이전의 문장 기반 미확인점 갱신·후보 선택 지시를 대체합니다. 현재 JSON/도구 스키마를 따르세요.
question_items의 question_id는 코드가 부여한 고정 ID입니다. text는 같은 미확인점을 구체화할 수 있고 status가 open이면 아직 남은 항목입니다. open_questions는 호환용 텍스트 목록이며 식별자가 아닙니다. 개인사 등 다른 질문은 기존 ID에 덮어쓰지 말고 별도 항목으로 다룹니다.
'''
WRITE_CONTRACT = '''
사건 갱신은 부분 수정입니다. event_turn은 기존 사건 번호이며 원래 개입을 바꾸지 않습니다.
- question_updates: 구체화할 기존 open 항목만 {question_id, text}로 적습니다. 같은 ID의 표현 구체화에는 종료 기록이 필요 없습니다. 아무것도 바꾸지 않으면 [].
- question_closures: 실제로 확인·종료할 open 항목만 {question_id, reason, evidence}로 적습니다. reason과 공개 내담자 답변 evidence가 필요합니다. 질문했거나 화제가 바뀌었다는 이유만으로 종료하지 않습니다.
- new_questions: 새 미확인점의 내용만 문자열 목록으로 적습니다. ID는 코드가 부여합니다. 기존 질문을 다시 등록하지 마세요.
- 어느 목록에도 쓰지 않은 기존 항목은 자동 유지됩니다. 같은 ID를 수정·종료에 동시에 쓰지 마세요. 남은 항목이 있으면 next_action=finish로 기록하지 않습니다.
- 기존 open_questions/closed_questions는 출력하지 않습니다. public_response, confirmed_response, status, related_topics, next_action, evidence는 현재 스키마에 맞춰 적습니다. answered는 공개 답변을 받았다는 뜻이며 미확인점이 남을 수 있습니다.
'''
DECISION_CONTRACT = '''
selection_reason.selected는 참고한 후보(intervention/checking), 별도 생성이면 other입니다.
mode=direct: 후보의 action·target_turn을 그대로 채택합니다. 말투는 바꿔도 됩니다. modification_reason은 빈 문자열입니다.
mode=modified: 유효한 후보를 참고하되 행동·대상·구체적인 내용을 수정합니다. modification_reason에 무엇을 왜 바꿨는지 적습니다. 후보가 none이면 이 방식을 쓰지 않습니다.
mode=independent: 두 후보를 채택하지 않고 별도 행동을 만듭니다. selected=other, modification_reason은 빈 문자열입니다.
최종 move와 대상은 실제 발화에 맞게 기록합니다. 후보와 라벨이 달라도 modified이면 허용됩니다. checking에 남은 미확인점이 있는데 실제 reaction_check에서 그 사건을 확인하지 않는다면 deferred_reason에 지금 보류하는 공개 맥락의 이유를 적습니다.
'''


def instructions(text, stage, dual=False, candidate_choices=False):
    # Remove the stock contradictory clauses, including in frozen prompt bundles.
    lines = [line for line in text.splitlines()
             if not line.startswith(('- open_questions:', '- closed_questions:'))]
    text = '\n'.join(lines).replace('후보의 행동·대상을 바꾸면 selected=other입니다.', '')
    text = text.replace('해당 events.open_questions 항목을 그대로 복사한 open_question',
                        '해당 사건의 open question_items에서 선택한 question_id')
    text = text.replace("open_question=''", "question_id=''")
    text = text.replace('선택된 사건의 open_question을',
                        'followup_plan.question_id에 해당하는 question_items의 text를')
    text += READ_CONTRACT
    if stage in ('ledger', 'main', 'main_tools', 'draft', 'revision'):
        text += WRITE_CONTRACT
    if stage == 'followup':
        text += '\n후속 계획은 open_question 문구 대신 현재 사건의 open question_id를 선택합니다. new_work면 question_id는 빈 문자열입니다.\n'
    if dual and stage in ('main', 'draft', 'revision'):
        if candidate_choices:
            text += '''
selection_reason.choice에서 이번 턴에 가능한 선택 하나를 고르세요.
- *_direct는 후보의 action과 target_turn을 그대로 채택한 경우입니다.
- *_modified는 해당 후보를 참고해 행동·대상·내용을 변경한 경우입니다. modification_reason에 무엇을 왜 바꿨는지 적으세요.
- other_independent는 두 후보와 독립적으로 행동을 정한 경우입니다. direct와 independent의 modification_reason은 빈 문자열입니다.
move와 대상은 실제 발화에 맞춰 기록하세요. checking의 미확인점을 이번 reaction_check에서 다루지 않으면 deferred_reason에 보류한 이유를 적으세요.
'''
        else:
            text += DECISION_CONTRACT
    return text


def candidate_speech_schema(speech, candidates):
    choices = ['other_independent']
    for name in candidates:
        if candidates[name]['action'] != 'none':
            choices.extend([name + '_direct', name + '_modified'])
    decision = obj(choice=enum(*choices), reason=TEXT, modification_reason=TEXT, deferred_reason=TEXT)
    return {**speech, 'properties': {**speech['properties'], 'selection_reason': decision}}


def speech_schema(base, dual=False):
    schema = process.speech_schema(base, dual)
    schema['properties']['followup_updates'] = array(UPDATE, 20)
    if dual:
        schema['properties']['selection_reason'] = DECISION
    return schema


def _add(event, text, status='open', **extra):
    number = event.get('question_serial', 0) + 1
    event['question_serial'] = number
    item = {'question_id': f'q{event["event_turn"]}_{number}', 'text': text, 'status': status, **extra}
    event['question_items'].append(item)
    return item


def _views(event):
    event['open_questions'] = [q['text'] for q in event['question_items'] if q['status'] == 'open']
    event['unresolved'] = '; '.join(event['open_questions'])


def normalize(events):
    result = process.normalize(events)
    for e in result:
        if 'question_items' not in e:
            e['question_items'] = []; e['question_serial'] = 0
            for c in e['closed_questions']:
                item = _add(e, c['question'], 'closed', reason=c['reason'], evidence=copy.deepcopy(c['evidence']))
                c['question_id'] = item['question_id']
            for text in e['open_questions']:
                _add(e, text)
        _views(e)
        e['memo_contract'] = REVISION
    return result


def view(event):
    # History remains stored, but is not repeated in each model input.
    return {**{k: copy.deepcopy(event.get(k)) for k in
               ('event_turn', 'utterance', 'interventions', 'status', 'last_question_turn',
                'public_response', 'confirmed_response', 'open_questions', 'related_topics',
                'next_action', 'checks', 'updated_after_client_turn')},
            'question_items': [{k: q[k] for k in ('question_id', 'text', 'status')}
                               for q in event['question_items'] if q['status'] == 'open']}


def input_events(events):
    return [view(e) for e in normalize(events)]


def summary(events):
    return [view(e) for e in normalize(events) if e['status'] != 'answered' or e['open_questions']]


def apply_updates(events, updates, public):
    result = normalize(events); lookup = {e['event_turn']: e for e in result}; seen = set()
    for u in updates:
        validate(u, UPDATE); t = u['event_turn']
        if t not in lookup or t in seen:
            raise ValueError('공개 반응 갱신 대상이 없거나 중복됐습니다.')
        seen.add(t); e = lookup[t]
        items = {q['question_id']: q for q in e['question_items'] if q['status'] == 'open'}
        touched = set()
        for patch in u['question_updates'] + u['question_closures']:
            qid = patch['question_id']
            if qid not in items or qid in touched:
                raise ValueError('미확인점 ID가 없거나 종료됐거나 수정/종료가 중복됐습니다.')
            touched.add(qid)
        legacy = {k: copy.deepcopy(u[k]) for k in ('event_turn', 'status', 'public_response', 'evidence')}
        legacy['unresolved'] = e['unresolved']
        followup.apply_updates([e], [legacy], public)
        turn = sum(m['role'] == 'client' for m in public)
        for patch in u['question_updates']:
            q = items[patch['question_id']]; text = patch['text'].strip()
            if not text:
                raise ValueError('미확인점 내용은 비어 있을 수 없습니다.')
            if text != q['text']:
                q.setdefault('history', []).append({'text': q['text'], 'after_client_turn': turn})
                q['text'] = text
        for closure in u['question_closures']:
            if not closure['reason'].strip() or not closure['evidence']:
                raise ValueError('미확인점 종료에는 이유와 공개 답변 근거가 필요합니다.')
            followup.apply_updates([e], [{**legacy, 'status': 'answered', 'evidence': closure['evidence']}], public)
            q = items[closure['question_id']]
            q.update(status='closed', reason=closure['reason'], evidence=copy.deepcopy(closure['evidence']),
                     closed_after_client_turn=turn)
            e['closed_questions'].append({'question_id': q['question_id'], 'question': q['text'],
                                          'reason': closure['reason'], 'evidence': copy.deepcopy(closure['evidence'])})
        for text in u['new_questions']:
            if not text.strip():
                raise ValueError('미확인점 내용은 비어 있을 수 없습니다.')
            _add(e, text.strip(), created_after_client_turn=turn)
        _views(e)
        if len(e['open_questions']) != len(set(e['open_questions'])) or len(e['open_questions']) > 12:
            raise ValueError('미확인점은 중복 없이 최대 12개까지 유지하세요.')
        if u['next_action'] == 'finish' and e['open_questions']:
            raise ValueError('남은 미확인점은 보류할 수 있지만 완료로 지울 수 없습니다.')
        for k in ('status', 'public_response', 'confirmed_response', 'related_topics', 'next_action', 'evidence'):
            e[k] = copy.deepcopy(u[k])
        e['updated_after_client_turn'] = turn
    return result


def finish(events, parsed, public):
    result = apply_updates(events, parsed['followup_updates'], public)
    # Existing intervention/check bookkeeping is unchanged; patches were applied once.
    return normalize(process.finish(result, {**parsed, 'followup_updates': []}, public))


def validate_plan(plan, events):
    if plan['priority'] == 'new_work':
        if plan['event_turn'] or plan['question_id'] or plan['method'] != 'new_work':
            raise ValueError('새 작업은 사건/미확인점 없이 new_work로 기록합니다.')
        return
    e = next((e for e in normalize(events) if e['event_turn'] == plan['event_turn']), None)
    if not e or not any(q['question_id'] == plan['question_id'] and q['status'] == 'open' for q in e['question_items']) or plan['method'] == 'new_work':
        raise ValueError('후속 계획은 현재 사건의 실제 미확인점 ID를 선택해야 합니다.')


def validate_decision(parsed, candidates):
    d = parsed['selection_reason']; validate(d, DECISION)
    selected, mode = d['selected'], d['mode']
    if mode == 'independent':
        if selected != 'other':
            raise ValueError('별도 생성은 selected=other를 사용하세요.')
    else:
        if selected not in candidates or candidates[selected]['action'] == 'none':
            raise ValueError('후보 채택은 유효한 후보를 선택해야 합니다. none이면 independent/other로 기록하세요.')
        candidate = candidates[selected]
        target = parsed['check_turn'] if parsed['move'] == 'check_in' else parsed['rupture_turn'] if parsed['move'] == 'rupture_explore' else 0
        if mode == 'direct':
            if (parsed['move'], target) != (candidate['action'], candidate['target_turn']):
                raise ValueError('그대로 채택은 후보 행동/대상이 일치해야 합니다. 변경했다면 modified와 변경 이유를 쓰세요.')
        elif not d['modification_reason'].strip():
            raise ValueError('수정 채택에는 modification_reason이 필요합니다.')
    a = candidates['checking']['response_assessment']; check = parsed['reaction_check']
    checking_now = check['kind'] != 'none' and check['target_turn'] == a['event_turn']
    if a['unconfirmed_parts'] and not checking_now and not d['deferred_reason'].strip():
        raise ValueError('미확인점을 보류하는 공개 맥락의 이유가 필요합니다.')
