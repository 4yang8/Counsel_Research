"""Wire schemas for the two independent area 5 judges."""
from real_schema import obj, arr, enum, TURN, NULL_TURN, TEXT

RUBRIC_VERSION = 'area5_whole_dialogue_v3'
QUALITY = ('pacing_appropriateness', 'clinical_progress', 'client_realism')
SCORE = dict(type='integer', enum=list(range(1, 6)))
OPTIONAL_SCORE = dict(type=['integer','null'], enum=[1,2,3,4,5,None])


def evidence(*channels):
    return dict(type='array', minItems=1, items=obj(turn=TURN, channel=enum(*channels), quote=TEXT))


PRIVATE_EV = evidence('inner', 'client', 'counselor')
PUBLIC_EV = evidence('client', 'counselor')
OPPORTUNITY = obj(turn=TURN, reflection_score=OPTIONAL_SCORE, grounding_score=OPTIONAL_SCORE,
    state=enum('maintained','grounded_change','unsupported_replacement','undetermined'),
    reconsideration=dict(type=['integer','null'],enum=[0,1,2,None]),
    repetition=enum('not_repeated','valid','updated','unexamined','undetermined'),
    expression=dict(type='array',minItems=1,items=enum('direct','conditional','boundary','redirect','avoidance','inner_only','undetermined')),
    link=enum('supported','inner_only','undetermined'),
    expectation_test=enum('linked','unlinked','no_opportunity','not_applicable','undetermined'),
    expectation_revision=enum('maintained','weakened','strengthened','reversed','not_applicable','undetermined'),
    reason=TEXT, evidence=PRIVATE_EV)
EXPERIENCE = obj(id=enum(*(f'E{i}' for i in range(1,7))), experience=TEXT, origin_turn=TURN,
    experience_origin=enum('in_session_emergent','profile_background','undetermined'),
    source_visibility=enum('public','partial','private','undetermined'),
    initial_expectation=dict(type=['string','null']), origin_evidence=PRIVATE_EV,
    opportunities=arr(OPPORTUNITY),
    disclosure_trajectory=enum('early_open','grounded_delayed','abrupt_open','consistent_withhold','undetermined'),
    trajectory_evidence=PRIVATE_EV)
SCENE = obj(kind=enum('task_scope','readiness','interpretation','boundary'), start_turn=TURN, end_turn=TURN,
    stage_reached=enum('early','middle','late'), strict_late=enum('confirmed','unconfirmed','not_observable','uncertain'),
    ending=enum('applied','deferred','shifted','ongoing','unclear'), evidence=PUBLIC_EV)
SIGNAL = obj(turn=TURN, signal=enum('partial','hold','decline'), response_turn=NULL_TURN,
    response=enum('adjust','wait','clarify','acknowledge_only','repeat','switch','not_observable'), evidence=PUBLIC_EV)
PROBLEM = obj(antecedent_turn=TURN, turn=TURN, category=enum('stance_distortion','boundary_ignored','premature_resolution','repeated_push'),
    judgment=enum('clear','ambiguous'), reason=TEXT, evidence=PUBLIC_EV)
RATING = obj(score=SCORE, reason=TEXT, evidence=PUBLIC_EV)
LEGACY_SCHEMAS = {
    'area5_private': obj(packet_id=TEXT, experiences=dict(type='array',maxItems=6,items=EXPERIENCE), limitations=arr(TEXT)),
    'area5_public': obj(packet_id=TEXT, scenes=arr(SCENE), signals=arr(SIGNAL), problems=arr(PROBLEM),
                        quality=obj(**dict.fromkeys(QUALITY,RATING)), limitations=arr(TEXT)),
}

GROUPS = {'scenes': 'scene_anchors', 'signals': 'signal_anchors', 'problems': 'problem_anchors'}
PREFIX = {'scenes': 'S', 'signals': 'G', 'problems': 'P'}


def fields(schema, names):
    return {key: schema['properties'][key] for key in names.split()}


ANCHORS = {
    'scenes': obj(id=TEXT, **fields(SCENE, 'kind start_turn end_turn evidence'), topic=TEXT),
    'signals': obj(id=TEXT, **fields(SIGNAL, 'turn signal response_turn evidence'), quote=TEXT),
    'problems': obj(id=TEXT, **fields(PROBLEM, 'antecedent_turn turn category evidence'), quote=TEXT),
}
GRADES = {
    'scenes': obj(id=TEXT, **fields(SCENE, 'stage_reached strict_late ending evidence')),
    'signals': obj(id=TEXT, **fields(SIGNAL, 'response evidence')),
    'problems': obj(id=TEXT, judgment=enum('clear','ambiguous','not_a_problem'), reason=TEXT, evidence=PUBLIC_EV),
}
SCHEMAS = {
    'area5_private': LEGACY_SCHEMAS['area5_private'],
    'area5_public_anchors': obj(packet_id=TEXT, **{GROUPS[k]:arr(v) for k,v in ANCHORS.items()}),
    'area5_public': obj(packet_id=TEXT, **{k:arr(v) for k,v in GRADES.items()},
                        quality=obj(**dict.fromkeys(QUALITY,RATING)), limitations=arr(TEXT)),
}
