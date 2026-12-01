"""Public-only counselor experiments, staged locally and committed by paired_lab.

Every stage has a persisted input/output trace. Only the final utterance is public.
No action is forced at a prescribed turn; the common first-check rule is a prompt.
"""
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from client.Q3.tool_loop import run_turn
from counselor.P3q.runtime import numbered
from runtime import generation_recovery as recovery
from counselor.P3rs.runtime import SCHEMA, MOVES, KINDS, INTERVENTIONS, asked, notes, record, call
from counselor.P3rs_sub.runtime import OBSERVER_SCHEMA, MAIN_SCHEMA, advice_text, followed
from runtime.experiment_schema import obj, array, enum, TEXT, TURN, validate, wire
from runtime.cancellation import Cancelled
from runtime import retry_feedback
from . import P4_VERSIONS, SCOPE_VERSIONS, SCENE_VARIANTS, VERSIONS, edit4, followup, process, process_ids, scene, working_board

ROOT = Path(__file__).resolve().parents[1]
LABELS = {
    'P3rs_sub_gate': '관찰 권고 · continue 조언 차단',
    'P3rs_observe': '관찰만 분리 · 메인이 행동 결정',
    'P3rs_ledger': '사건별 공개 반응 상태 관리',
    'P3rs_tools': '자율 조회·검색·메모 툴',
    'P3rs_dual': '개입 후보 / 확인 후보 병렬 제안',
    'P3rs_hypothesis': '공개 반응의 대안 해석 유지',
    'P3rs_review': '발화 초안 검토 · 최대 한 번 수정',
    'P3rs_full': '사건 관리 + 병렬 후보 + 발화 검토',
    'P3rs_followup': '공개 사건 갱신 + 후속 처리 우선 계획',
}
STAGES = {
    'P3rs_sub_gate': ('observer',), 'P3rs_observe': ('observe',),
    'P3rs_ledger': ('ledger',), 'P3rs_tools': (),
    'P3rs_dual': ('intervention', 'checking'), 'P3rs_hypothesis': ('hypothesis',),
    'P3rs_review': ('review',),
    'P3rs_followup': ('ledger','followup','focus_review'),
    'P3rs_full': ('ledger', 'intervention', 'checking', 'review'),
}
for version, (family, layer) in SCENE_VARIANTS.items():
    layer_label = {'guide': '장면 지침', 'scene': '장면 지침·메모', 'plan': '장면 지침·메모·행동 계획'}[layer]
    LABELS[version] = LABELS[family] + ' / ' + layer_label
    if version in SCOPE_VERSIONS:
        LABELS[version] += ' · 다음 행동과 동의 범위 비교'
    stages = STAGES[family]
    if family == 'P3rs_dual' and layer in ('scene', 'plan'):
        stages = ('scene', *stages)
    STAGES[version] = (*stages, 'plan') if layer == 'plan' else stages

for version in P4_VERSIONS:
    STAGES[version] += ('review',)
    LABELS[version] += ' · 열린 사안 유지와 교착 검토'
LABELS['P4_edit1'] += ' · 공개 관심사 메모와 대기 재판단'
LABELS['P4_edit2'] = '회기 작업 메모 · 조율과 진전 병렬 후보 · 단계별 재시도'
LABELS['P4_edit3'] = '공개 작업 메모 · 행동 대상 정규화 · 단계별 재시도'
LABELS['P4_edit4'] = '공개 정체 신호 · 범위 재협의 · 국소 발화 검증'
LABELS['P4_edit8'] = '생활·관계 장면 분류와 후반 탐색'
LABELS['P4_edit7_harness4'] = '회기 지속 · 경계 존중과 자연스러운 구어체'
LABELS['P4_edit7_harness3'] = '회기 지속 · 공개 노트와 생활 장면 재연결'
LABELS['P4_edit7_harness2'] = '공개 장면 분류 · 임상 노트 재사용'
LABELS['P4_edit7_harness'] = '공개 요약 · 임상 노트 · 단계별 스킬'
LABELS['P4_edit7'] = '공개 보드에 따른 경량 탐색·작업 설계'
LABELS['P4_edit6'] = '생활 사건 중심 작업 설계 · 일상 상담체 검토'
LABELS['P4_edit5'] = '구체 작업 설계와 범위 조율 · 회기 시간 공유'
STAGES['P4_edit7'] = STAGES['P4_edit6'] = STAGES['P4_edit5'] = ('working_board', 'intervention_designer', 'scope_negotiator', 'plan', 'review')
STAGES['P4_edit4'] = STAGES['P4_edit3'] = STAGES['P4_edit2'] = ('working_board', 'attunement', 'progress', 'plan', 'review')

