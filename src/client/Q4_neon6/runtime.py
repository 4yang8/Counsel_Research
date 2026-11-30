"""Neon pull client with an everyday speaking voice and a session-aware review."""
import json
import time
import re

from client.Q3.profile_context import resolve_selection, routing_schema
from client.Q4_neon2.runtime import instruction, sources, check_review as check_role
from runtime.experiment_schema import enum, obj
from client.Q4_neon4.runtime import Neon4Runtime, SPEECH, STAGE, STATE, choices
from client.memory_access.cm_runtime import validate_links
from client.memory_access.memory import chunk
from client.memory_access.runtime import LOCK, MemoryRuntime, context, load, path
from counselor.P1.runtime import write
from runtime import neon_harness as nh, reasoning_budget
from runtime.cancellation import Cancelled
from runtime.session_farewell import check_early_goodbye

REVIEW = obj(decision=enum('keep', 'revise'), issue=enum('없음', '화자 혼선', '비공개 유출', '의도 반전'),
             replacement={'type': 'string', 'maxLength': 1200})
TURN_MARK = re.compile(r'(?<![a-z])turn\s*#?\s*\d+|(?:제\s*)?\d+\s*(?:번째\s*)?턴|턴\s*#?\s*\d+', re.I)
META = re.compile(r'확인\s*루프|메커니즘|프레이밍|봉인의\s*외곽선|경계의\s*층위')


def check_client_draft(text, early):
    if len(re.findall('[가-힣0-9]', text)) <= 3:
        raise ValueError('내담자의 뜻을 한글·숫자 네 글자 이상으로 전하세요.')
    if TURN_MARK.search(text):
        raise ValueError('턴 번호 표기를 빼고 상대에게 직접 말하세요.')
    if META.search(text):
        raise ValueError('분석 용어를 일상에서 쓰는 말로 바꾸세요.')
    if early:
        check_early_goodbye(text)


def speech_input(profile, data, inner):
    position = inner['private_position']
    intent = position['intended_message'].splitlines()
    action = inner['response_plan']['action']
    tone = re.split(r'[.,;:!?。\n]', action.strip(), maxsplit=1)[0]
    return dict(basic_profile=profile, session_progress=data['session_progress'],
                recent_dialogue=data['[Recent Dialogue Window]'],
                core_intent=next((line.strip() for line in intent if line.strip()), ''),
                keep_unspoken=position['withheld_content'], tone_cue=tone[:32].strip())


