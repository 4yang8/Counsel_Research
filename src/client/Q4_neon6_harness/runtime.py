"""Neon pull client with an everyday speaking voice and a session-aware review."""
import json
import time

from client.Q3.profile_context import resolve_selection, routing_schema
from client.Q4_neon2.runtime import instruction, sources, check_review as check_role
from runtime.experiment_schema import obj
from client.Q4_neon4.runtime import Neon4Runtime, SPEECH, STAGE, choices
from client.memory_access.cm_runtime import validate_links
from client.memory_access.memory import chunk
from client.memory_access.runtime import LOCK, MemoryRuntime, context, load, path
from counselor.P1.runtime import write
from runtime import neon_harness as nh, reasoning_budget
from runtime.cancellation import Cancelled
from client.Q4_neon2.runtime import INDEX
from client.Q4_neon6.runtime import REVIEW, check_client_draft, speech_input
from runtime import harness_primitives as hp


NOTE_STATE = obj(note_ops=hp.note_schema(hp.PRIVATE_KINDS), episodic_index=INDEX)


def last_record(ctx):
    return ctx['records'][-1] if ctx['records'] else {}


def note_sources(ctx, audience, public):
    state, _, records, traits, backgrounds = sources(ctx, audience, public)
    state.pop('relational_state', None)
    notes = []
    if audience == 'provided':
        notes = last_record(ctx).get('private_notes', [])
        state['private_notes'] = notes
    return state, notes, records, traits, backgrounds


def relation(notes):
    def summary(kind):
        return ' / '.join(n['content'] for n in notes if n['kind'] == kind and n['status'] == 'active')
    return dict(perceived_counselor_attitude=summary('trust'), trust_and_safety=summary('trust'),
                unresolved_tension=summary('tension'), active_boundaries=summary('boundary'))


class NoteHarness(nh.Harness):
    def invoke(self, stage, payload, capture=None):
        result = super().invoke(stage, payload, capture)
        if stage == 'state':
            return hp.normalize_note_field(result, 'note_ops', hp.PRIVATE_KINDS,
                                           self.trace.setdefault('note_warnings', []))
        return result


class ClientHarnessRuntime(Neon4Runtime):
    def __init__(self):
        MemoryRuntime.__init__(self, 'Q4_neon6_harness')
        self.TOOLS = [STAGE, nh.PUBLIC_TOOL]

    def build(self, config, body, runtime, base_build, preview=False):
        ctx = context(config, body, runtime, preview)
        audience = body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        state, *_ = note_sources(ctx, audience, public)
        data = self.turn_input(body, state, public, ctx['turn'], audience)
        thread, _, _ = hp.public_thread(public, ctx['turn'], last_record(ctx))
        data = hp.with_public_thread(data, thread)
        h = nh.Harness(audience, config, base_build, None, None, None, None, None,
                       body['memory_options']['input_char_limit'])
        return h.request('client', instruction(body, audience), data, main=True,
                         tools=choices(audience, nh.MAX_STEPS), preview=preview)

    def execute(self, config, payload, client, upstream, frames, inspect, emit, cancelled, original, base_build, mode, runtime):
        start = time.monotonic()
        body = config['_request_body']
        ctx = context(config, body, runtime)
        turn, audience = ctx['turn'], body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        build = reasoning_budget.wrap_builder(base_build, body.get('client_reasoning_budgets'))
        h = NoteHarness(audience, config, build, upstream, frames, inspect, emit, cancelled,
                       body['memory_options']['input_char_limit'])
        state, notes, records, traits, backgrounds = note_sources(ctx, audience, public)
        thread, cache, event = hp.public_thread(public, turn, last_record(ctx),
            lambda inputs: h.structured('compaction', hp.COMPACT_PROMPT, inputs, hp.SUMMARY))
        h.trace.update(event, private_notes_injected=len(notes))
        router = nh.layers({'basic_profile': state['basic_profile'], 'traits': traits, 'backgrounds': backgrounds}, public, turn)
        router = hp.with_public_thread(router, thread)
        state['selected_traits'] = h.structured('trait_router', body['memory_router_prompt'], router,
                 routing_schema(traits, backgrounds), lambda x: resolve_selection(x, traits, backgrounds))
        data = self.turn_input(body, state, public, turn, audience)

        data = hp.with_public_thread(data, thread)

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
        speech_data = {'session_compaction': thread['session_compaction'], **speech_data}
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
        if audience == 'provided':
            state_data['private_notes'] = notes
        updated = h.structured('state', prompts['state'], state_data, NOTE_STATE)
        # Withheld operations describe this turn for logging only.
        next_notes, ops, warnings = hp.apply_note_ops(notes, updated['note_ops'], turn, private=True)
        if audience == 'withheld':
            next_notes = []
        h.trace['note_ops'] = ops
        h.trace.setdefault('note_warnings', []).extend(warnings)
        retrieved = h.trace['retrieved_turns']['private']
        visible = [chunk(records[t]) for t in retrieved]
        trace = dict(h.trace, version=self.version, review=review, code_gate_retries=gate_retries,
                     review_decision=review['decision'], review_issue=review['issue'], agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        record = dict(turn=turn, turn_id=config['_turn_info']['turn_id'], condition=self.version, memory_mode=audience,
                      utterance=speech, inner=inner, counselor_utterance=public[-1]['content'],
                      selected_traits=state['selected_traits'], selected_turns=retrieved, retrieved_turns=retrieved,
                      memory_input=visible, selection={'selected_turns': retrieved}, agent_usage=h.usage,
                      private_notes=next_notes, **cache, relational_state=relation(next_notes), episodic_index={**updated['episodic_index'],
                      'turn': turn, 'public_gist': speech[:140]}, pipeline=trace,
                      metrics={'llm_usage': h.total(), 'latency_ms': round((time.monotonic()-start)*1000),
                               'injected_turns': retrieved})
        history = [*ctx['public'], {'role': 'client', 'content': speech}]
        saved = dict(signature=ctx['signature'], revision=ctx['saved']['revision']+1, records=[*ctx['records'], record],
                     public_dialogue=history, options=body['memory_options'], cm_prompts=body['cm_prompts'],
                     private_notes=next_notes, **cache, relational_state=record['relational_state'], router_prompt=body['memory_router_prompt'],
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