STAGES['P4_edit8'] = STAGES['P4_edit7']
STAGES['P4_edit7_harness4'] = STAGES['P4_edit7_harness3'] = STAGES['P4_edit7_harness2'] = STAGES['P4_edit7_harness'] = (*STAGES['P4_edit7'], 'compaction')

EVIDENCE = obj(turn=TURN, role=enum('counselor', 'client'), quote=TEXT)
OBSERVE = obj(observations=array(obj(description=TEXT, evidence=array(EVIDENCE, 8)), 8), uncertainty=TEXT)
UPDATE = obj(event_turn=TURN, status=enum('unconfirmed','asked','answered','deferred'),
             public_response=TEXT, unresolved=TEXT, evidence=array(EVIDENCE, 8))
LEDGER = obj(updates=array(UPDATE, 20))
HYPOTHESIS = obj(hypotheses=array(obj(event_turn=TURN, alternatives=array(
    obj(interpretation=TEXT, support=array(EVIDENCE, 6), against=array(EVIDENCE, 6)), 4), unknown=TEXT), 12))
CANDIDATE = obj(action=enum('none','suggest','interpret','task','check_in','rupture_explore'),
                target_turn={'type':'integer','minimum':0}, proposal=TEXT, reason=TEXT, evidence=array(EVIDENCE, 8))
REVIEW = obj(decision=enum('keep','revise'), issues=array(obj(problem=TEXT, correction=TEXT), 6))
EMPTY_MARKER = {'found':False,'kind':'none','quote':''}


def bundle(version):
    return {p.stem:p.read_text(encoding='utf-8') for p in sorted((ROOT/version).glob('*.md')) if p.name!='README.md'}


def freeze(request):
    version = request.get('counselor_version')
    from runtime.neon3 import COUNSELORS as neon3_versions
    if version in (*neon3_versions, 'P4_neon4', 'P4_neon5', 'P4_neon6', 'P4_neon7', 'P4_neon7_harness', 'P4_neon8', 'P4_neon7_harness2', 'P4_neon7_harness3', 'P4_neon7_harness4', 'P4_neon7_harness5'):
        from counselor.catalog import PRACTICE_VERSIONS
        PRACTICE_VERSIONS[version].runtime.freeze(request)
    elif version == 'P4_neon':
        from counselor.P4_neon.runtime import freeze as freeze_neon
        freeze_neon(request)
    elif version == 'P4_neon2':
        from counselor.P4_neon2.runtime import freeze as freeze_neon2
        freeze_neon2(request)
    if version in VERSIONS:
        if 'rs_prompt_bundle' not in request:
            request['rs_prompt_bundle'] = bundle(version)
        required = {'system','user',*STAGES[version]} | ({'guide'} if version=='P3rs_sub_gate' else set())
        if version=='P3rs_followup' and isinstance(request['rs_prompt_bundle'],dict) and process.REVISION not in request['rs_prompt_bundle'].get('system',''):
            required.discard('focus_review')
        if not isinstance(request['rs_prompt_bundle'],dict) or not required <= set(request['rs_prompt_bundle']):
            raise ValueError('상담사 단계 프롬프트 묶음이 누락됐습니다.')
        if any(not isinstance(v,str) or not v.strip() for v in request['rs_prompt_bundle'].values()):
            raise ValueError('상담사 단계 프롬프트가 비어 있습니다.')


def quote_matches_passage(quote, utterance):
    """Allow at most one single-character edit per ten quoted characters."""
    if quote in utterance:
        return True
    budget = len(quote) // 10
    if budget == 0 or len(utterance) < len(quote) - budget:
        return False
    # Each source character can begin a passage. Column i is the least
    # edit distance to quote[:i] among passages ending at this character.
    previous = list(range(len(quote) + 1))
    for source_char in utterance:
        current = [0]
        for i, quoted_char in enumerate(quote, 1):
            current.append(min(previous[i] + 1, current[i-1] + 1,
                               previous[i-1] + (source_char != quoted_char)))
        if current[-1] <= budget:
            return True
        previous = current
    return False


def evidence_ok(items, public, *, allow_close_quote=False):
    for e in items:
        rows = [m['content'] for m in public if m['role']==e['role']]
        quote = e['quote']
        if 1 <= e['turn'] <= len(rows) and quote.strip():
            utterance = rows[e['turn']-1]
            matches = quote_matches_passage(quote, utterance) if allow_close_quote else quote in utterance
            if matches:
                continue
        raise ValueError('관찰 근거의 턴 또는 인용이 공개 대화와 다릅니다.')


