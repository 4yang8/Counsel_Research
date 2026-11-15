"""Turn-local, stage-specific correction hints for batch generation retries.

No validation is relaxed and no extra model calls are introduced. Only recognized
model-output errors become instructions; transport/storage failures do not. State
is persisted by profile_batch and never fed wholesale to either participant.
"""
import copy
import json
from contextlib import contextmanager
from contextvars import ContextVar
import threading

POLICY = 'stage_retry_feedback_20261115'
FIELD = 'generation_retry_feedback'
HEADER = '[재시도 교정 지침 · 현재 발화의 해당 단계에만 적용]'
_active = ContextVar('generation_retry_attempt', default=None)
_stage = ContextVar('generation_retry_stage', default=None)

# Specific rules precede generic schema rules. Messages contain no previous private
# text or model-produced instructions; allowed IDs/ranges come from THIS input.
RULES = (
 ('question_id', ('미확인점 ID가', '미확인점 내용은', '미확인점은 중복 없이', '실제 미확인점 ID'),
  '현재 사건의 open question_id만 사용하세요. 같은 ID를 수정·종료에 중복 지정하지 마세요. question_updates는 내용 구체화, question_closures는 종료이며 생략한 항목은 유지됩니다. 새 항목은 new_questions로 추가하세요.'),
 ('candidate_mode', ('그대로 채택은', '수정 채택에는', '별도 생성은', '후보 채택은'),
  'mode=direct는 후보 행동·대상을 유지합니다. 수정하면 mode=modified와 modification_reason을 적으세요. 후보가 none이거나 별도 생성이면 mode=independent, selected=other입니다.'),
 ('state_updates', ('상태 갱신은 기존 사건', '새 사건은 현재 턴과 현재 턴 근거'),
  'updates는 기존 사건 ID만 각각 한 번 수정하고, 허용된 new_events가 있으면 현재 턴 사건만 추가하세요. 과거 사건을 새 사건으로 다시 만들지 말고 현재 입력·스키마의 번호와 근거 범위를 지키세요.'),
 ('router', ('라우터는 selections', '특성 ID, 배경 ID', '알 수 없거나 중복된 특성 ID', '배경 후보 목록', '중복된 배경 ID', '이번 상황과의 관련성'),
  'selections에는 입력 traits/backgrounds의 ID만 중복 없이 선택하고 현재 공개 상황과의 relevance를 적으세요. 후보에 없는 ID를 만들지 마세요.'),
 ('unknown_event', ('공개 반응 갱신 대상이 없거나 중복', '후속 메모는 기존 사건', '대안 해석 대상 오류'),
  'updates에는 입력에 존재하는 사건 번호만 각각 한 번 쓰세요. 새 사건을 임의로 만들지 마세요. 기존 사건이 없거나 변경할 근거가 없으면 updates=[]로 반환하세요.'),
 ('closure', ('기존 미확인점을 삭제/변경', '미확인점 종료에는'),
  'open_questions의 기존 문구를 유지하거나, 변경·삭제한 기존 항목마다 closed_questions에 기존 문구 그대로의 question과 종료 reason·공개 답변 evidence를 기록하세요. 문구 구체화도 변경입니다.'),
 ('quote', ('관찰 근거의 턴 또는 인용', '후속 메모에 없는 공개 턴', '존재하지 않는 공개 턴'),
  'evidence의 role과 turn을 현재 공개 대화에서 확인하세요. 존재하는 해당 역할의 턴만 인용하고 quote는 그 발화의 실제 연속 부분을 그대로 복사하세요. 현재 생성 중인 발화를 과거 근거로 쓰지 마세요.'),
 ('candidate', ('선택한 후보와 최종 행동/대상이',),
  'selection_reason.selected는 최종 move와 대상 번호가 실제 일치하는 후보만 가리켜야 합니다. 후보가 none이거나 후보의 행동·대상을 수정했다면 selected=other로 기록하세요.'),
 ('defer_reason', ('미확인점을 보류하는 공개 맥락의 이유',),
  'checking.response_assessment.unconfirmed_parts가 남아 있는데 checking을 선택하지 않는다면 selection_reason.deferred_reason에 이번에 보류하는 공개 맥락의 이유를 적으세요.'),
 ('answered', ('질문 후 공개 답변 근거 없이 answered',),
  'answered는 해당 질문 시점 또는 그 이후의 실제 내담자 답변 evidence가 있을 때만 쓰세요. 아직 답변을 받지 않았다면 asked/unconfirmed/deferred 중 상황에 맞는 상태를 쓰세요. 근거를 꾸며내지 마세요.'),
 ('unfinished', ('남은 미확인점은 보류',),
  'open_questions가 남으면 next_action=finish로 끝내지 마세요. clarify/adjust/acknowledge/defer 중 현재 판단에 맞게 기록하세요.'),
 ('question_list', ('미확인점은 중복 없는',),
  'open_questions에는 비어 있지 않은 구체적인 항목을 중복 없이 기록하세요.'),
 ('action_target', ('선택하지 않은 행동의 대상', '반응 확인이 없으면 대상', '확인 후보의 대상 턴', '반응 확인 대상', '아직 없는 내담자 반응', '담당 범위를 벗어난 후보', '반응 판단 대상', '확인 대상이 현재 또는 미래 턴', '후속 계획과 확인 질문', '후속 우선 계획의 대상', '새 작업 계획의 사건'),
  '이번 단계의 허용 행동·대상 범위를 지키세요. 사용하지 않는 행동의 대상은 0이며, 선택한 행동의 대상과 reaction_check 기록은 일치해야 합니다. 아직 없는 내담자 반응을 지정하지 마세요.'),
 ('intervention', ('개입 내용이 비어', '개입 행동에는 실제 개입'),
  'suggest/interpret/task를 선택했다면 interventions에 실제 발화의 해당 개입을 비어 있지 않게 기록하세요.'),
 ('links', ('experience_links는', 'experience_review', '과거 내면 연결', '제공되지 않은 과거 내면'),
  '현재 입력의 allowed_memory_turns만 사용하세요. experience_review가 있는 스키마에서는 허용 사건을 한 번씩 분류하고 experience_links는 related인 사건만 빠짐없이 작성하세요. related가 없으면 experience_links=[]입니다. 제공되지 않은 기록을 추정하지 마세요.'),
 ('items', ('검토하지 않았고 공개되지 않은 항목', '후보', '항목 상태', '항목별 결정', '선정된 항목은', '공개 상태에는 실제 발화', '새 항목은 현재 내면', '이미 저장된 비공개 항목'),
  '현재 단계의 후보·항목 ID와 변경 허용 조건을 확인하세요. 검토 후보가 아니며 실제 공개도 되지 않은 항목은 갱신하지 말고, 중복·임의 ID를 만들지 마세요.'),
 ('schema_fields', ('실험 응답 필드 오류',),
  '이번 호출의 JSON/도구 스키마에서 요구한 필드를 모두 정확한 중첩 위치에 넣고 추가 필드는 넣지 마세요. 다른 단계의 필드를 섞거나 내부 필드를 최상위로 옮기지 마세요.'),
 ('schema_type', ('실험 응답 자료형 오류', '실험 응답 선택지 오류', '실험 응답 숫자 범위 오류', '실험 응답 목록 길이 오류', '실험 응답 문자열 길이 오류', '중복 항목'),
  '이번 스키마의 자료형·enum·숫자 범위·배열 길이·문자열 길이·중복 제한을 확인해 맞춰 주세요.'),
 ('json', ('응답이 JSON이 아닙니다', '응답 형식이 올바르지', 'JSON 형식',),
  '지정된 JSON 객체 또는 강제된 도구 인자만 완전하게 출력하세요. 설명문이나 코드 블록으로 감싸지 마세요.'),
 ('length', ('정상 완료되지 않았습니다: length', 'cm 단계 응답이 완료되지 않았습니다', '텍스트 응답이 비어 있습니다', '도구 호출이 정상 완료되지 않았습니다'),
  '추론과 반복 설명을 줄이고 이번 단계의 필수 결과를 간결하게 완성하세요. 필수 필드는 생략하지 말고 JSON/도구 인자가 끝까지 닫히도록 출력하세요.'),
)


