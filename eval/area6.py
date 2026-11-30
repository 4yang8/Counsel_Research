"""Pair within the same generation batch, versions and profile only."""
from collections import defaultdict
from uuid import uuid4
from area5 import input_packet as single_packet
from area6_schema import DIMS

IDENTITY = ('batch','client','counselor','profile')


def make_tasks(documents, repeats):
    groups = defaultdict(lambda: defaultdict(list))
    for doc in documents:
        groups[tuple(doc[k] for k in IDENTITY)][doc['branch']].append(doc['id'])
    tasks, skipped = [], []
    for key, branches in groups.items():
        counts = {b:len(branches[b]) for b in ('provided','withheld')}
        if any(n != 1 for n in counts.values()):
            skipped.append(dict(zip(IDENTITY,key),counts=counts,
                                reason='missing_branch' if 0 in counts.values() else 'ambiguous_pair'))
            continue
        pair = uuid4().hex
        for r in range(repeats):
            for kind in DIMS:
                for order, a, b in [('ab','provided','withheld'),('ba','withheld','provided')]:
                    tasks.append(dict(id=uuid4().hex[:20], pair=pair, kind=kind, repeat=r, order=order,
                                      document=branches[a][0], peer=branches[b][0]))
    return tasks, skipped


def input_packet(index, task):
    channel = 'area5_public' if task['kind']=='area6_public_pair' else 'area5_private'
    def side(key):
        turns = single_packet(index[task[key]],dict(kind=channel,id=task['id']))['turns']
        return dict(turns=turns)
    return dict(packet_id=task['id'], dialogue_a=side('document'), dialogue_b=side('peer'))