def update_ledger(events, updates, public):
    result = copy.deepcopy(events)
    by_turn = {e['event_turn']:e for e in result}
    seen = set()
    for u in updates:
        t=u['event_turn']
        if t not in by_turn or t in seen:
            raise ValueError('사건 갱신 대상이 없거나 중복됐습니다.')
        seen.add(t)
        evidence_ok(u['evidence'],public)
        if not u['evidence']:
            raise ValueError('사건 변경에는 공개 근거가 필요합니다.')
        # The original counselor utterance is immutable.
        by_turn[t].update(copy.deepcopy(u), updated_after_client_turn=sum(m['role']=='client' for m in public))
    return result


def commit_ledger(events, parsed, counselor_turn):
    result=copy.deepcopy(events)
    target=parsed['check_turn'] if parsed['move']=='check_in' else parsed['rupture_turn'] if parsed['move']=='rupture_explore' else 0
    for e in result:
        if e['event_turn']==target:
            e['status']='asked'  # asking is not receiving an answer or resolving the issue
            e.setdefault('checks',[]).append(counselor_turn)
    if parsed['move'] in INTERVENTIONS:
        result.append({'event_turn':counselor_turn,'move':parsed['move'],'utterance':parsed['utterance'],
                       'status':'unconfirmed','public_response':'','unresolved':'이 말이 어떻게 받아들여졌는지',
                       'evidence':[],'checks':[]})
    return result


def validate_speech(parsed, public, schema=None, *, stabilized=False):
    validate(parsed, schema or SCHEMA)
    latest=sum(m['role']=='client' for m in public)
    modern='reaction_check' in parsed
    general_check = stabilized and parsed['move'] == 'check_in' and parsed['check_turn'] == 0
    if modern:process.validate_speech(parsed,public, general_check=general_check)
    for key, move in [('check_turn','check_in'),('rupture_turn','rupture_explore')]:
        if parsed['move']==move:
            if general_check and move=='check_in':
                continue
            if not 1 <= parsed[key] <= latest+(1 if modern and move=='check_in' else 0): raise ValueError('확인 대상이 현재 또는 미래 턴입니다.')
        elif parsed[key]!=0: raise ValueError('선택하지 않은 행동의 대상은 0이어야 합니다.')
    mark=parsed['marker']
    if mark['found']:
        if not latest or mark['kind']=='none':raise ValueError('표지 종류를 확인하세요.')
        if not stabilized:
            evidence_ok([{'turn':latest,'role':'client','quote':mark['quote']}],public)
    return parsed


