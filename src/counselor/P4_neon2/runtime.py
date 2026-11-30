"""Independent public advocates and cross-critiques followed by a tool-using judge."""
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from counselor.P4_neon.runtime import parallel
from runtime import generation_recovery as recovery, neon_harness as nh
from runtime.cancellation import Cancelled
from runtime.experiment_schema import array, enum, obj, validate

HERE = Path(__file__).resolve().parent
VERSION = 'P4_neon2'
ROLES = ('alliance', 'progress', 'alliance_critique', 'progress_critique')
SUBAGENT_PROMPTS = {role: {'label': role, 'filename': role + '.md'} for role in ROLES}
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 650}
PLAYBOOK = obj(version=TEXT, entries=array(TEXT, 24))
POSITION = obj(strategy=TEXT, public_basis=TEXT, utterance_direction=TEXT)
ACTIONS = enum('생활 장면 구체화', '관점 연결', '작은 시도', '범위 협의')
PROGRESS = obj(**POSITION['properties'], forward_action=ACTIONS)
SENTENCE = {**TEXT, 'minLength': 10}
CRITIQUE = obj(opponent_detail=SENTENCE, risk=SENTENCE, condition=SENTENCE)
BOARD = obj(outside_situations=array(TEXT, 6), conversation_mode=enum('outside_life', 'in_session_meta'),
            session_phase=enum('opening', 'working', 'closing'),
            active_proposals=array(obj(proposal=TEXT, scope=TEXT, status=enum('proposed','agreed','deferred')), 5),
            open_followups=array(TEXT, 6))
UPDATE = nh.tool('update_working_board', '다음 턴에 이어갈 공개 작업 메모 전체를 갱신합니다.', BOARD)
COMMIT = nh.tool('commit_counselor_turn', '통합 전략과 근거, 내담자에게 전달할 발화를 확정합니다.',
                 obj(strategy=TEXT, debate_synthesis=TEXT, utterance=TEXT))


# Stored sessions keep their original Judge prompt. Upgrade only the obsolete built-in
# tool instruction at request time so resumed jobs use the same contract as new ones.
OLD_SIGNAL_INSTRUCTION = '신호가 있을 때는 20자 이상으로 작성하고 forward_clause에 실제 발화 중 전진 행동을 건네는 구절을 그대로 적으세요.'
SIGNAL_INSTRUCTION = '신호가 있을 때는 실제 발화에 구체적인 전진 행동을 담아 20자 이상으로 작성하세요.'
HAN = r'[㐀-䶿一-鿿豈-﫿]'
ENGLISH_RUN = re.compile(r"[A-Za-z]+(?:[\s,.;:!?'’“”/–—-]+[A-Za-z]+)*")


def check_korean(text, *, public=False):
    # Permit isolated role names and acronyms within Korean prose. Count runs,
    # not the total number of English words scattered through a Korean paragraph.
    word_limit = 4 if public else 7
    han_limit = 1 if public else 4
    if (not re.search('[가-힣]', text)
            or re.search(HAN + '{' + str(han_limit) + ',}', text)
            or any(len(re.findall('[A-Za-z]+', run)) >= word_limit for run in ENGLISH_RUN.findall(text))):
        context = '공개 발화' if public else '내부 기록'
        raise ValueError(f'{context}를 한국어 문장으로 작성하세요. 짧은 영문 용어나 약어는 사용할 수 있습니다.')


def korean_fields(value, schema):
    """Check free text; protocol enums are not model-authored prose."""
    kind = schema['type']
    if kind == 'object':
        for k, item in value.items():
            korean_fields(item, schema['properties'][k])
    elif kind == 'array':
        for item in value:
            korean_fields(item, schema['items'])
    elif kind == 'string' and 'enum' not in schema:
        check_korean(value)
    return value


def compact(text):
    return ''.join(re.findall(r'[가-힣0-9]+', text))


def passive_line(text):
    # Keep mixed reflection + question/proposal eligible.
    parts = [p.strip() for p in re.split(r'[.!…\n]+', text) if p.strip()]
    return bool(parts) and all('?' not in p and
        (len(compact(p)) <= 3 or re.search(r'(군요|네요|(?<!좋)겠어요|함께 있을게요|기다릴게요|여기 있어요|여기 있을게요|두셔도 돼요)$', p))
        for p in parts)


def echoes(reply, prior):
    def overlap(a,b):
        a,b = compact(a),compact(b)
        return min(len(a),len(b)) >= 6 and SequenceMatcher(None,a,b,autojunk=False).ratio() >= .75
    return '?' not in reply and bool(prior) and overlap(reply, prior)


