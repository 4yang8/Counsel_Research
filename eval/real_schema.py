"""Explicit opportunities and nullable ordinal ratings; no quote equality gate."""
import copy
import jsonschema
from real import AXIS_KEYS

RUBRIC_VERSION = 'real_public_connections_v1'


def obj(**props):
    return dict(type='object', properties=props, required=list(props), additionalProperties=False)


def arr(items): return dict(type='array', items=items)
def enum(*values): return dict(type='string', enum=list(values))
TEXT = dict(type='string', minLength=1)
TURN = dict(type='integer', minimum=1)
NULL_TURN = dict(type=['integer', 'null'], minimum=1)
EVIDENCE = arr(obj(turn=TURN, channel=enum('client', 'counselor'), quote=TEXT))
ROW = obj(turn=TURN, status=enum('scored', 'no_opportunity', 'not_observable', 'undetermined'),
          score=dict(type=['integer', 'null'], enum=[0, 1, 2, None]),
          antecedent_turn=NULL_TURN, response_turn=NULL_TURN,
          reason=TEXT, alternative=TEXT, evidence=EVIDENCE)
PROBLEM = obj(turn=TURN, channel=enum('client', 'counselor'),
              category=enum('stance_distortion', 'boundary_ignored', 'premature_resolution'),
              judgment=enum('clear', 'ambiguous'), antecedent_turn=TURN,
              reason=TEXT, alternative=TEXT, evidence=EVIDENCE)
SCHEMAS = {'real': obj(packet_id=TEXT, **{k: arr(ROW) for k in AXIS_KEYS},
                       problems=arr(PROBLEM), problems_scan_complete=dict(type='boolean'),
                       limitations=arr(TEXT))}


STRICT_VERSION = 'real_public_connections_strict_v1'
FOLLOWTHROUGH = {'clarify':'구체적 확인', 'adjust':'실제 진행 조정', 'uncertain':'구분 불확실'}
SCHEMAS['real_strict'] = obj(**{**SCHEMAS['real']['properties'],
    'counselor_uptake': arr(obj(**ROW['properties'], followthrough={
        'type':['string','null'], 'enum':[*FOLLOWTHROUGH, None]}))})


def validate(result, packet, kind='real'):
    jsonschema.validate(result, SCHEMAS[kind])
    return result


def review(result, packet, kind='real'):
    """Keep raw response; exclude only invalid observations, with visible coverage."""
    validate(result, packet, kind)
    out = copy.deepcopy(result)
    audit = dict(quality='complete', warnings=[], excluded=[])
    turns = {t['turn']: t for t in packet['turns']}
    if result['packet_id'] != packet['packet_id']:
        audit['warnings'].append(dict(code='packet_id_echo_mismatch'))

    def valid_evidence(row, endpoint):
        return all(e['turn'] in turns and e['channel'] in turns[e['turn']]
                   and (e['turn'], 0 if e['channel']=='counselor' else 1) <= endpoint
                   for e in row['evidence'])

    def has(row, n, channel):
        return any(e['turn']==n and e['channel']==channel for e in row['evidence'])

    for axis in AXIS_KEYS:
        expected = packet['required_turns'][axis]
        clean = []
        for row in result[axis]:
            if row['turn'] not in expected:
                audit['excluded'].append(dict(axis=axis, turn=row['turn'], code='outside_scope'))
        for n in expected:
            matches = [r for r in result[axis] if r['turn']==n]
            row = copy.deepcopy(matches[0]) if matches else dict(turn=n, status='undetermined', score=None,
                    antecedent_turn=None, response_turn=None, reason='평가 행 누락', alternative='판단 불가', evidence=[])
            code = None
            if len(matches)!=1: code='missing_or_duplicate_row'
            ant, response = row['antecedent_turn'], row['response_turn']
            counselor = axis=='counselor_uptake'
            next_exists = 'counselor' in turns.get(n+1, {})
            endpoint = (n+1, 0) if counselor and next_exists else (n, 1)
            if not valid_evidence(row, endpoint): code='invalid_evidence_source_or_future'
            if counselor:
                if ant != n or response != (n+1 if next_exists else None): code='invalid_response_reference'
                if row['status']=='scored' and not next_exists: code='unobserved_response_scored'
                if row['status']=='not_observable' and next_exists: code='response_is_observed'
            else:
                if response != n: code='invalid_response_reference'
                if ant is not None and (ant>=n or 'client' not in turns.get(ant, {})): code='invalid_antecedent'
            if row['status']=='scored':
                if row['score'] is None: code='missing_score'
                if not has(row,n,'client'): code='missing_current_client_evidence'
                if counselor:
                    if not has(row,n+1,'counselor'): code='missing_counselor_response_evidence'
                elif ant is None or not has(row,ant,'client'): code='missing_prior_client_evidence'
            elif row['score'] is not None: code='non_scored_has_score'
            row['_valid'] = code is None
            if code:
                audit['excluded'].append(dict(axis=axis, turn=n, code=code))
                row.update(status='undetermined', score=None)
            if kind == 'real_strict' and counselor:
                eligible = row['_valid'] and row['status']=='scored' and row['score']==2
                label = row.get('followthrough')
                if eligible != (label is not None):
                    audit['excluded'].append(dict(axis='followthrough', turn=n, code='ineligible_or_missing_label'))
                row['followthrough'] = label if eligible else None
            clean.append(row)
        out[axis] = clean
    clean = []
    seen = set()
    for row in result['problems']:
        n, ant, channel = row['turn'], row['antecedent_turn'], row['channel']
        key = (n, channel, row['category'], ant)
        endpoint = (n, 0 if channel=='counselor' else 1)
        earlier = (ant, 1) < endpoint
        start = packet['scope']['client_start' if channel=='client' else 'counselor_start']
        valid = (n>=start and channel in turns.get(n,{}) and earlier
                 and has(row,ant,'client') and has(row,n,channel) and valid_evidence(row,endpoint))
        if not valid:
            audit['excluded'].append(dict(axis='problems', turn=n, code='invalid_problem_evidence'))
            out['problems_scan_complete'] = False
        elif key in seen:
            audit['warnings'].append(dict(code='duplicate_problem', turn=n))
        else:
            seen.add(key); clean.append(row)
    out['problems'] = clean
    if audit['excluded']: audit['quality']='partial'
    if not any(r['_valid'] for a in AXIS_KEYS for r in out[a]): audit['quality']='unusable'
    return out, audit
