"""Judge with gap/transition-triggered skill loading and an independent optional skill read."""
from pathlib import Path

from runtime.counselor_reply import CheckJudgeReply

from counselor.P4_neon2 import runtime as parent
from counselor.P4_neon7_harness.runtime import DecisionCounselor as Baseline, LOAD, PATCH
from counselor.clinical_skills.loader import load_skill, select_clinical_skill, skill_catalog
from counselor.neon3 import COMMIT, update_scene
from runtime import harness_primitives as hp, neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.neon3 import session_progress


def recommended_skill(records, data):
    turn = data['current_turn']
    planned = data['session_progress']['planned_turns']
    signals = data.get('[RUNTIME_SIGNAL]', [])
    reasons = data['route_reasons']
    cues = set(reasons).union(s['kind'] for s in signals)
    if turn >= planned - 3 or 'closing_window' in cues:
        return 'delayed_disclosure_and_closing'
    if 'proposal_tuning_saturated' in cues:
        return 'life_scene_deepening'
    if 'proposal_boundary' in cues:
        return 'boundary_attunement'
    recent = records[-4:]
    if len(recent) < 4 or any(row.get('counselor_turn') != expected_turn
                              or row.get('pipeline', {}).get('loaded_skills') != []
                              for expected_turn, row in enumerate(recent, turn - 4)):
        return None
    latest = next((r['content'] for r in reversed(data['[Recent Dialogue Window]']) if r['role']=='client'), '')
    return select_clinical_skill(dict(current_turn=turn, planned_turns=planned, runtime_stall_signals=signals,
                                     route=data['route'], route_reasons=reasons), latest)


class HybridJudgeHarness(CheckJudgeReply, Baseline.harness):
    """Retain the parent tool budget and validate the Judge reply."""


class DecisionCounselor(Baseline):
    harness = HybridJudgeHarness
    labels = {'P4_neon7_harness2': '국면 전환·스킬 공백 보완 · 짧은 수긍 검토'}

    def __init__(self):
        super().__init__()
        self.version = 'P4_neon7_harness2'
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
        auto_skill = recommended_skill(previous.get('records', []), data)
        skill_events = []
        h.trace['skill_events'] = skill_events
        if auto_skill:
            data['[Active Clinical Skill]'] = dict(id=auto_skill, guidance=load_skill(auto_skill))
            h.trace['loaded_skills'].append(auto_skill)
            skill_events.append(dict(id=auto_skill, skill_source='auto_hybrid'))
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
                guidance = load_skill(key)
                model_skill_used = True
                skill_events.append(dict(id=key, skill_source='model_tool'))
                if key not in h.trace['loaded_skills']:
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