def classify(error):
    if not isinstance(error, ValueError):return None
    if isinstance(error,json.JSONDecodeError):
        return next((code,instruction) for code,_,instruction in RULES if code=='json')
    text=str(error)
    # Never turn server-side errors into behavioral instructions.
    if any(s in text.lower() for s in ('connection', 'timeout', 'timed out', 'http error', 'vllm 스트림', 'unauthorized')):return None
    for code,fragments,instruction in RULES:
        if any(s in text for s in fragments):return code,instruction
    return None


class Attempt:
    def __init__(self,session,emit):
        self.actor=session['next_actor'];self.step=len(session['steps'])+1;self.emit=emit;self.lock=threading.RLock()
        prior=session.get(FIELD,{})
        self.state={'policy':POLICY,'actor':self.actor,'step':self.step,'stages':{}}
        if prior.get('policy')==POLICY and prior.get('actor')==self.actor and prior.get('step')==self.step:
            self.state=copy.deepcopy(prior)
    def snapshot(self):
        with self.lock:return copy.deepcopy(self.state)
    def note(self,error,name):
        rule=classify(error)
        if not rule or not name:return
        code,instruction=rule
        with self.lock:
            entries=self.state['stages'].setdefault(name,{})
            new=code not in entries
            entries[code]=instruction
        if new:self.emit('retry_feedback_added',policy=POLICY,stage=name,code=code,instruction=instruction)


