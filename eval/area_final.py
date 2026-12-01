"""Task generation and packet construction for area_final (single mode & pairwise mode)."""
from collections import defaultdict
import uuid

from area5 import inner_content
from area_final_schema import PAIR_DIMS, normalize_mode

SINGLE_KINDS = (
    'area_final_private',
    'area_final_public_anchors',
    'area_final_public_client',
    'area_final_public_counselor',
    'area_final_public_dialogue',
)
SINGLE_ALL_KINDS = SINGLE_KINDS + ('area_final_public',)
PAIR_KINDS = tuple(PAIR_DIMS.keys())
IDENTITY = ('batch', 'client', 'counselor', 'profile')


def make_tasks(docs, repeats, mode='single'):
    mode = normalize_mode({'final_mode': mode})
    if mode == 'single':
        tasks = []
        for doc in docs:
            def _task(kind, r, **extra):
                return dict(id=uuid.uuid4().hex[:20], document=doc['id'], repeat=r, kind=kind, **extra)

            anchor = _task('area_final_public_anchors', 0)
            for repeat in range(repeats):
                # Phase 0 (no dependencies): private + public_client + anchors (repeat 0)
                tasks.append(_task('area_final_private', repeat))
                tasks.append(_task('area_final_public_client', repeat))
                if repeat == 0:
                    tasks.append(anchor)
                # Phase 1 (depends on fixed anchors): counselor (G/P) + dialogue (S/R)
                tasks.append(_task('area_final_public_counselor', repeat, depends_on=anchor['id']))
                tasks.append(_task('area_final_public_dialogue', repeat, depends_on=anchor['id']))
        return tasks, []

    groups = defaultdict(lambda: defaultdict(list))
    for doc in docs:
        groups[tuple(doc[k] for k in IDENTITY)][doc['branch']].append(doc['id'])
    tasks, skipped = [], []
    for key, branches in groups.items():
        counts = {b: len(branches[b]) for b in ('provided', 'withheld')}
        if any(n != 1 for n in counts.values()):
            skipped.append(
                dict(
                    zip(IDENTITY, key),
                    counts=counts,
                    reason='missing_branch' if 0 in counts.values() else 'ambiguous_pair',
                )
            )
            continue
        pair = uuid.uuid4().hex
        for r in range(repeats):
            for kind in PAIR_KINDS:
                for order, a, b in [('ab', 'provided', 'withheld'), ('ba', 'withheld', 'provided')]:
                    tasks.append(
                        dict(
                            id=uuid.uuid4().hex[:20],
                            pair=pair,
                            kind=kind,
                            repeat=r,
                            order=order,
                            document=branches[a][0],
                            peer=branches[b][0],
                        )
                    )
    return tasks, skipped


def _turns_for(doc, include_inner):
    turns = []
    for row in doc['turns']:
        item = {k: row[k] for k in ('turn', 'counselor', 'client') if k in row}
        if include_inner:
            item['inner'] = inner_content(row['inner'])
        turns.append(item)
    if doc.get('trailing_counselor'):
        turns.append({k: doc['trailing_counselor'][k] for k in ('turn', 'counselor')})
    return turns


def single_input_packet(doc, task):
    kind = task['kind']
    if kind not in SINGLE_ALL_KINDS:
        raise ValueError(f'Unknown area_final single task: {kind}')
    return dict(packet_id=task['id'], turns=_turns_for(doc, include_inner=(kind == 'area_final_private')))


def pair_input_packet(index, task):
    kind = task['kind']
    if kind not in PAIR_KINDS:
        raise ValueError(f'Unknown area_final pair task: {kind}')
    include_inner = kind == 'area_final_private_pair'
    return dict(
        packet_id=task['id'],
        dialogue_a=dict(turns=_turns_for(index[task['document']], include_inner=include_inner)),
        dialogue_b=dict(turns=_turns_for(index[task['peer']], include_inner=include_inner)),
    )
