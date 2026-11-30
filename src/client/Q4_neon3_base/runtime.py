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
from client.Q4_neon2 import runtime as parent
from client.Q4_neon2.runtime import FIELDS, instruction, review_input, sources

# Empty drafts can reach review; only reviewed public speech is committed.
COMMIT = deepcopy(parent.COMMIT)
COMMIT['function']['parameters']['properties']['utterance']['minLength'] = 0
REVIEW = deepcopy(parent.REVIEW)
REVIEW['properties']['issue']['enum'].append('무발화·단답')


def short_reply(speech):
    return len(re.findall(r'[가-힣0-9]', speech)) <= 3


def check_review(value, latest, draft):
    parent.check_review(value, latest)
    if short_reply(draft) and value['decision'] != 'revise':
        raise ValueError('무발화·단답 초안은 revise로 현재 상태를 한 문장으로 전하세요.')
    if value['decision'] == 'revise' and short_reply(value['replacement']):
        raise ValueError('replacement에 내담자가 직접 전할 현재 상태나 조건을 한 문장으로 작성하세요.')
    return value


def choices(audience, remaining):
    return [*parent.choices(audience, remaining)[:-1], COMMIT]


class Neon3Runtime(MemoryRuntime):
    def __init__(self, version):
        super().__init__(version)
        self.TOOLS = [COMMIT, nh.PUBLIC_TOOL]

    def specification(self):
        spec = super().specification()
        spec.update(description='한 줄 색인에서 필요한 경험을 자율 조회하고 공개 발화의 의도와 범위를 검토합니다.',
                    subagent_prompts=[{'kind': 'trait_router', 'label': '공개 특성 라우터'},
                                      {'kind': 'review', 'label': '의도·범위 검토'}])
        return spec

    def turn_input(self, body, state, public, turn, audience):
        data = nh.layers(state, public, turn, private=audience == 'provided')
        if self.version == 'Q4_neon3_pace':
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
                              lambda value: check_review(value, public[-1]['content'], draft['utterance']))
        speech = (review['replacement'] if review['decision'] == 'revise' else draft['utterance']).strip()
        retrieved = h.trace['retrieved_turns']['private']
        visible = [chunk(records[t]) for t in retrieved]
        trace = dict(h.trace, version=self.version, preserved_relation_fields=carried, review=review, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        record = dict(turn=turn, turn_id=config['_turn_info']['turn_id'], condition=self.version, memory_mode=audience,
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
            if load(config, self.version, sid) != ctx['saved']:
                raise ValueError('Neon 내담자 상태가 다른 실행에 의해 변경됐습니다.')
            if cancelled():
                raise Cancelled('Neon 내담자 상태 확정 전 중단')
            target = path(config, self.version, sid)
            target.parent.mkdir(parents=True, exist_ok=True)
            write(target, json.dumps(saved, ensure_ascii=False))
        emit('version_event', version=self.version, section='utterance', action='committed', data={'content': speech})
        main = {k: sum(v.get(k, 0) for s,v in h.usage.items() if s.startswith('client_')) for k in h.total()}
        emit('done', response=speech, response_source='committed_utterance', finish_reason='stop', usage=h.total(),
             main_usage=main, subagent_usage={k:v-main[k] for k,v in h.total().items()}, agent_usage=h.usage,
             experiment_version=self.version, history=[{'role':'user' if r['role']=='counselor' else 'assistant',
                                                  'content':r['content']} for r in history])
