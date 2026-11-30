"""Shared Neon3 debate. Only pace uses the clock and only arc extends the board."""
import json
import re
from pathlib import Path

from counselor.P4_neon.runtime import parallel
from counselor.P4_neon2 import runtime as parent
from runtime import generation_recovery as recovery, neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.experiment_schema import TURN, array, enum, obj, validate
from runtime.neon3 import session_progress

TEXT = parent.TEXT
ROLES = parent.ROLES
BOARD_LIMITS = {'outside_situations': 16, 'active_proposals': 12, 'open_followups': 12}
BOARD = obj(**{**parent.BOARD['properties'], **{
    key: {**parent.BOARD['properties'][key], 'maxItems': limit} for key, limit in BOARD_LIMITS.items()
}})
ARC_BOARD = obj(**BOARD['properties'], active_scene=obj(topic=TEXT, started_turn=TURN, turns_spent=TURN),
                parked_items=array(obj(origin_turn=TURN, summary=TEXT, status=enum('agreed', 'deferred', 'partial')), 10))
COMMIT = nh.tool('commit_counselor_turn', '한국어 전략 1~2문장, 종합 2~3문장과 실제 공개 발화를 제출하세요.',
                 obj(strategy={**TEXT, 'maxLength': 260}, debate_synthesis={**TEXT, 'maxLength': 380},
                     utterance={**TEXT, 'minLength': 0}))

PASSIVE_END = re.compile(r'(?:아무것도\s*안\s*보탤게요|그냥\s*두세요|여기까지입니다|그거면\s*될\s*것\s*같습니다)$')
SILENCE = re.compile(r'(?:무발화(?:\s*유지)?|발화하지\s*않(?:음|습니다)|말하지\s*않(?:음|습니다)|침묵(?:을?\s*유지(?:함|한다)?)?)')
FAREWELL = re.compile(r'조심히\s*가세요|안녕히\s*(?:계세요|가세요)|다음\s*주에\s*(?:뵐|봬|봐|만나요)|잘\s*(?:자요|주무세요)|'
                      r'오늘(?:은|\s*(?:상담|회기)(?:은|는)?)?\s*여기까지(?:[.!…?\s]*$|\s*(?:할|하(?:죠|겠|도록)|마치|마무리))')


def passive_line(speech):
    parts = [p.strip() for p in re.split(r'[.!…\n]+', speech) if p.strip()]
    return bool(parts) and all(parent.passive_line(p) or ('?' not in p and PASSIVE_END.search(p)) for p in parts)


def check_commit(value, signals, public, *, early=False):
    speech = value['utterance'].strip()
    if not re.search(r'[\w가-힣]', speech) or SILENCE.fullmatch(re.sub(r'^[\W_]+|[\W_]+$', '', speech)):
        raise ValueError('무발화·침묵 지문 대신 상대에게 직접 건넬 한국어 발화를 utterance에 작성하세요.')
    if any(re.search(r'</?(?:parameter|strategy|debate_synthesis|utterance|tool_call)\b', s) for s in value.values()):
        raise ValueError('도구의 세 필드를 분리하고 XML 태그 없이 짧은 문장으로 다시 제출하세요.')
    parent.check_commit(value, signals, public)
    if recovery.has_stall(signals) and passive_line(speech):
        recovery.stagnation('대기·마무리만 반복했습니다.', speech)
    if early and FAREWELL.search(speech):
        raise ValueError('회기 막바지 전입니다. 해당 주제의 경계를 존중하고 회기를 계속하세요.')


def update_scene(scene, previous, turn):
    # The model names the scene. The runtime owns the clock.
    if previous and previous['topic'].strip() == scene['topic'].strip():
        return {**previous, 'turns_spent': previous['turns_spent'] + 1}
    return {'topic': scene['topic'].strip(), 'started_turn': turn, 'turns_spent': 1}


