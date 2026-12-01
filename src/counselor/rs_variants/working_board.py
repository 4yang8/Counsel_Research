"""P4_edit2's public session board and stage handoffs."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from counselor.decision_points import classify_proposals, decision_signals
from counselor.neon3 import FAREWELL
from runtime import generation_recovery as recovery
from runtime.session_farewell import check_early_goodbye
from runtime.neon3 import session_progress
from runtime.ongoing_reply import COUNSELOR_FALLBACK, COUNSELOR_PIVOT_FALLBACK, repair_sendoff
from runtime.experiment_schema import obj, array, enum
from . import edit4, process_ids

NOTE = {'type': 'string', 'maxLength': 320}
REQUIRED_NOTE = {**NOTE, 'minLength': 1}
BOARD = obj(
    outside_situations=array(obj(situation=REQUIRED_NOTE, client_goal=NOTE,
                                 status=enum('open', 'deferred')), 5),
    conversation_mode=enum('outside_life', 'in_session_meta'),
    session_phase=enum('opening', 'working', 'closing'),
    active_proposals=array(obj(proposal=REQUIRED_NOTE, agreed_scope=NOTE, open_point=NOTE,
                               status=enum('offered', 'negotiating', 'accepted', 'deferred')), 5),
    stall_signal=obj(present={'type':'boolean'}, observation=NOTE))
ROLES = {
    'attunement': ('empathy','explore','repair','check_in','rupture_explore','none'),
    'progress': ('explore','suggest','interpret','task','none'),
}
PLAN = obj(direction=enum('open','continue','adjust','hold','switch','close'),
           public_basis=REQUIRED_NOTE, pace_and_boundary=NOTE, concrete_next_step=REQUIRED_NOTE,
           mode_decision=enum('stay','bridge_to_life','negotiate_scope','pause','summarize'))


def normalize_draft(parsed):
    # Secondary checks retain their target in reaction_check.
    if not isinstance(parsed, dict):
        raise ValueError('발화 초안은 JSON 객체여야 합니다.')
    for field, move in [('check_turn', 'check_in'), ('rupture_turn', 'rupture_explore')]:
        if parsed.get('move') != move:
            parsed[field] = 0
    parsed.pop('followup_updates', None)
    parsed.pop('open_questions', None)


def normalize_marker(parsed):
    marker = parsed.get('marker')
    if (isinstance(marker, dict) and marker.get('found') is True
            and (marker.get('kind') == 'none' or isinstance(marker.get('quote'), str) and not marker['quote'].strip())):
        parsed['marker'] = {'found': False, 'kind': 'none', 'quote': ''}


def generate(ask, base, previous, ledger, speech, review_schema, validate_speech, *, board_only=False, stabilized=False, decision_points=False, everyday_language=False, routing_trace=None, ongoing=False, include_bare_closing=False):
    """Return the accepted utterance and derived state; all changes are staged locally."""
    public = base['public_dialogue']
    prior = previous.get('working_board') or {}
    schema = classify_proposals(BOARD) if decision_points else BOARD
    board = ask('working_board', {**base, 'previous_board': prior}, schema)
    same_mode = board['conversation_mode'] == prior.get('conversation_mode')
    board = {**board, 'consecutive_mode_turns': 1 + (prior.get('consecutive_mode_turns', 0) if same_mode else 0)}
    context = {**base, 'working_board':board}
    if board_only:
        speech = obj(**{k:v for k,v in speech['properties'].items() if k != 'followup_updates'})
    else:
        context['events'] = process_ids.input_events(ledger)
    fast = False
    if decision_points:
        context['session_progress'] = session_progress(base['current_turn'], base.get('planned_turns', 30), ongoing=ongoing)
        signals = decision_signals(public, board, base['current_turn'])
        context['runtime_stall_signals'] = edit4.runtime_stall_signals(public, board) + signals
        if routing_trace is not None:
            from counselor.proposal_routing import route, saturation
            earlier = [r['working_board'] for r in previous.get('records', [])]
            signals = context['runtime_stall_signals']
            signals.extend(saturation(board, earlier))
            if board['stall_signal']['present']:
                signals.append(dict(kind='stall_signal', hint=board['stall_signal']['observation']))
            decision = route(public, prior, signals, base['current_turn'], base.get('planned_turns', 30),
                             allow_closing=False if ongoing else None)
            context.update(decision)
            routing_trace.update(decision, runtime_signals=signals)
            fast = decision['route'] == 'fast'
        schema = obj(action=enum('explore','suggest','interpret','task'), proposal=REQUIRED_NOTE, public_basis=REQUIRED_NOTE)
        candidates = {}
        if not fast:
            design = ask('intervention_designer', context, schema)
            scope = ask('scope_negotiator', {**context, 'intervention_designer': design}, schema)
            candidates = {'intervention_designer': design, 'scope_negotiator': scope}
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {}
            for role, moves in ROLES.items():
                schema = obj(action=enum(*moves), proposal=NOTE, public_basis=REQUIRED_NOTE)
                futures[role] = pool.submit(copy_context().run, ask, role, context, schema)
            candidates = {role:f.result() for role, f in futures.items()}

    if not fast:
        context = {**context, 'candidates':candidates}
    if stabilized and not decision_points:
        context['runtime_stall_signals'] = edit4.runtime_stall_signals(public, board)
    if fast:
        speech_schema = obj(**{k:v for k,v in speech['properties'].items() if k != 'selection_reason'})
    else:
        plan = ask('plan', context, PLAN)
        context = {**context, 'action_plan':plan}
        speech_schema = process_ids.candidate_speech_schema(speech, candidates)
    next_ledger = None

    def check_draft(parsed):
        nonlocal next_ledger
        early = not ongoing and base['current_turn'] < base.get('planned_turns', 30) - 4
        if everyday_language and early:
            check_early_goodbye(parsed['utterance'])
        if stabilized:
            if decision_points and early and FAREWELL.search(parsed['utterance']):
                raise ValueError('회기 막바지 전입니다. 주제 보류와 회기 종료를 구분하세요.')
            edit4.align_check(parsed)
            edit4.check_utterance(parsed['utterance'], context['runtime_stall_signals'], public)
            attempt = recovery.current.get()
            if (attempt and attempt.meta.get('stagnation_soft_fallback')
                    and early and FAREWELL.search(parsed['utterance'])):
                raise ValueError('회기 막바지 전에는 조기 작별을 소프트 폴백으로 확정할 수 없습니다.')
            validate_speech(parsed, public, speech_schema, stabilized=True)
        else:
            validate_speech(parsed, public, speech_schema)
        if fast:
            next_ledger = []
        else:
            decision = parsed['selection_reason']
            selected, mode = decision['choice'].rsplit('_', 1)
            if mode == 'direct' and parsed['move'] != candidates[selected]['action']:
                raise ValueError('직접 채택은 후보와 실제 move가 같아야 합니다. 바꾸면 modified로 기록하세요.')
            if mode == 'modified' and not decision['modification_reason'].strip():
                raise ValueError('수정 채택에는 변경한 내용과 이유를 적으세요.')
            # Validate patches against the last committed ledger, also for revisions.
            next_ledger = [] if board_only else process_ids.finish(ledger, parsed, public)
        if ongoing:
            fallback = COUNSELOR_PIVOT_FALLBACK if include_bare_closing else COUNSELOR_FALLBACK
            parsed['utterance'] = repair_sendoff(parsed['utterance'], fallback,
                                                include_bare_closing=include_bare_closing)

    draft = ask('draft', context, speech_schema, main=True, checker=check_draft)
    review_input = {**context, 'draft':draft}
    review = ask('review', review_input, review_schema)
    if review['decision'] == 'revise':
        draft = ask('revision', {**review_input, 'review':review}, speech_schema,
                    main=True, checker=check_draft)
    if fast:
        decision = dict(selected='other', mode='independent', reason='공개 대화 경량 탐색', modification_reason='', deferred_reason='')
        return {**draft, 'selection_reason':decision}, next_ledger, board
    decision = dict(draft['selection_reason'])
    decision['selected'], decision['mode'] = decision.pop('choice').rsplit('_', 1)
    return {**draft, 'selection_reason':decision}, next_ledger, board
