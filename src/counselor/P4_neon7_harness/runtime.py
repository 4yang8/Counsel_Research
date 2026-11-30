"""Board-first Judge with turn-local optional skills and durable public notes."""
from pathlib import Path

from counselor.P4_neon2 import runtime as parent
from counselor.P4_neon7.runtime import DecisionCounselor as Baseline
from counselor.clinical_skills.loader import SKILLS, load_skill, skill_catalog
from counselor.neon3 import COMMIT, update_scene
from runtime import harness_primitives as hp, neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.experiment_schema import enum, obj
from runtime.neon3 import session_progress

LOAD = nh.tool('load_clinical_skill', '필요한 임상 스킬 하나를 이번 턴만 읽습니다.', obj(skill_id=enum(*SKILLS)))
PATCH = nh.tool('update_clinical_notes', '공개 발화에 근거한 노트만 갱신합니다.', obj(ops=hp.note_schema(hp.PUBLIC_KINDS)))


class JudgeHarness(Baseline.harness):
    max_steps = 7

    def normalize_arguments(self, name, args):
        if name == 'update_clinical_notes':
            return hp.normalize_note_field(args, 'ops', hp.PUBLIC_KINDS, self.trace['note_warnings'])
        return super().normalize_arguments(name, args)


class DecisionCounselor(Baseline):
    harness = JudgeHarness
    labels = {'P4_neon7_harness': '공개 회기 요약 · 자율 스킬 조회와 임상 노트'}

    def __init__(self):
        super().__init__()
        self.version = 'P4_neon7_harness'
        self.HERE = Path(__file__).parent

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
            data['session_progress'] = session_progress(turn, planned)
        h = self.harness('counselor', config, base_build, backend.upstream, backend.stream_events,
                       backend.inspect_prompt, emit, cancelled)
        h.trace.update(runtime_signals=signals, playbook_version=playbook['version'])
        thread, cache, event = hp.public_thread(public, turn, previous,
            lambda inputs: h.structured('compaction', hp.COMPACT_PROMPT, inputs, hp.SUMMARY))
        notes = previous.get('public_clinical_notes', [])
        nh.public_only(notes)
        data = hp.with_public_thread(data, thread)
        data['[Compact State / L1 Index]']['public_clinical_notes'] = notes
        h.trace.update(event, loaded_skills=[], note_ops=[], note_warnings=[])
        notes_used = False
        debate = self.debate(h, prompts, data)
        next_board = {}

        def choices(remaining):
            if remaining == 1:
                return [COMMIT]
            optional = []
            if not h.trace['loaded_skills']:
                optional.append(LOAD)
            if not notes_used:
                optional.append(PATCH)
            if next_board:
                return [nh.PUBLIC_TOOL, *optional, COMMIT]
            if remaining == 2:
                return [self.update_tool]
            return [nh.PUBLIC_TOOL, *optional, self.update_tool]

        def dispatch(name, args):
            nonlocal notes, notes_used
            if name == 'load_clinical_skill':
                key = args['skill_id']
                guidance = load_skill(key)
                h.trace['loaded_skills'].append(key)
                return dict(id=key, guidance=guidance)
            if name == 'update_clinical_notes':
                notes, applied, warnings = hp.apply_note_ops(notes, args['ops'], turn)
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
            self.validate_commit(args, signals, public, early=self.pace and turn < planned - 4)
            return {'accepted': True}

        judge_prompt = settings['counselor_system_prompt']
        judge = h.loop('judge', judge_prompt, {**data, 'skill_catalog':skill_catalog(), 'debate':debate},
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