@contextmanager
def bind(session,emit):
    attempt=Attempt(session,emit);token=_active.set(attempt);st=_stage.set(None)
    try:yield attempt
    finally:_stage.reset(st);_active.reset(token)


@contextmanager
def stage(name):
    token=_stage.set(name)
    try:yield
    except ValueError as error:
        # Nested scopes must retain the first (actual failing) stage.
        if not getattr(error,'_retry_feedback_stage',None):
            error._retry_feedback_stage=name
            attempt=_active.get()
            if attempt:attempt.note(error,name)
        raise
    finally:_stage.reset(token)


def checked(name,func,*args,**kwargs):
    with stage(name):return func(*args,**kwargs)


def active():return _active.get() is not None


def inject(payload,name=None,data=None):
    """Append a user instruction after the original input; leave source JSON intact."""
    attempt=_active.get();name=name or _stage.get()
    if not attempt or not name:return payload
    with attempt.lock:entries=copy.deepcopy(attempt.state['stages'].get(name,{}))
    if not entries:return payload
    hints=[];data=data or {}
    if data.get('memo_contract')=='20261115':
        overrides={
            'closure':'question_updates로 같은 ID의 내용을 구체화하세요. 종료할 때만 question_closures에 question_id·reason·공개 내담자 evidence를 적습니다. 생략한 항목은 유지됩니다. closed_questions는 과거 저장 형식이며 이번 출력 필드가 아닙니다.',
            'candidate':'selection_reason에서 그대로 채택은 mode=direct, 수정 채택은 mode=modified와 modification_reason, 별도 생성은 mode=independent와 selected=other입니다. none 후보는 채택하지 마세요.',
            'defer_reason':'checking의 미확인 사건을 실제 reaction_check에서 확인하지 않으면 selection_reason.deferred_reason에 보류 이유를 적으세요.',
            'question_list':'현재 사건의 open question_id만 수정·종료하세요. 새 내용은 new_questions에 중복 없이 적으세요.',
        }
        entries={k:overrides.get(k,v) for k,v in entries.items()}
    public=data.get('public_dialogue')
    if isinstance(public,list):
        hints.append('현재 공개 대화 범위: '+', '.join(f'{role} 1~{sum(m.get("role")==role for m in public)}턴' if any(m.get('role')==role for m in public) else f'{role} 0개(인용 불가)' for role in ('counselor','client')))
    for key in ('events','followup_events'):
        if key in data and isinstance(data[key],list):
            hints.append('입력 '+key+' 사건 번호: '+str([e['event_turn'] for e in data[key] if 'event_turn' in e]));break
    if 'allowed_memory_turns' in data:hints.append('현재 허용 과거 내면 턴: '+str(data['allowed_memory_turns']))
    content=HEADER+'\n이 안내는 앞선 입력의 해석·출력 형식을 교정합니다. 상담 내용이나 내담자의 마음을 새로 만들라는 뜻이 아닙니다.\n'
    content+='\n'.join('- '+v for v in entries.values())
    if hints:content+='\n'+'\n'.join(hints)
    messages=payload['messages']
    # Tool loops reuse payloads; replace our old note instead of appending copies.
    messages[:]=[m for m in messages if not (m.get('role')=='user' and isinstance(m.get('content'),str) and m['content'].startswith(HEADER))]
    messages.append({'role':'user','content':content})
    attempt.emit('retry_feedback_applied',policy=POLICY,stage=name,codes=list(entries))
    return payload
