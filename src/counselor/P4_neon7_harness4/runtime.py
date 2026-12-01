"""Public-only Judge with a clinical skill each turn and a reply-style check."""
from pathlib import Path

from counselor.P4_neon.runtime import parallel
from counselor.P4_neon2 import runtime as parent
from counselor.P4_neon5.runtime import check_direction
from counselor.P4_neon7.runtime import SCOPE
from counselor.P4_neon7_harness.runtime import PATCH
from counselor.P4_neon7_harness3.runtime import CHOPPY, DecisionCounselor as Baseline
from counselor.clinical_skills.loader import load_skill, select_clinical_skill, skill_catalog
from counselor.neon3 import COMMIT, update_scene
from counselor.proposal_routing import route
from runtime import harness_primitives as hp, neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.experiment_schema import enum, obj
from runtime.harness3_quality import retry_style_once
from runtime.neon3 import session_progress
from runtime.ongoing_reply import COUNSELOR_FALLBACK, repair_sendoff
from runtime.session_farewell import check_early_goodbye


SKILL_OPTIONS = dict(ongoing=True, deepening_v2=True)
CATALOG = skill_catalog(**SKILL_OPTIONS)
LOAD = nh.tool('load_clinical_skill', '다른 관점이 필요할 때 임상 스킬을 하나 읽습니다.',
               obj(skill_id=enum(*(entry['id'] for entry in CATALOG))))


def check_ongoing_reply(speech):
    check_early_goodbye(speech, include_sendoff=True)
    if CHOPPY.search(speech):
        raise ValueError('빈 줄과 말줄임표로 대본처럼 끊지 말고 자연스러운 상담 문단으로 이어 말하세요.')
    if len(speech.strip()) < 60:
        raise ValueError('상담사 발화가 너무 짧습니다. 생활 장면·감정을 2~4문장(60자 이상)으로 자연스럽게 이어 주세요.')