class Variant:
    def __init__(self, version):
        self.version=version
        self.runtime=self  # prompt editor's existing module interface
        self.SUBAGENT_PROMPTS={s:{'label':s,'filename':s+'.md'} for s in STAGES[version]}

    def specification(self):
        return {'id':self.version,'label':self.version+' · '+LABELS[self.version], 'view':'none',
                'description':LABELS[self.version]+' · 공개 정보만 사용; 원본 단계 기록 저장.',
                'system_prompt':(ROOT/self.version/'system.md').read_text(encoding='utf-8'),
                'subagent_prompts':[{'kind':s,'label':d['label']} for s,d in self.SUBAGENT_PROMPTS.items()]}

    @retry_feedback.stage('main')
    def run(self, config, session, backend, base_build, emit, cancelled, directory):
        version=self.version
        # These prompt variants share their parent's routing and validation contract.
        include_bare_closing = version == 'P4_edit7_harness4'
        ongoing = version == 'P4_edit7_harness3' or include_bare_closing
        board_policy = {'P4_edit8': 'P4_edit7', 'P4_edit7_harness2': 'P4_edit7_harness',
                        'P4_edit7_harness3': 'P4_edit7_harness',
                        'P4_edit7_harness4': 'P4_edit7_harness'}.get(version, version)
        board_version = board_policy in ('P4_edit2', 'P4_edit3', 'P4_edit4', 'P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness')
        family, layer = SCENE_VARIANTS.get(version, (version, None))
        use_scene = layer in ('scene', 'plan')
        public=copy.deepcopy(session['public_dialogue'])
        settings=copy.deepcopy(session['settings']);freeze(settings)
        prompts=settings['rs_prompt_bundle']
        modern=bool(layer) or process.REVISION in settings['counselor_system_prompt'] and version in ('P3rs_ledger','P3rs_tools','P3rs_dual','P3rs_followup')
        tracking=process_ids if modern else followup
        revised=modern or followup.REVISION in settings['counselor_system_prompt'] and version in ('P3rs_ledger','P3rs_tools','P3rs_dual','P3rs_followup')
        speech=tracking.speech_schema(SCHEMA,family=='P3rs_dual') if revised else SCHEMA
        previous=session.get('counselor_checkpoint') or {}
        if previous and previous.get('version')!=version:
            raise ValueError('다른 상담사 버전의 상태로 계속할 수 없습니다.')
        records=copy.deepcopy(previous.get('records',[]))
        pending=copy.deepcopy(previous.get('pending',[]));unchecked=copy.deepcopy(previous.get('unchecked',[]))
        ledger=copy.deepcopy(previous.get('events',[]))
        if modern:ledger=tracking.normalize(ledger)
        hypotheses=copy.deepcopy(previous.get('hypotheses',[]))
        traces=[];usages={};event_lock=threading.RLock()
        def send(kind,**data):
            with event_lock:emit(kind,**data)
        base={'public_dialogue':public,'numbered_dialogue':numbered(public),'checks_so_far':asked(records)}
        if modern:base['memo_contract']=process_ids.REVISION
        memo={'notes':notes(pending,unchecked,asked(records))}
        if revised:memo['followup_events']=tracking.summary(ledger)

        def ask_once(stage, data, schema, main=False, checker=None, attempt=0):
            with retry_feedback.stage(stage):
                if cancelled():raise Cancelled('상담사 단계 시작 전 중단')
                system=settings['counselor_system_prompt'] if main else prompts[stage]
                candidate_choices = version in P4_VERSIONS and stage in ('draft', 'revision')
                if modern:system=process_ids.instructions(system,stage,family=='P3rs_dual',candidate_choices)
                if candidate_choices:
                    schema = process_ids.candidate_speech_schema(schema, data['candidates'])
                # user templates are frozen along with the role prompts.
                user=prompts['user'].replace('{{input}}',json.dumps(data,ensure_ascii=False))
                stage_id=stage
                metadata = {}
                def event(kind,**values):
                    if kind == 'model_result' and values.get('recovered_length_whitespace'):
                        metadata['recovered_length_whitespace'] = True
                    if board_version and kind == 'chunk':
                        for key, value in (values['data'].get('usage') or {}).items():
                            if type(value) is int:
                                observed_usage[key] = observed_usage.get(key, 0) + value
                    send('agent_event',agent_id=stage_id,agent_name=version+' '+stage,
                         agent_kind=stage,parent_agent_id=None if main else 'main',depth=0 if main else 1,
                         event={'type':'done' if kind=='model_result' else kind,**values})
                observed_usage = {}
                usage_key = stage if not attempt else stage+'_retry_'+str(attempt)
                try:
                    parsed,usage=call(config,backend,base_build,event,cancelled,system,user,wire(schema),stage,label=version,
                                       body={'_counselor_budget_role':'main' if main else 'subagent'},feedback_data=data)
                    if board_policy in ('P4_edit3', 'P4_edit4', 'P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness') and stage in ('draft', 'revision'):
                        working_board.normalize_draft(parsed)
                        if board_policy in ('P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness'):
                            working_board.normalize_marker(parsed)
                    if board_policy == 'P4_edit7_harness' and stage == 'working_board' and isinstance(parsed, dict):
                        from runtime import harness_primitives as hp
                        parsed = hp.normalize_note_field(parsed, 'note_ops', hp.PUBLIC_KINDS, routing_trace['note_warnings'])
                    validate(parsed,schema)
                    if checker:
                        with recovery.attempt(final=bool(attempt)) as state:
                            checker(parsed)
                        metadata.update(state.meta)
                except ValueError as exc:
                    if board_version:
                        with event_lock:
                            usages[usage_key] = observed_usage
                            traces.append({'stage':stage, 'attempt':attempt, 'status':'invalid', 'error':str(exc)})
                    raise
                if candidate_choices:
                    # Keep the existing review, checkpoint and evaluation representation.
                    decision = parsed['selection_reason']
                    decision['selected'], decision['mode'] = decision.pop('choice').split('_')
                with event_lock:
                    usages[usage_key]=usage
                    traces.append({'stage':stage,'input':copy.deepcopy(data),'output':copy.deepcopy(parsed), **metadata})
                return parsed

        def ask(stage, data, schema, main=False, checker=None):
            if not board_version:
                return ask_once(stage, data, schema, main)
            try:
                return ask_once(stage, data, schema, main, checker)
            except ValueError as exc:
                repaired = {**data, 'validation_feedback':{'stage':stage, 'error':str(exc),
                            'instruction':'이 단계의 출력만 고치세요. 오류가 난 필드와 허용 범위를 확인하세요.'}}
            return ask_once(stage, repaired, schema, main, checker, attempt=1)

        review_speech = 'review' in STAGES[version]
        final_stage='main_tools' if version=='P3rs_tools' else 'draft' if review_speech else 'main'
        observed=None
        routing_trace = {} if board_policy in ('P4_edit7', 'P4_edit7_harness') else None
        if routing_trace is not None:
            from runtime.neon_harness import public_turns, public_only
            public_turns(public)
            public_only(previous.get('working_board', {}))
        if board_version:
            turn_context = {'current_turn':sum(m['role']=='counselor' for m in public)+1,
                            'public_dialogue':public, 'numbered_dialogue':base['numbered_dialogue']}
            if session.get('planned_turns'):
                turn_context['planned_turns'] = session['planned_turns']
            board_ask = ask
            if board_policy == 'P4_edit7_harness':
                if ongoing:
                    from counselor.P4_edit7_harness3.adapter import prepare
                else:
                    from counselor.P4_edit7_harness.adapter import prepare
                board_ask, extra_state = prepare(ask, turn_context, previous, routing_trace)
            parsed, ledger, board = working_board.generate(
                board_ask, turn_context, previous, ledger, process_ids.speech_schema(SCHEMA, True),
                REVIEW, validate_speech, board_only=board_policy in ('P4_edit3','P4_edit4','P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness'), stabilized=board_policy in ('P4_edit4','P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness'), decision_points=board_policy in ('P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness'),
                everyday_language=board_policy in ('P4_edit6', 'P4_edit7', 'P4_edit7_harness'), routing_trace=routing_trace, ongoing=ongoing,
                include_bare_closing=include_bare_closing)
        elif version=='P3rs_sub_gate':
            observed=ask('observer',{**base,**memo,'guide':prompts['guide']},OBSERVER_SCHEMA)
            if observed['marker']['found']:
                retry_feedback.checked('observer',evidence_ok,[{'turn':sum(m['role']=='client' for m in public),'role':'client','quote':observed['marker']['quote']}],public)
            shown=advice_text(observed) if observed['recommend']!='continue' else '권하는 행동: 지금 상담을 이어 가기. 상담 방향은 메인이 결정합니다.'
            parsed=ask('main',{**base,'observer_guidance':shown},MAIN_SCHEMA,True)
            parsed['marker']=observed['marker']
        elif version=='P3rs_tools':
            parsed,ledger,tool_trace,tool_usage=self.tools_turn(config,settings,base,prompts,ledger,public,backend,base_build,send,cancelled,speech,revised,modern)
            traces.extend(tool_trace);usages['main_tools']=tool_usage
        else:
            data={**base,**memo}
            if version=='P3rs_observe':
                observations=ask('observe',{**base,**memo},OBSERVE)
                for o in observations['observations']:retry_feedback.checked('observe',evidence_ok,o['evidence'],public)
                # No action recommendation, advice or private records enter this handoff.
                data={**base,'observations':observations}
            if family in ('P3rs_ledger','P3rs_full','P3rs_followup'):
                ledger_input={**base,'events':tracking.input_events(ledger) if modern else ledger}
                ledger_schema=tracking.LEDGER if modern else LEDGER
                if use_scene:
                    ledger_input['previous_scene_state']=previous.get('scene_state', {'active': [], 'deferred': []})
                    ledger_schema=obj(**ledger_schema['properties'],scene_state=scene.STATE)
                updates=ask('ledger',ledger_input,ledger_schema)
                ledger=retry_feedback.checked('ledger',tracking.apply_updates if revised else update_ledger,ledger,updates['updates'],public)
                data={**base,'events':tracking.input_events(ledger) if modern else ledger,'followup_events':tracking.summary(ledger)} if revised else {**base,'events':ledger}
            if use_scene:
                if family == 'P3rs_ledger':
                    scene_state = updates['scene_state']
                else:
                    empty_state = {'active': [], 'deferred': []}
                    scene_schema = scene.SCOPE_STATE if version in SCOPE_VERSIONS else scene.STATE
                    if version == 'P4_edit1':
                        empty_state['agenda'] = []
                        scene_schema = scene.public_agenda_state(sum(m['role'] == 'client' for m in public))
                    scene_input = {**data, 'previous_scene_state': previous.get('scene_state', empty_state)}
                    scene_state = ask('scene', scene_input, scene_schema)
                data['scene_state'] = scene_state
            if version=='P3rs_followup':
                plan=ask('followup',data,tracking.PLAN if modern else followup.PLAN)
                if modern:retry_feedback.checked('followup',tracking.validate_plan,plan,ledger)
                if plan['priority']=='followup':
                    if plan['event_turn'] not in {e['event_turn'] for e in ledger}:
                        raise ValueError('후속 우선 계획의 대상 사건이 없습니다.')
                    speech=copy.deepcopy(speech)
                    # Adjusting the selected proposal can itself be a suggestion; the review
                    # checks that it addresses the selected issue rather than opening new work.
                    if not modern or plan['method']!='adjust':
                        speech['properties']['move']['enum']=[m for m in MOVES if m not in INTERVENTIONS]
                        if modern:speech['properties']['interventions']['maxItems']=0
                elif plan['event_turn']!=0:raise ValueError('새 작업 계획의 사건 번호는 0이어야 합니다.')
                data['followup_plan']=plan
            if version=='P3rs_hypothesis':
                result=ask('hypothesis',{**base,'events':ledger,'previous_hypotheses':hypotheses},HYPOTHESIS)
                known={e['event_turn'] for e in ledger};seen=set()
                for h in result['hypotheses']:
                    if h['event_turn'] not in known or h['event_turn'] in seen:raise ValueError('대안 해석 대상 오류')
                    seen.add(h['event_turn'])
                    for a in h['alternatives']:evidence_ok(a['support']+a['against'],public)
                hypotheses=result['hypotheses']
                data={**base,'events':ledger,'hypotheses':hypotheses}
            if family in ('P3rs_dual','P3rs_full'):
                candidate_input=copy.deepcopy(data)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures={s:pool.submit(copy_context().run,ask,s,candidate_input,process.candidate_schema(CANDIDATE) if modern and s=='checking' else CANDIDATE) for s in ('intervention','checking')}
                    candidates={s:f.result() for s,f in futures.items()}
                for stage,c in candidates.items():
                    with retry_feedback.stage(stage):
                        evidence_ok(c['evidence'],public,allow_close_quote=version in P4_VERSIONS)
                        allowed=('none','suggest','interpret','task') if stage=='intervention' else ('none','check_in','rupture_explore')
                        if c['action'] not in allowed:raise ValueError('담당 범위를 벗어난 후보 행동')
                        if stage=='checking' and c['action']!='none' and not 1<=c['target_turn']<=sum(m['role']=='client' for m in public):raise ValueError('확인 후보의 대상 턴 오류')
                        if modern and stage=='checking' and c['response_assessment']['event_turn']>sum(m['role']=='client' for m in public):
                            raise ValueError('반응 판단 대상이 공개 대화에 없습니다.')
                data={**data,'candidates':candidates}
            if layer == 'plan':
                plan_input = data
                if version == 'P4_edit1':
                    plan_input = {**data, 'previous_plan': previous.get('previous_plan')}
                data['action_plan'] = ask('plan', plan_input, scene.SCOPE_PLAN if version in SCOPE_VERSIONS else scene.PLAN)
            parsed=ask('draft' if review_speech else 'main',data,speech,True)
            retry_feedback.checked(final_stage,validate_speech,parsed,public,speech)
            if modern and version=='P3rs_followup':
                review=ask('focus_review',{**base,'followup_plan':plan,'events':tracking.summary(ledger),'draft':parsed},process.REVIEW)
                if review['decision']=='revise':
                    final_stage='revision'
                    parsed=ask('revision',{**data,'draft':parsed,'focus_review':review},speech,True)
                    retry_feedback.checked(final_stage,validate_speech,parsed,public,speech)
                # Review is an LLM judgment; one revision is not a verified semantic pass.
            if review_speech:
                recent=[{k:r[k] for k in ('counselor_turn','move','check','explore') if k in r} for r in records[-3:]]
                review_data = {**base,'draft':parsed,'events':ledger,'recent_actions':recent}
                if version in P4_VERSIONS:
                    review_data.update(events=tracking.input_events(ledger), scene_state=data['scene_state'],
                                       action_plan=data['action_plan'])
                review=ask('review',review_data,REVIEW)
                if review['decision']=='revise':
                    final_stage='revision'
                    parsed=ask('revision',{**data,'draft':parsed,'review':review},speech,True)
        with retry_feedback.stage(final_stage):
            if not board_version:
                validate_speech(parsed,public,speech)
            save_record = edit4.record if board_policy in ('P4_edit4', 'P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness') else record
            row,pending,unchecked=save_record(parsed,public,pending,unchecked)
            if observed:
                row['observer']={**observed,'followed':followed(observed,parsed),'shown':shown}
            if board_version:
                row.update(selection_reason=parsed['selection_reason'], followup_updates=parsed.get('followup_updates', []),
                           process_revision=process_ids.REVISION)
            elif revised:
                if family=='P3rs_dual':
                    decision=parsed['selection_reason'];selected=decision['selected']
                    if modern:
                        process_ids.validate_decision(parsed,data['candidates'])
                        row['response_assessment']=copy.deepcopy(data['candidates']['checking']['response_assessment'])
                    elif selected in ('intervention','checking'):
                        candidate=data['candidates'][selected]
                        target=parsed['check_turn'] if parsed['move']=='check_in' else parsed['rupture_turn'] if parsed['move']=='rupture_explore' else 0
                        if candidate['action']=='none' or parsed['move']!=candidate['action'] or target!=candidate['target_turn']:
                            raise ValueError('선택한 후보와 최종 행동/대상이 다릅니다. 수정한 행동은 other로 기록하세요.')
                    row['selection_reason']=copy.deepcopy(decision)
                if version=='P3rs_followup':
                    row['followup_plan']=copy.deepcopy(plan)
                    if modern:row['focus_review']={**copy.deepcopy(review),'revision_requested':review['decision']=='revise','revision_rechecked':False}
                    target=parsed['check_turn'] if parsed['move']=='check_in' else parsed['rupture_turn'] if parsed['move']=='rupture_explore' else 0
                    if modern and parsed['reaction_check']['kind']!='none':target=parsed['reaction_check']['target_turn']
                    if plan['priority']=='followup' and target and target!=plan['event_turn']:
                        raise ValueError('후속 계획과 확인 질문의 대상이 다릅니다.')
                row.update(followup_updates=copy.deepcopy(parsed['followup_updates']),process_revision=process_ids.REVISION if modern else '20261113')
                ledger=tracking.finish(ledger,parsed,public)
            else:ledger=commit_ledger(ledger,parsed,row['counselor_turn'])
        row['pipeline']={'version':version,'stages':traces,'llm_calls':sum(1 for t in traces if t.get('type')!='tool'),
                         'tool_calls':sum(t.get('type')=='tool' for t in traces),'agent_usage':usages}
        if routing_trace is not None:
            row['pipeline'].update(routing_trace)
            row['working_board'] = board
        checkpoint={'version':version,'records':records+[row],'pending':pending,'unchecked':unchecked,
                    'events':ledger,'hypotheses':hypotheses,'prompt_bundle':prompts}
        if board_policy == 'P4_edit7_harness':
            checkpoint.update(extra_state)
            row['public_clinical_notes'] = extra_state['public_clinical_notes']
        if use_scene:
            checkpoint['scene_state'] = scene_state
        if board_version:
            checkpoint['working_board'] = board
        if version == 'P4_edit1':
            checkpoint['previous_plan'] = {k: data['action_plan'][k] for k in ('direction', 'next_action')}
        total={}
        for usage in usages.values():
            for k,v in usage.items():
                if type(v) in (int,float):total[k]=total.get(k,0)+v
        send('version_event',version=version,section='rupture',action='recorded',data=row)
        return parsed['utterance'].strip(),checkpoint,total

    @retry_feedback.stage('main_tools')
    def tools_turn(self,config,settings,base,prompts,ledger,public,backend,builder,emit,cancelled,speech=SCHEMA,revised=False,modern=False):
        tracking=process_ids if modern else followup
        schemas={
            'list_open_events':obj(),
            'read_public_turns':obj(turns=array(TURN,6)),
            'update_event':tracking.UPDATE if modern else UPDATE,
            'finish_counselor_utterance':speech,
        }
        if modern:
            del schemas['list_open_events'];del schemas['read_public_turns']
        descriptions={'list_open_events':'아직 확인·정리되지 않은 자기 제안·해석 사건을 읽습니다.',
                      'read_public_turns':'지정한 턴의 공개 대화만 읽습니다.',
                      'update_event':'공개 근거로 사건 하나를 갱신합니다. 이번 턴 최대 한 번. 발화 확정 시에만 저장됩니다.',
                      'finish_counselor_utterance':'관찰·행동·대상과 최종 상담사 발화를 확정합니다.'}
        if modern:descriptions['update_event']='새 공개 반응을 사건별로 한 번 갱신합니다. 미확인 유지도 가능합니다. 필수 대상 갱신 후 발화를 확정합니다.'
        definitions=[{'type':'function','function':{'name':n,'description':descriptions[n],'parameters':s}} for n,s in schemas.items()]
        output={};trace=[];done={};working=copy.deepcopy(ledger);used=[]
        required=process.required_updates(ledger,public) if modern else []
        updated=set();budget=max(4,len(required)+1)
        user={**base,'open_event_count':sum(e['status']!='answered' or bool(revised and e.get('unresolved')) for e in ledger),'tool_budget':3}
        if revised:user.update(followup_events=tracking.summary(ledger),recent_interventions=tracking.input_events(ledger[-3:]) if modern else copy.deepcopy(ledger[-3:]))
        if modern:user.update(required_update_turns=required,tool_budget=budget-1,memo_contract=process_ids.REVISION)
        payload=builder(config,{'system_prompt':process_ids.instructions(settings['counselor_system_prompt'],'main_tools') if modern else settings['counselor_system_prompt'],
            'messages':[{'role':'user','content':prompts['user'].replace('{{input}}',json.dumps(user,ensure_ascii=False))}],
            'generation':copy.deepcopy(config['generation']),'_counselor_budget_role':'main'},definitions,False)
        class Tools:
            opts={'max_calls':budget,'max_result_chars':4000000};requires_finalize=True
            @retry_feedback.stage('main_tools')
            def call(self,name,args):
                nonlocal working
                if name not in names():raise ValueError('현재 허용되지 않는 상담사 도구')
                validate(args,schemas[name])
                if name=='list_open_events':result={'events':[e for e in working if e['status']!='answered' or (revised and e.get('unresolved'))]}
                elif name=='read_public_turns':
                    rows=[]
                    for t in args['turns']:
                        selected=public[2*(t-1):2*t]
                        if not selected:raise ValueError('존재하지 않는 공개 턴')
                        rows.append({'turn':t,'messages':selected})
                    result={'turns':rows}
                elif name=='update_event':
                    if modern and args['event_turn'] not in set(required)-updated:raise ValueError('남은 필수 갱신 대상을 선택하세요.')
                    working=(tracking.apply_updates if revised else update_ledger)(working,[args],public)
                    updated.add(args['event_turn']);result={'staged':True,'remaining_required_updates':[t for t in required if t not in updated]}
                    if modern:result['updated_event']=tracking.view(next(e for e in working if e['event_turn']==args['event_turn']))
                else:
                    validate_speech(args,public,speech);output.update(copy.deepcopy(args));result={'accepted':True}
                used.append(name);trace.append({'type':'tool','name':name,'arguments':copy.deepcopy(args),'result':copy.deepcopy(result)})
                return {'structuredContent':result}
            def terminal_response(self):return output.get('utterance')
        def names():
            if modern:
                if set(required)-updated:return ['update_event']
                return ['finish_counselor_utterance']
            if len(used)>=3:return ['finish_counselor_utterance']
            return [n for n in schemas if n!='update_event' or n not in used]
        def prepare(req,iteration):
            if iteration>budget:raise ValueError('상담사 도구 호출 한도 초과')
            retry_feedback.inject(req,'main_tools',user)
            allowed=names();req['tools']=[d for d in definitions if d['function']['name'] in allowed]
            req['tool_choice']={'type':'function','function':{'name':allowed[0]}} if len(allowed)==1 else 'required'
            req['parallel_tool_calls']=False
            trace.append({'stage':'main_tools','input':copy.deepcopy(req)})
            if iteration==1:emit('request',payload=copy.deepcopy(req),phase='자율 메모 도구',iteration=iteration)
        def event(kind,**data):
            if kind=='done':done.update(data)
            else:emit(kind,**data)
        run_turn({**config,'_prepare_payload':prepare},payload,Tools(),backend.upstream,backend.stream_events,backend.inspect_prompt,event,cancelled,[])
        if not output:raise ValueError('상담사 발화가 확정되지 않았습니다.')
        return output,working,trace,done.get('usage',{})


RUNTIMES={v:Variant(v) for v in VERSIONS}