class Neon6Runtime(Neon4Runtime):
    def __init__(self):
        MemoryRuntime.__init__(self, 'Q4_neon6')
        self.TOOLS = [STAGE, nh.PUBLIC_TOOL]

    def execute(self, config, payload, client, upstream, frames, inspect, emit, cancelled, original, base_build, mode, runtime):
        start = time.monotonic()
        body = config['_request_body']
        ctx = context(config, body, runtime)
        turn, audience = ctx['turn'], body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        build = reasoning_budget.wrap_builder(base_build, body.get('client_reasoning_budgets'))
        h = nh.Harness(audience, config, build, upstream, frames, inspect, emit, cancelled,
                       body['memory_options']['input_char_limit'])
        state, prior, records, traits, backgrounds = sources(ctx, audience, public)
        router = nh.layers({'basic_profile': state['basic_profile'], 'traits': traits, 'backgrounds': backgrounds}, public, turn)
        state['selected_traits'] = h.structured('trait_router', body['memory_router_prompt'], router,
                 routing_schema(traits, backgrounds), lambda x: resolve_selection(x, traits, backgrounds))
        data = self.turn_input(body, state, public, turn, audience)

        def dispatch(name, args):
            if name == 'inspect_public_turn':
                return nh.inspect_public(public, args['turns'], turn)
            if name == 'inspect_private_turn':
                if not set(args['turns']) <= records.keys():
                    raise ValueError('색인에 비공개 기록이 있는 과거 턴을 선택하세요.')
                return [chunk(records[t]) for t in args['turns']]
            validate_links(args['experience_links'], [r['turn'] for r in public if r['turn'] < turn], turn)
            return {'accepted': True}

        inner = h.loop('client', instruction(body, audience), data, lambda left: choices(audience, left),
                       dispatch, 'stage_client_inner')
        # Only this turn's committed choices cross into speech generation, for both conditions.
        # Keep the private historical index and relationship appraisal out of the speech prompt.
        position = inner['private_position']
        speech_data = speech_input(state['basic_profile'], data, inner)
        prompts = body['cm_prompts']
        early = turn < data['session_progress']['planned_turns'] - 4
        gate_retries = 0

        def check_draft(value):
            nonlocal gate_retries
            try:
                check_client_draft(value['utterance'], early)
            except ValueError:
                gate_retries += 1
                raise
            return value

        draft = h.structured('speech', prompts['speech'], speech_data, SPEECH, check_draft, main=True)
        review_data = dict(core_intent=speech_data['core_intent'], keep_unspoken=speech_data['keep_unspoken'],
                           latest_counselor_utterance=public[-1]['content'], client_draft_utterance=draft['utterance'])

        def check_revision(value):
            check_role(value, public[-1]['content'])
            if value['decision'] == 'revise':
                check_client_draft(value['replacement'], early)
            return value

        review = h.structured('review', prompts['review'], review_data, REVIEW, check_revision)
        speech = (review['replacement'] if review['decision'] == 'revise' else draft['utterance']).strip()
        state_data = {**speech_data, 'confirmed_utterance': speech, 'current_interpretation': inner['appraisal'],
                      'current_wish': position['actual_wish'], 'current_stance': position['counselor_stance']}
        if prior:
            state_data['relational_state'] = prior
        updated = h.structured('state', prompts['state'], state_data, STATE)
        retrieved = h.trace['retrieved_turns']['private']
        visible = [chunk(records[t]) for t in retrieved]
        trace = dict(h.trace, version=self.version, review=review, code_gate_retries=gate_retries,
                     review_decision=review['decision'], review_issue=review['issue'], agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        record = dict(turn=turn, turn_id=config['_turn_info']['turn_id'], condition=self.version, memory_mode=audience,
                      utterance=speech, inner=inner, counselor_utterance=public[-1]['content'],
                      selected_traits=state['selected_traits'], selected_turns=retrieved, retrieved_turns=retrieved,
                      memory_input=visible, selection={'selected_turns': retrieved}, agent_usage=h.usage,
                      relational_state=updated['relational_state'], episodic_index={**updated['episodic_index'],
                      'turn': turn, 'public_gist': speech[:140]}, pipeline=trace,
                      metrics={'llm_usage': h.total(), 'latency_ms': round((time.monotonic()-start)*1000),
                               'injected_turns': retrieved})
        history = [*ctx['public'], {'role': 'client', 'content': speech}]
        saved = dict(signature=ctx['signature'], revision=ctx['saved']['revision']+1, records=[*ctx['records'], record],
                     public_dialogue=history, options=body['memory_options'], cm_prompts=body['cm_prompts'],
                     relational_state=record['relational_state'], router_prompt=body['memory_router_prompt'],
                     selector_prompt=body['memory_selector_prompt'])
        sid = config['_turn_info']['session_id']
        with LOCK:
            if load(config, self.version, sid) != ctx['saved']:
                raise ValueError('Neon 내담자 상태가 다른 실행에 의해 변경됐습니다.')
            if cancelled():
                raise Cancelled('Neon 내담자 상태 확정 전 중단')
            target = path(config, self.version, sid)
            target.parent.mkdir(parents=True, exist_ok=True)
            write(target, json.dumps(saved, ensure_ascii=False))
        emit('version_event', version=self.version, section='utterance', action='committed', data={'content': speech})
        main = {k: sum(v.get(k, 0) for s,v in h.usage.items() if s.startswith('client_') or s == 'speech') for k in h.total()}
        emit('done', response=speech, response_source='committed_utterance', finish_reason='stop', usage=h.total(),
             main_usage=main, subagent_usage={k:v-main[k] for k,v in h.total().items()}, agent_usage=h.usage,
             experiment_version=self.version, history=[{'role':'user' if r['role']=='counselor' else 'assistant',
                                                  'content':r['content']} for r in history])
