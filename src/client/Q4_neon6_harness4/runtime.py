"""Neon pull client with retained early notes and a first-person note style check."""
import json
import re
import time

from client.Q3.profile_context import resolve_selection, routing_schema
from client.Q4_neon2.runtime import instruction, check_review as check_role
from client.Q4_neon4.runtime import SPEECH, STAGE, choices
from client.Q4_neon6.runtime import REVIEW, check_client_draft, speech_input as base_speech_input
from client.Q4_neon6_harness.runtime import (
    NOTE_STATE, ClientHarnessRuntime, NoteHarness, last_record, note_sources, relation,
)
from client.Q4_neon6_harness3.runtime import check_client_note_ops
from client.memory_access.cm_runtime import validate_links
from client.memory_access.memory import chunk
from client.memory_access.runtime import LOCK, MemoryRuntime, context, load, path
from counselor.P1.runtime import write
from runtime import harness_primitives as hp, neon_harness as nh, reasoning_budget
from runtime.cancellation import Cancelled
from runtime.experiment_schema import obj
from runtime.harness3_quality import retry_style_once
from runtime.neon3 import session_progress
from runtime.ongoing_reply import repair_sendoff


VOICE = obj(persona_voice={'type': 'string', 'minLength': 1, 'maxLength': 70})
VOICE_JARGON = re.compile(r'의뢰인|내담자|스키마|과대성|불신|억제|방어\s*기제|메커니즘|인지\s*왜곡|애착\s*유형')
VOICE_PROMPT = ('프로필을 참고해 이 사람이 평소에 어떤 말투로 답할지 간단히 적으세요. '
                '평범한 한국어 한 문장, 70자 이내입니다. 스키마·과대성·불신·억제·방어기제·메커니즘 같은 '
                '임상 용어 대신 평소 쓰는 말로 태도를 묘사하세요.')
VOICE_FALLBACK = '평소 쓰는 말로 그때 든 생각을 짧게 말한다.'
CLIENT_FALLBACK = '그 얘기는 지금 더 하고 싶지 않아요.'


def speech_input(profile, data, inner, persona_voice):
    speech = base_speech_input(profile, data, inner)
    tone = re.split(r'[.!?\n。]', inner['response_plan']['action'].strip(), maxsplit=1)[0]
    return {**speech, 'persona_voice': persona_voice, 'tone_cue': tone[:48].strip()}


def check_persona_voice(value):
    voice = value['persona_voice'].strip()
    if not re.search('[가-힣]', voice) or VOICE_JARGON.search(voice) or re.search(r'[\n\r]|[.!?。]\s*\S', voice):
        raise ValueError('말투는 임상 용어 없이 평범한 한국어 한 문장으로 적으세요.')
    return voice


class ClientHarness4Runtime(ClientHarnessRuntime):
    def __init__(self):
        MemoryRuntime.__init__(self, 'Q4_neon6_harness4')
        self.TOOLS = [STAGE, nh.PUBLIC_TOOL]

    def turn_input(self, body, state, public, turn, audience):
        data = nh.layers(state, public, turn, private=audience == 'provided')
        data['session_progress'] = session_progress(turn, body.get('planned_turns', 30), ongoing=True)
        return data

    def build(self, config, body, runtime, base_build, preview=False):
        ctx = context(config, body, runtime, preview)
        audience = body['compare_memory_mode']
        public = nh.public_turns(ctx['public'])
        state, *_ = note_sources(ctx, audience, public)
        data = self.turn_input(body, state, public, ctx['turn'], audience)
        thread, _, _ = hp.public_thread(public, ctx['turn'], last_record(ctx), gapless_window=True)
        h = nh.Harness(audience, config, base_build, None, None, None, None, None,
                       body['memory_options']['input_char_limit'])
        return h.request('client', instruction(body, audience), hp.with_public_thread(data, thread), main=True,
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
        voice = ctx['saved'].get('persona_voice')
        if not voice:
            profile = ctx['profile']
            voice_data = dict(basic_profile=state['basic_profile'], core_belief=profile.get('core_belief', {}),
                              coping_strategies=profile.get('coping_strategies', []))
            try:
                voice = h.structured('persona_voice', VOICE_PROMPT, voice_data, VOICE, check_persona_voice)
            except ValueError:
                voice = VOICE_FALLBACK
                h.trace['persona_voice_soft_fallback'] = True
        thread, cache, event = hp.public_thread(public, turn, last_record(ctx),
            lambda inputs: h.structured('compaction', hp.COMPACT_PROMPT, inputs, hp.SUMMARY), gapless_window=True)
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
        speech_data = speech_input(state['basic_profile'], data, inner, voice)
        speech_data = {'session_compaction': thread['session_compaction'], **speech_data}
        prompts = body['cm_prompts']
        gate_retries = 0

        def check_draft(value):
            nonlocal gate_retries
            try:
                check_client_draft(value['utterance'], early=False)
                value['utterance'] = repair_sendoff(value['utterance'], CLIENT_FALLBACK)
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
                check_client_draft(value['replacement'], early=False)
                replacement = repair_sendoff(value['replacement'], draft['utterance'])
                if replacement != value['replacement']:
                    return dict(decision='keep', issue='없음', replacement='')
            return value

        review = h.structured('review', prompts['review'], review_data, REVIEW, check_revision)
        speech = (review['replacement'] if review['decision'] == 'revise' else draft['utterance']).strip()
        state_data = {**speech_data, 'confirmed_utterance': speech, 'current_interpretation': inner['appraisal'],
                      'current_wish': position['actual_wish'], 'current_stance': position['counselor_stance']}
        if audience == 'provided':
            state_data['private_notes'] = notes
        check_notes = retry_style_once(check_client_note_ops, h.trace, 'note_gate_retries', 'note_jargon_soft_fallback')
        updated = h.structured('state', prompts['state'], state_data, NOTE_STATE, check_notes)
        # Withheld operations describe this turn for logging only.
        next_notes, ops, warnings = hp.apply_note_ops(notes, updated['note_ops'], turn, private=True,
            protect_early_core=True, cap_override=15, resolved_cap_override=6)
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
                     private_notes=next_notes, persona_voice=voice, **cache, relational_state=record['relational_state'], router_prompt=body['memory_router_prompt'],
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
