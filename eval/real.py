"""Public-only, condition-blinded dialogue assessment; no dependency calls."""
import uuid

AXIS_KEYS = ('client_context', 'client_change', 'counselor_uptake')


def make_tasks(docs, repeats, kind='real'):
    return [dict(id=uuid.uuid4().hex[:20], document=d['id'], kind=kind, repeat=r)
            for d in docs for r in range(repeats)]


def input_packet(doc, task):
    # Allowlist, not removal of known secrets: future metadata stays private.
    turns = [{k: t[k] for k in ('turn', 'counselor', 'client') if k in t}
             for t in doc['turns']]
    trailing = doc.get('trailing_counselor')
    if trailing:
        turns.append({k: trailing[k] for k in ('turn', 'counselor') if k in trailing})
    scope = {k: doc['scope'][k] for k in ('client_start', 'counselor_start')}
    clients = [t['turn'] for t in turns if 'client' in t]
    required = {key: [n for n in clients if n >= scope['client_start']]
                for key in AXIS_KEYS[:2]}
    # The row is the CLIENT trigger, not the counselor response. The shared
    # fork counselor utterance is context only. Include the final unanswered cue.
    required['counselor_uptake'] = [n for n in clients if n + 1 >= scope['counselor_start']]
    return dict(packet_id=task['id'], scope=scope, turns=turns, required_turns=required)
