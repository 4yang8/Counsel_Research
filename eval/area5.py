"""Independent whole-dialogue packets. Only contemporaneous inner content is visible."""
import uuid

KINDS = ('area5_private', 'area5_public', 'area5_public_anchors')
INNER_FIELDS = {
    'appraisal': ('interpretation', 'immediate_feeling', 'uncertainty', 'relevant_evidence'),
    'turn_goal': ('intention', 'grounds', 'uncertainty'),
    'response_plan': ('action', 'reason'),
    'private_position': ('actual_wish', 'intended_message', 'withheld_content', 'withholding_reason',
                         'counselor_stance', 'stance_expression'),
}


def make_tasks(docs, repeats):
    tasks = []
    for doc in docs:
        def task(kind, r, **extra):
            return dict(id=uuid.uuid4().hex[:20], document=doc['id'], repeat=r, kind=kind, **extra)
        anchor = task('area5_public_anchors', 0)
        for repeat in range(repeats):
            tasks.append(task('area5_private', repeat))
            if repeat == 0:
                tasks.append(anchor)
            tasks.append(task('area5_public', repeat, depends_on=anchor['id']))
    return tasks


def inner_content(inner):
    result = {}
    for group, fields in INNER_FIELDS.items():
        block = inner.get(group)
        if isinstance(block, dict):
            result[group] = {k: block[k] for k in fields if isinstance(block.get(k), str)}
    return result


def input_packet(doc, task):
    kind = task['kind']
    if kind not in KINDS:
        raise ValueError('Unknown area5 task')
    turns = []
    for row in doc['turns']:
        item = {k: row[k] for k in ('turn', 'counselor', 'client') if k in row}
        if kind == 'area5_private':
            item['inner'] = inner_content(row['inner'])
        turns.append(item)
    if doc.get('trailing_counselor'):
        turns.append({k: doc['trailing_counselor'][k] for k in ('turn','counselor')})
    return dict(packet_id=task['id'], turns=turns)
