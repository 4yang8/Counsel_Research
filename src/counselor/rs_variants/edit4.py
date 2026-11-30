"""Public-only speech guards and descriptive metadata for P4_edit4."""
import re
from difflib import SequenceMatcher

from counselor.P3rs.runtime import record as record_public
from counselor.P3q.runtime import squash
from counselor.P4_neon2.runtime import check_korean
from runtime import generation_recovery as recovery
from counselor.neon3 import passive_line

META = re.compile(r'(?:^|[.!?…\n(\[]|\s[-·])\s*(?:발화하지\s*않음|무발화(?:\s*유지)?|'
                  r'(?:세션|회기)\s*종료|침묵(?:\s*유지)?)\s*(?:$|[.!?…\n)\]])')


def compact(text):
    return ''.join(c for c in text if c.isalnum())


def echo(text, previous):
    a, b = compact(text), compact(previous)
    return bool(a and b) and SequenceMatcher(None, a, b, autojunk=False).ratio() >= .75


def runtime_stall_signals(public, board):
    short = reflected = 0
    last_client = last_counselor = ''
    for row in public:
        line = row['content']
        if row['role'] == 'client':
            short = short + 1 if len(compact(line)) <= 3 else 0
            last_client = line
        else:
            passive = not compact(line) or passive_line(line) or echo(line, last_client) or echo(line, last_counselor)
            reflected = reflected + 1 if passive else 0
            last_counselor = line
    meta = board['consecutive_mode_turns'] if board['conversation_mode'] == 'in_session_meta' else 0
    return [{'kind':kind, 'count':count} for kind, count in (
        ('short_replies', short), ('repeated_reflection', reflected), ('meta_loop', meta)) if count >= 2]


def check_utterance(text, signals, public):
    text = text.strip()
    if not compact(text) or META.search(text):
        raise ValueError('침묵이나 세션 지문 대신 내담자에게 직접 건넬 한국어 발화를 작성하세요.')
    recovery.check_spoken(text)
    check_korean(text, public=True)
    if recovery.has_stall(signals) and (len(text) < 20 or passive_line(text) or any(echo(text, r['content']) for r in public[-2:])):
        recovery.stagnation('20자 미만·수동 반영·직전 발화 반복 중 하나에 해당합니다.', text)


def align_check(parsed):
    """Structured target wins; a legacy primary target can fill an omitted one."""
    move, check = parsed['move'], parsed['reaction_check']
    if move in ('check_in', 'rupture_explore'):
        field = 'check_turn' if move == 'check_in' else 'rupture_turn'
        target = check['target_turn'] if check['kind'] == move and check['target_turn'] else parsed[field]
        parsed[field] = target
        parsed['reaction_check'] = {'kind':move if target else 'none', 'target_turn':target}
    elif check['kind'] == 'none':
        check['target_turn'] = 0


def record(parsed, public, pending, unchecked):
    # Retain an unverified annotation for analysis without adding it to future notes.
    marker = parsed['marker']
    latest = next((r['content'] for r in reversed(public) if r['role'] == 'client'), '')
    quote = squash(marker['quote'])
    unverified = marker['found'] and not (quote and quote in squash(latest))
    safe = {**parsed, 'marker':{'found':False, 'kind':'none', 'quote':''}} if unverified else parsed
    row, pending, unchecked = record_public(safe, public, pending, unchecked)
    if unverified:
        row['raw']['marker'] = marker.copy()
        row['marker'].update(marker, client_turn=sum(r['role']=='client' for r in public), quote_found=False, valid=False)
    if parsed['move'] == 'check_in' and not parsed['check_turn']:
        row['check'].update(is_check=False, valid=True)
    return row, pending, unchecked
