"""Pull-based client. History access is decided before building any model input."""
import json
from copy import deepcopy
import re
import time

from client.Q3.profile_context import resolve_selection, routing_schema
from client.memory_access.cm_runtime import validate_links
from client.memory_access.memory import chunk
from client.memory_access.runtime import LOCK, MemoryRuntime, context, load, path
from counselor.P1.runtime import write
from runtime import neon_harness as nh, reasoning_budget
from runtime.cancellation import Cancelled
from runtime.neon3 import session_progress
from runtime.experiment_schema import obj
from client.Q4_neon2 import runtime as parent
from client.Q4_neon2.runtime import FIELDS, instruction, review_input, sources

STAGE = nh.tool('stage_client_inner', '이번 턴의 내면과 표현 의도만 확정합니다.',
                obj(**FIELDS, experience_links=parent.COMMIT['function']['parameters']['properties']['experience_links']))
SPEECH = obj(utterance={**parent.WORDS, 'minLength': 0})
STATE = obj(relational_state=parent.RELATION, episodic_index=parent.INDEX)
REVIEW = deepcopy(parent.REVIEW)
REVIEW['properties']['issue']['enum'].extend(['무발화·단답', '턴 표기'])
TURN_LABEL = re.compile(r'(?<![A-Za-z])turn\s*#?\s*\d+', re.I)


def check_speech(speech):
    if TURN_LABEL.search(speech):
        raise ValueError('공개 발화에서 영문 턴 번호를 빼고 내담자의 말로 표현하세요.')
    if len(re.findall(r'[가-힣0-9]', speech)) <= 3 or len(speech.split()) < 2:
        raise ValueError('침묵이나 한 단어 대신 이번 의도와 조건을 한 문장으로 전하세요.')


def check_review(value, latest, draft):
    parent.check_review(value, latest)
    check_speech(value['replacement'] if value['decision'] == 'revise' else draft)
    return value


def choices(audience, remaining):
    return [*parent.choices(audience, remaining)[:-1], STAGE]


class Neon4Runtime(MemoryRuntime):
    def __init__(self):
        super().__init__('Q4_neon4')
        self.TOOLS = [STAGE, nh.PUBLIC_TOOL]

    def specification(self):
        spec = super().specification()
        spec.update(description='내면 확정 → 공개 발화 → 경량 검토 → 관계 상태 갱신',
                    subagent_prompts=[{'kind': k, 'label': label} for k, label in (
                        ('trait_router','공개 특성 라우터'), ('speech','공개 발화'), ('review','발화 검토'), ('state','관계 상태 갱신'))])
        return spec

    def turn_input(self, body, state, public, turn, audience):
        data = nh.layers(state, public, turn, private=audience == 'provided')
        data['session_progress'] = session_progress(turn, body.get('planned_turns', 30))
        return data

    def build(self, config, body, runtime, base_build, preview=False):
        ctx = context(config, body, runtime, preview)
        mode = body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        state, *_ = sources(ctx, mode, public)
        data = self.turn_input(body, state, public, ctx['turn'], mode)
        h = nh.Harness(mode, config, base_build, None, None, None, None, None, body['memory_options']['input_char_limit'])
        return h.request('client', instruction(body, mode), data, main=True, tools=choices(mode, nh.MAX_STEPS), preview=preview)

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
        speech_data = {'session_progress': data['session_progress'], 'recent_dialogue': data['[Recent Dialogue Window]'],
                       'message_to_convey': position['intended_message'], 'keep_unspoken': position['withheld_content'],
                       'expression_plan': inner['response_plan']}
        prompts = body['cm_prompts']
        draft = h.structured('speech', prompts['speech'], speech_data, SPEECH, main=True)
        review_data = review_input({**draft, 'private_position':position}, public, turn)
        review = h.structured('review', prompts['review'], review_data, REVIEW,
                              lambda value: check_review(value, public[-1]['content'], draft['utterance']))
        speech = (review['replacement'] if review['decision'] == 'revise' else draft['utterance']).strip()
        check_speech(speech)
        state_data = {**speech_data, 'confirmed_utterance': speech, 'current_interpretation': inner['appraisal'],
                      'current_wish': position['actual_wish'], 'current_stance': position['counselor_stance']}
        if prior:
            state_data['relational_state'] = prior
        updated = h.structured('state', prompts['state'], state_data, STATE)
        retrieved = h.trace['retrieved_turns']['private']
        visible = [chunk(records[t]) for t in retrieved]
        trace = dict(h.trace, version=self.version, review=review, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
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
