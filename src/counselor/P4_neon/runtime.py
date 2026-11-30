"""Independent public advocates and cross-critiques followed by a tool-using judge."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from runtime import neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.experiment_schema import array, enum, obj, validate

HERE = Path(__file__).resolve().parent
VERSION = 'P4_neon'
ROLES = ('alliance', 'progress', 'alliance_critique', 'progress_critique')
SUBAGENT_PROMPTS = {role: {'label': role, 'filename': role + '.md'} for role in ROLES}
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 650}
PLAYBOOK = obj(version=TEXT, entries=array(TEXT, 24))
POSITION = obj(strategy=TEXT, public_basis=TEXT, utterance_direction=TEXT)
CRITIQUE = obj(risk=TEXT, condition=TEXT)
BOARD = obj(outside_situations=array(TEXT, 6), conversation_mode=enum('outside_life', 'in_session_meta'),
            session_phase=enum('opening', 'working', 'closing'),
            active_proposals=array(obj(proposal=TEXT, scope=TEXT, status=enum('proposed','agreed','deferred')), 5),
            open_followups=array(TEXT, 6))
UPDATE = nh.tool('update_working_board', '다음 턴에 이어갈 공개 작업 메모 전체를 갱신합니다.', BOARD)
COMMIT = nh.tool('commit_counselor_turn', '통합 전략과 근거, 내담자에게 전달할 발화를 확정합니다.',
                 obj(strategy=TEXT, debate_synthesis=TEXT, utterance=TEXT))


def specification():
    return dict(id=VERSION, label='P4_neon · 관계와 진전의 교차 토론', view='none',
                system_prompt=(HERE/'system.md').read_text(), description='공개 대화 기반 병렬 제안·상호 비판과 통합 발화',
                subagent_prompts=[{'kind': k, 'label': k} for k in ROLES])


def freeze(settings):
    if 'rs_prompt_bundle' not in settings:
        settings['rs_prompt_bundle'] = {s: (HERE/(s+'.md')).read_text() for s in ROLES}
    validate(settings['rs_prompt_bundle'], obj(**{s: {'type': 'string', 'minLength': 1} for s in ROLES}))
    if 'neon_playbook' not in settings:
        settings['neon_playbook'] = json.loads((HERE/'playbook.json').read_text())
    validate(settings['neon_playbook'], PLAYBOOK)


def parallel(names, evaluate):
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {name: pool.submit(copy_context().run, evaluate, name) for name in names}
        return {name: future.result() for name, future in futures.items()}


def run(config, session, backend, base_build, emit, cancelled, directory):
    settings = dict(session['settings'])
    freeze(settings)
    prompts, playbook = settings['rs_prompt_bundle'], settings['neon_playbook']
    public = nh.public_turns(session['public_dialogue'])
    previous = session.get('counselor_checkpoint') or {}
    if previous and previous.get('version') != VERSION:
        raise ValueError('Neon 상담사 체크포인트 버전 오류')
    turn = 1 + sum(r['role'] == 'counselor' for r in public)
    planned = session.get('planned_turns', 30)
    board = previous.get('working_board', {})
    signals = nh.stall_signals(public, board, turn, planned)
    data = nh.layers({'working_board': board, 'planned_turns': planned}, public, turn, signals, playbook)
    h = nh.Harness('counselor', config, base_build, backend.upstream, backend.stream_events,
                   backend.inspect_prompt, emit, cancelled)
    h.trace.update(runtime_signals=signals, playbook_version=playbook['version'])
    positions = parallel(ROLES[:2], lambda s: h.structured(s, prompts[s], data, POSITION))
    critiques = parallel(ROLES[2:], lambda s: h.structured(s, prompts[s], {**data, 'positions':positions,
                  'critique_target':'progress' if s == 'alliance_critique' else 'alliance'}, CRITIQUE))
    debate = {'positions': positions, 'critique': critiques}
    next_board = {}

    def choices(remaining):
        if remaining == 1:
            return [COMMIT]
        if next_board:
            return [nh.PUBLIC_TOOL, COMMIT]
        if remaining == 2:
            return [UPDATE]
        return [nh.PUBLIC_TOOL, UPDATE]

    def dispatch(name, args):
        if name == 'inspect_public_turn':
            return nh.inspect_public(public, args['turns'], turn)
        if name == 'update_working_board':
            mode = args['conversation_mode']
            streak = board.get('consecutive_turns', 0) if mode == board.get('conversation_mode') else 0
            next_board.update(args, consecutive_turns=streak+1, stall_signal=signals)
            return {'updated': True}
        if not next_board:
            raise ValueError('공개 작업 메모를 먼저 갱신하세요.')
        return {'accepted': True}

    judge = h.loop('judge', settings['counselor_system_prompt'], {**data, 'debate':debate},
                   choices, dispatch, 'commit_counselor_turn')
    if cancelled():
        raise Cancelled('Neon 상담사 상태 확정 전 중단')
    trace = dict(h.trace, debate={**debate, 'judge':judge}, agent_usage=h.usage, llm_calls=len(h.trace['stages']))
    row = dict(counselor_turn=turn, strategy=judge['strategy'], working_board=next_board,
               utterance=judge['utterance'].strip(), pipeline=trace)
    checkpoint = dict(version=VERSION, records=[*previous.get('records', []), row], working_board=next_board,
                      playbook_version=playbook['version'])
    emit('version_event', version=VERSION, section='debate', action='committed', data=row)
    return row['utterance'], checkpoint, h.total()