def signals_for(public, board, turn, planned):
    count = board.get('consecutive_mode_turns', board.get('consecutive_turns', 0))
    signals = nh.stall_signals(public, {**board, 'consecutive_turns':count}, turn, min(planned, 16))
    streak = 0
    last_client = last_counselor = ''
    for row in public:
        if row['role'] == 'client':
            last_client = row['content']
            continue
        speech = row['content']
        reflected = passive_line(speech) or echoes(speech, last_client) or echoes(speech, last_counselor)
        streak = streak + 1 if reflected else 0
        last_counselor = speech
    if streak >= 2:
        signals.append({'kind':'repeated_reflection','count':streak})
    return signals


def check_position(value, role):
    korean_fields(value, PROGRESS if role == 'progress' else POSITION)
    if role == 'progress':
        speech = value['utterance_direction'].strip()
        passive_plan = re.search(r'(질문|제안).{0,12}없이.{0,15}(끝낸다|끝내기|기다린다|기다리기)', speech)
        if passive_line(speech) or passive_plan:
            raise ValueError('내담자에게 실제로 건넬 구체적인 탐색·관점·시도·범위 협의를 작성하세요.')
    return value


def check_commit(args, signals, public):
    check_korean(args['strategy'])
    check_korean(args['debate_synthesis'])
    speech = args['utterance'].strip()
    recovery.check_spoken(speech)
    check_korean(speech, public=True)
    if recovery.has_stall(signals):
        if len(speech) < 20:
            recovery.stagnation('정체 신호가 있는 턴의 공개 발화는 20자 이상으로 작성하세요.', speech)
        for row in public[-2:]:
            # A verbatim repeat of the counselor's own question is still a repeat.
            if row['role'] == 'counselor' and re.sub(r'\W+', '', speech) == re.sub(r'\W+', '', row['content']):
                recovery.stagnation('직전 상담사 발화를 반복하지 말고 다음 행동을 구체화하세요.', speech)
            if echoes(speech, row['content']):
                recovery.stagnation('직전 발화의 단순 반복에서 벗어나 다음 행동을 구체화하세요.', speech)
        if passive_line(speech):
            recovery.stagnation('단순 반영이나 대기에서 전환해 공개 발화에 구체적인 행동을 담으세요.', speech)


def specification():
    return dict(id=VERSION, label='P4_neon2 · 구체적 진전과 정체 전환', view='none',
                system_prompt=(HERE/'system.md').read_text(), description='공개 대화 기반 병렬 제안·상호 비판과 통합 발화',
                subagent_prompts=[{'kind': k, 'label': k} for k in ROLES])


def freeze(settings):
    if 'rs_prompt_bundle' not in settings:
        settings['rs_prompt_bundle'] = {s: (HERE/(s+'.md')).read_text() for s in ROLES}
    validate(settings['rs_prompt_bundle'], obj(**{s: {'type': 'string', 'minLength': 1} for s in ROLES}))
    if 'neon_playbook' not in settings:
        settings['neon_playbook'] = json.loads((HERE/'playbook.json').read_text())
    validate(settings['neon_playbook'], PLAYBOOK)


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
    signals = signals_for(public, board, turn, planned)
    data = nh.layers({'working_board': board, 'planned_turns': planned}, public, turn, signals, playbook)
    h = nh.Harness('counselor', config, base_build, backend.upstream, backend.stream_events,
                   backend.inspect_prompt, emit, cancelled)
    h.trace.update(runtime_signals=signals, playbook_version=playbook['version'])
    positions = parallel(ROLES[:2], lambda s: h.structured(s, prompts[s], data,
                         PROGRESS if s == 'progress' else POSITION, lambda v: check_position(v, s)))
    critiques = parallel(ROLES[2:], lambda s: h.structured(s, prompts[s], {**data, 'positions':positions,
                  'critique_target':'progress' if s == 'alliance_critique' else 'alliance'}, CRITIQUE, lambda v: korean_fields(v, CRITIQUE)))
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
            korean_fields(args, BOARD)
            mode = args['conversation_mode']
            streak = board.get('consecutive_mode_turns', 0) if mode == board.get('conversation_mode') else 0
            next_board.update(args, consecutive_mode_turns=streak+1, stall_signal=signals)
            return {'updated': True}
        if not next_board:
            raise ValueError('공개 작업 메모를 먼저 갱신하세요.')
        check_commit(args, signals, public)
        return {'accepted': True}

    judge_prompt = settings['counselor_system_prompt'].replace(OLD_SIGNAL_INSTRUCTION, SIGNAL_INSTRUCTION)
    judge = h.loop('judge', judge_prompt, {**data, 'debate':debate},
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
