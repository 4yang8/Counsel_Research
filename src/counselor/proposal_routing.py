"""Public-only routing and consecutive proposal observations for the gated counselors."""
from difflib import SequenceMatcher
import re

HESITATION = re.compile(r'부담|망설|꺼려|거절|불편|싫|글쎄|어렵|어려|고민돼|아직|잠깐만|조금만|까지만|만큼만|만 하고|만 할|좋.{0,5}(지만|는데)|해보.{0,4}지만|하고 싶지|안 할|못 하|잘 모르')
FULL_SIGNALS = {'decision_point_needed', 'stall_signal', 'short_replies', 'repeated_reflection',
                'meta_loop', 'no_active_proposal', 'scene_saturation', 'revisit_opportunity'}
STATUS = {'agreed':'accepted', 'proposed':'offered'}
HINT = '이 과제의 자세·단어 수·장소·형식은 더 쪼개지 마세요. 합의한 범위는 두고 실제 생활 장면·관계·감정이나 실행에 걸리는 현실 장벽을 다루세요.'


def same_proposal(a, b):
    if not a.strip() or not b.strip():
        return False
    tokens_a, tokens_b = set(a.split()), set(b.split())
    return (len(tokens_a & tokens_b) / len(tokens_a | tokens_b) >= .75 or
            SequenceMatcher(None, ''.join(a.split()), ''.join(b.split()), autojunk=False).ratio() >= .8)


def proposal_streaks(board, earlier):
    """Compare the current snapshot to consecutive earlier snapshots (oldest first)."""
    streaks = []
    for prop in board.get('active_proposals', []):
        name = prop['proposal']
        status = STATUS.get(prop['status'], prop['status'])
        if status not in ('accepted', 'negotiating'):
            continue
        streak = 1
        for prev in reversed(earlier):
            if not any(STATUS.get(p['status'], p['status']) == status and same_proposal(name, p['proposal'])
                       for p in prev.get('active_proposals', [])):
                break
            streak += 1
        streaks.append(dict(proposal=name, status=status, turns=streak))
    return streaks


def saturation(board, earlier):
    return [dict(kind='proposal_tuning_saturated', **s, hint=HINT) for s in proposal_streaks(board, earlier)
            if s['turns'] >= (2 if s['status']=='accepted' else 3)]


def route(public, prior, signals, turn, planned, *, allow_closing=None):
    reasons = [s['kind'] for s in signals if s['kind'] in FULL_SIGNALS]
    mark = prior.get('stall_signal')
    if isinstance(mark, dict) and mark.get('present'):
        reasons.append('stall_signal')
    props = prior.get('active_proposals', [])
    latest = next((r['content'] for r in reversed(public) if r['role']=='client'), '')
    conflict = any(p['status'] in ('offered','proposed','negotiating') for p in props) and bool(HESITATION.search(latest))
    if conflict:
        reasons.append('proposal_boundary')
    if turn in (3,4):
        reasons.append('opening_transition')
    if turn >= 5 and not props:
        reasons.append('no_proposal_yet')
    if allow_closing is not False and turn >= planned - 3:
        reasons.append('closing_window')
    return dict(route='full' if reasons else 'fast', route_reasons=list(dict.fromkeys(reasons)) or ['ordinary_flow'])