def arc_signals(board, records, turn):
    scene = board.get('active_scene')
    if not scene:
        return []
    signals = []
    if scene['turns_spent'] >= 6:
        signals.append({'kind': 'scene_saturation', **scene, 'hint': '다른 구체적인 일상 맥락으로 시야를 넓히세요.'})
    topics = {r['counselor_turn']: r['working_board']['active_scene']['topic'] for r in records}
    for item in board['parked_items']:
        origin = item['origin_turn']
        if turn - origin >= 6 and origin in topics and topics[origin] != scene['topic']:
            signals.append({'kind': 'revisit_opportunity', **item, 'hint': '지금 맥락과 맞닿으면 실행·공유 범위나 부담을 다시 협의하세요.'})
    return signals


class CounselorHarness(nh.Harness):
    attempts = 3


class Counselor:
    validate_commit = staticmethod(check_commit)
    roles = ROLES
    harness = CounselorHarness
    labels = {'P4_neon3_base': '범위 재협의', 'P4_neon3_pace': '회기 시간 공유', 'P4_neon3_arc': '장면 전환·재연결'}
    SUBAGENT_PROMPTS = parent.SUBAGENT_PROMPTS

    def __init__(self, version):
        self.version = version
        self.HERE = Path(__file__).parent / version
        self.arc = version == 'P4_neon3_arc'
        self.pace = version == 'P4_neon3_pace'
        self.board = ARC_BOARD if self.arc else BOARD
        self.update_tool = nh.tool('update_working_board', '다음 턴에 이어갈 공개 작업 메모 전체를 갱신합니다.', self.board)

    def specification(self):
        return dict(id=self.version, label=self.version + ' · ' + self.labels[self.version], view='none',
                    system_prompt=(self.HERE/'system.md').read_text(), description='공개 대화 기반 병렬 제안·상호 비판과 통합 발화',
                    subagent_prompts=[{'kind': k, 'label': k} for k in self.roles])

    def freeze(self, settings):
        if 'rs_prompt_bundle' not in settings:
            settings['rs_prompt_bundle'] = {s: (self.HERE/(s+'.md')).read_text() for s in self.roles}
        validate(settings['rs_prompt_bundle'], obj(**{s: {'type': 'string', 'minLength': 1} for s in self.roles}))
        if 'neon_playbook' not in settings:
            settings['neon_playbook'] = json.loads((self.HERE/'playbook.json').read_text())
        validate(settings['neon_playbook'], parent.PLAYBOOK)

    def extra_signals(self, public, board, records, turn):
        return arc_signals(board, records, turn) if self.arc else []

    def debate(self, h, prompts, data):
        positions = parallel(ROLES[:2], lambda s: h.structured(s, prompts[s], data,
                             parent.PROGRESS if s == 'progress' else parent.POSITION, lambda v: parent.check_position(v, s)))
        critiques = parallel(ROLES[2:], lambda s: h.structured(s, prompts[s], {**data, 'positions':positions,
                      'critique_target':'progress' if s == 'alliance_critique' else 'alliance'}, parent.CRITIQUE, lambda v: parent.korean_fields(v, parent.CRITIQUE)))
        return {'positions': positions, 'critique': critiques}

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
        debate = self.debate(h, prompts, data)
        next_board = {}

        def choices(remaining):
            if remaining == 1:
                return [COMMIT]
            if next_board:
                return [nh.PUBLIC_TOOL, COMMIT]
            if remaining == 2:
                return [self.update_tool]
            return [nh.PUBLIC_TOOL, self.update_tool]

        def dispatch(name, args):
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
        judge = h.loop('judge', judge_prompt, {**data, 'debate':debate},
                       choices, dispatch, 'commit_counselor_turn')
        if cancelled():
            raise Cancelled('Neon 상담사 상태 확정 전 중단')
        trace = dict(h.trace, debate={**debate, 'judge':judge}, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
        row = dict(counselor_turn=turn, strategy=judge['strategy'], working_board=next_board,
                   utterance=judge['utterance'].strip(), pipeline=trace)
        checkpoint = dict(version=self.version, records=[*previous.get('records', []), row], working_board=next_board,
                          playbook_version=playbook['version'])
        emit('version_event', version=self.version, section='debate', action='committed', data=row)
        return row['utterance'], checkpoint, h.total()
