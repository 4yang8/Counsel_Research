"""Pull-based client. History access is decided before building any model input."""
import json
import re
import time

from client.Q3.profile_context import resolve_selection, routing_schema
from client.memory_access.cm_runtime import LINK, validate_links
from client.memory_access.memory import chunk
from client.memory_access.runtime import LOCK, STANCE_STAGE, MemoryRuntime, context, load, path
from counselor.P1.runtime import write
from runtime import neon_harness as nh, reasoning_budget
from runtime.cancellation import Cancelled
from runtime.experiment_schema import array, enum, obj

VERSION = 'Q4_neon2'
SHORT = {'type': 'string', 'maxLength': 180}
WORDS = {'type': 'string', 'minLength': 1, 'maxLength': 1200}
RELATION = obj(**{k: SHORT for k in ('perceived_counselor_attitude', 'trust_and_safety',
                                      'unresolved_tension', 'active_boundaries')})
FIELDS = STANCE_STAGE['function']['parameters']['properties']
INDEX = obj(public_gist=SHORT, private_gist={'type':'string','maxLength':35}, tags=array({'type':'string','maxLength':8}, 3),
            status=enum('voiced', 'partial', 'withheld', 'uncertain'))
COMMIT = nh.tool('commit_client_turn', '이번 내면·공개 발화 초안·관계 상태·색인을 함께 제출합니다.',
                 obj(**FIELDS, experience_links=array(LINK, 8), utterance=WORDS, relational_state=RELATION,
                     relief_evidence=obj(unresolved_tension=SHORT, active_boundaries=SHORT), episodic_index=INDEX))
REVIEW = obj(decision=enum('keep', 'revise'), issue=enum('없음', '범위 왜곡', '화자 혼선', '심각한 반복'),
             replacement={'type':'string','maxLength':1200})
PULL = ('색인의 경계·긴장·보류 단서가 현재 질문이나 제안과 맞닿고 당시 마음이 판단에 중요하면, '
        '추측하기 전에 inspect_private_turn으로 당시 원문과 보류 이유를 확인하세요.')


def sources(ctx, audience, public):
    from client.Q4_neon.runtime import sources as original_sources
    state, relation, records, traits, backgrounds = original_sources(ctx, audience, public)
    for entry in state['episodic_index']:
        if 'private_gist' in entry:
            entry['private_gist'] = entry['private_gist'][:35]
            entry['tags'] = [tag[:8] for tag in entry['tags'][:3]]
    return state, relation, records, traits, backgrounds


def instruction(body, audience):
    return body['system_prompt'] + ('\n' + PULL if audience == 'provided' else '')


def review_input(draft, public, turn):
    recent = [r['content'] for r in public if r['role'] == 'client'][-3:]
    return {'current_turn':turn, 'latest_counselor_utterance':public[-1]['content'],
            'client_draft_utterance':draft['utterance'], 'recent_client_utterances':recent,
            'message_to_convey':draft['private_position']['intended_message']}


def check_review(value, latest):
    replacement = value['replacement'].strip()
    if value['decision'] == 'keep':
        if value['issue'] != '없음' or replacement:
            raise ValueError('keep에는 없음과 빈 replacement를 사용하세요.')
    elif (value['issue'] == '없음' or not replacement or replacement == latest.strip()
          or re.search(r'(?:계셨군요|으셨군요|상담자로서)', replacement)):
        raise ValueError('수정 이유와 내담자가 직접 건넬 1인칭 발화를 작성하세요.')
    return value


def choices(audience, remaining):
    if remaining == 1:
        return [COMMIT]
    return [nh.PUBLIC_TOOL, *([nh.PRIVATE_TOOL] if audience == 'provided' else []), COMMIT]


class Neon2Runtime(MemoryRuntime):
    def __init__(self):
        super().__init__(VERSION)
        self.TOOLS = [COMMIT, nh.PUBLIC_TOOL]

    def specification(self):
        spec = super().specification()
        spec.update(description='한 줄 색인에서 필요한 경험을 자율 조회하고 공개 발화의 의도와 범위를 검토합니다.',
                    subagent_prompts=[{'kind': 'trait_router', 'label': '공개 특성 라우터'},
                                      {'kind': 'review', 'label': '의도·범위 검토'}])
        return spec

    def build(self, config, body, runtime, base_build, preview=False):
        ctx = context(config, body, runtime, preview)
        mode = body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        state, *_ = sources(ctx, mode, public)
        data = nh.layers(state, public, ctx['turn'], private=mode == 'provided')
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
        data = nh.layers(state, public, turn, private=audience == 'provided')

        def dispatch(name, args):
            if name == 'inspect_public_turn':
                return nh.inspect_public(public, args['turns'], turn)
            if name == 'inspect_private_turn':
                if not set(args['turns']) <= records.keys():
                    raise ValueError('색인에 비공개 기록이 있는 과거 턴을 선택하세요.')
                return [chunk(records[t]) for t in args['turns']]
            validate_links(args['experience_links'], [r['turn'] for r in public if r['turn'] < turn], turn)
            return {'accepted': True}

        draft = h.loop('client', instruction(body, audience), data, lambda left: choices(audience, left),
                       dispatch, 'commit_client_turn')
        relation = dict(draft['relational_state'])
        carried = []
        for field, quote in draft['relief_evidence'].items():
            if prior.get(field) and relation[field] != prior[field]:
                if not quote.strip() or not any(quote.strip() in r['content'] for r in public):
                    relation[field] = prior[field]
                    carried.append(field)
        inner = {k: draft[k] for k in (*FIELDS, 'experience_links')}
        review_data = review_input(draft, public, turn)
        review = h.structured('review', body['cm_prompts']['review'], review_data, REVIEW,
                              lambda value: check_review(value, public[-1]['content']))
        speech = (review['replacement'] if review['decision'] == 'revise' else draft['utterance']).strip()
        retrieved = h.trace['retrieved_turns']['private']
        visible = [chunk(records[t]) for t in retrieved]
        trace = dict(h.trace, version=VERSION, preserved_relation_fields=carried, review=review, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        record = dict(turn=turn, turn_id=config['_turn_info']['turn_id'], condition=VERSION, memory_mode=audience,
                      utterance=speech, inner=inner, counselor_utterance=public[-1]['content'],
                      selected_traits=state['selected_traits'], selected_turns=retrieved, retrieved_turns=retrieved,
                      memory_input=visible, selection={'selected_turns': retrieved}, agent_usage=h.usage,
                      relational_state=relation, episodic_index={**draft['episodic_index'],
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
            if load(config, VERSION, sid) != ctx['saved']:
                raise ValueError('Neon 내담자 상태가 다른 실행에 의해 변경됐습니다.')
            if cancelled():
                raise Cancelled('Neon 내담자 상태 확정 전 중단')
            target = path(config, VERSION, sid)
            target.parent.mkdir(parents=True, exist_ok=True)
            write(target, json.dumps(saved, ensure_ascii=False))
        emit('version_event', version=VERSION, section='utterance', action='committed', data={'content': speech})
        main = {k: sum(v.get(k, 0) for s,v in h.usage.items() if s.startswith('client_')) for k in h.total()}
        emit('done', response=speech, response_source='committed_utterance', finish_reason='stop', usage=h.total(),
             main_usage=main, subagent_usage={k:v-main[k] for k,v in h.total().items()}, agent_usage=h.usage,
             experiment_version=VERSION, history=[{'role':'user' if r['role']=='counselor' else 'assistant',
                                                  'content':r['content']} for r in history])