class DecisionCounselor(Baseline):
    labels = {'P4_neon7_harness4': '회기 지속 · 공개 노트와 생활 장면 재연결'}

    def __init__(self):
        super().__init__()
        self.version = 'P4_neon7_harness4'
        self.HERE = Path(__file__).parent

    def extra_signals(self, public, board, records, turn):
        signals = super().extra_signals(public, board, records, turn)
        saturated = any(s['kind'] == 'proposal_tuning_saturated' for s in signals)
        recently_revisited = any(
            1 <= turn - row['counselor_turn'] <= 4 and any(
                s['kind'] == 'revisit_opportunity' for s in row.get('pipeline', {}).get('runtime_signals', []))
            for row in records[-4:]
        )
        return [s for s in signals if not (
            s['kind'] == 'revisit_opportunity' and recently_revisited
            or s['kind'] == 'decision_point_needed' and saturated and s['unchanged_six_turns']
            and not s['no_substantive_work'] and s['mirrored_turns'] < 4
        )]

    def debate(self, h, prompts, data):
        state = data['[Compact State / L1 Index]']
        signals = data.get('[RUNTIME_SIGNAL]', [])
        decision = route(data['[Recent Dialogue Window]'], state['working_board'], signals,
                         data['current_turn'], state['planned_turns'], allow_closing=False)
        data.update(decision)
        h.trace.update(decision)
        if decision['route'] == 'fast':
            return {}
        clash = 'proposal_boundary' in decision['route_reasons']
        saturated = any(s['kind'] == 'proposal_tuning_saturated' for s in signals)

        def check_scope(value):
            parent.korean_fields(value, SCOPE)
            check_direction(value['utterance_direction'])
            if clash and not saturated and len(set(s.strip() for s in value['options'])) != 2:
                raise ValueError('실제 범위 충돌에서만 내부 비교용으로 서로 다른 두 범위를 적으세요.')
            return value

        def check_designer(value):
            parent.check_position(value, 'progress')
            check_direction(value['utterance_direction'])
            return value

        def position(role):
            schema, check = (parent.PROGRESS, check_designer) if role == 'intervention_designer' else (SCOPE, check_scope)
            return h.structured(role, prompts[role], data, schema, check)

        positions = parallel(self.roles[:2], position)

        def critique(role):
            target = 'intervention_designer' if role == 'scope_critique' else 'scope_negotiator'
            context = {**data, 'positions': positions, 'critique_target': target}
            return h.structured(role, prompts[role], context, parent.CRITIQUE,
                                lambda v: parent.korean_fields(v, parent.CRITIQUE))

        return dict(positions=positions, critique=parallel(self.roles[2:], critique))

    def run(self, config, session, backend, base_build, emit, cancelled, directory):
        settings = dict(session['settings'])
        self.freeze(settings)
        prompts, playbook = settings['rs_prompt_bundle'], settings['neon_playbook']
        public = nh.public_turns(session['public_dialogue'])
        previous = session.get('counselor_checkpoint') or {}
        if previous and previous.get('version') != self.version:
            raise ValueError('Neon 상담사 체크포인트 버전 오류')
        turn = 1 + sum(r['role'] == 'counselor' for r in public)
        planned = session.get('planned_turns', 30)
        board = previous.get('working_board', {})
        signals = parent.signals_for(public, board, turn, planned)
        data = nh.layers({'working_board': board, 'planned_turns': planned}, public, turn, signals, playbook)
        signals.extend(self.extra_signals(public, board, previous.get('records', []), turn))
        if signals:
            data['[RUNTIME_SIGNAL]'] = signals
        if self.pace:
            data['session_progress'] = session_progress(turn, planned, ongoing=True)
        h = self.harness('counselor', config, base_build, backend.upstream, backend.stream_events,
                       backend.inspect_prompt, emit, cancelled)
        h.trace.update(runtime_signals=signals, playbook_version=playbook['version'])
        thread, cache, event = hp.public_thread(public, turn, previous,
            lambda inputs: h.structured('compaction', hp.COMPACT_PROMPT, inputs, hp.SUMMARY), gapless_window=True)
        notes = previous.get('public_clinical_notes', [])
        nh.public_only(notes)
        data = hp.with_public_thread(data, thread)
        data['[Compact State / L1 Index]']['public_clinical_notes'] = notes
        h.trace.update(event, loaded_skills=[], note_ops=[], note_warnings=[])
        notes_used = False
        debate = self.debate(h, prompts, data)
        latest = next((row['content'] for row in reversed(public) if row['role'] == 'client'), '')
        skill_context = dict(current_turn=turn, planned_turns=planned, runtime_stall_signals=signals,
                            route=data['route'], route_reasons=data['route_reasons'])
        auto_skill = select_clinical_skill(skill_context, latest, **SKILL_OPTIONS)
        data['[Active Clinical Skill]'] = dict(id=auto_skill, guidance=load_skill(auto_skill, **SKILL_OPTIONS))
        h.trace['loaded_skills'].append(auto_skill)
        skill_events = [dict(id=auto_skill, skill_source='auto_hybrid')]
        h.trace['skill_events'] = skill_events
        check_reply = retry_style_once(check_ongoing_reply,
                                       h.trace, 'reply_gate_retries', 'choppy_or_short_soft_fallback')
        model_skill_used = False
        next_board = {}

        def choices(remaining):
            if remaining == 1:
                return [COMMIT]
            optional = []
            if not model_skill_used:
                optional.append(LOAD)
            if not notes_used:
                optional.append(PATCH)
            if next_board:
                return [nh.PUBLIC_TOOL, *optional, COMMIT]
            if remaining == 2:
                return [self.update_tool]
            return [nh.PUBLIC_TOOL, *optional, self.update_tool]

        def dispatch(name, args):
            nonlocal notes, notes_used, model_skill_used
            if name == 'load_clinical_skill':
                key = args['skill_id']
                guidance = load_skill(key, **SKILL_OPTIONS)
                model_skill_used = True
                skill_events.append(dict(id=key, skill_source='model_tool'))
                if key not in h.trace['loaded_skills']:
                    h.trace['loaded_skills'].append(key)
                return dict(id=key, guidance=guidance)
            if name == 'update_clinical_notes':
                notes, applied, warnings = hp.apply_note_ops(notes, args['ops'], turn,
                                                             cap_override=10, resolved_cap_override=3)
                notes_used = True
                h.trace['note_ops'] = applied
                h.trace['note_warnings'].extend(warnings)
                return dict(public_clinical_notes=notes, warnings=warnings)
            if name == 'inspect_public_turn':
                return nh.inspect_public(public, args['turns'], turn)
            if name == 'update_working_board':
                parent.korean_fields(args, self.board)
                if self.arc:
                    if any(item['origin_turn'] > turn for item in args['parked_items']):
                        raise ValueError('공개된 현재 또는 과거 턴에서 보류한 사안만 기록하세요.')
                    args = {**args, 'active_scene': update_scene(args['active_scene'], board.get('active_scene'), turn)}
                mode = args['conversation_mode']
                streak = board.get('consecutive_mode_turns', 0) if mode == board.get('conversation_mode') else 0
                next_board.update(args, consecutive_mode_turns=streak+1, stall_signal=signals)
                return {'updated': True}
            if not next_board:
                raise ValueError('공개 작업 메모를 먼저 갱신하세요.')
            self.validate_commit(args, signals, public)
            check_reply(args['utterance'])
            args['utterance'] = repair_sendoff(args['utterance'], COUNSELOR_FALLBACK, retry=False)
            return {'accepted': True}

        judge_prompt = settings['counselor_system_prompt']
        judge = h.loop('judge', judge_prompt, {**data, 'skill_catalog':CATALOG, 'debate':debate},
                       choices, dispatch, 'commit_counselor_turn')
        if cancelled():
            raise Cancelled('Neon 상담사 상태 확정 전 중단')
        trace = dict(h.trace, debate={**debate, 'judge':judge}, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        row = dict(counselor_turn=turn, strategy=judge['strategy'], working_board=next_board, public_clinical_notes=notes,
                   utterance=judge['utterance'].strip(), pipeline=trace)
        checkpoint = dict(version=self.version, records=[*previous.get('records', []), row], working_board=next_board,
                          public_clinical_notes=notes, **cache, playbook_version=playbook['version'])
        emit('version_event', version=self.version, section='debate', action='committed', data=row)
        return row['utterance'], checkpoint, h.total()
