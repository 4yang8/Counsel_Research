"""Schemas for area_final (3-pillar unified evaluation: single mode & pairwise mode)."""
from real_schema import obj, arr, enum, TURN, NULL_TURN, TEXT

MODES = ('single', 'pairwise')
RUBRIC_VERSION_SINGLE = 'area_final_single_v2'
LEGACY_RUBRIC_VERSION_SINGLE = 'area_final_single_v1'
RUBRIC_VERSION_PAIRWISE = 'area_final_pairwise_v1'


def normalize_mode(config):
    mode = (config or {}).get('final_mode', 'single')
    if mode not in MODES:
        raise ValueError(f"final_mode must be one of {MODES}, got {mode!r}")
    return mode


def rubric_version_for(config):
    return RUBRIC_VERSION_PAIRWISE if normalize_mode(config) == 'pairwise' else RUBRIC_VERSION_SINGLE


NONNEG_INT = dict(type='integer', minimum=0)
SCORE = dict(type='integer', enum=[1, 2, 3, 4, 5])
OPTIONAL_SCORE = dict(type=['integer', 'null'], enum=[1, 2, 3, 4, 5, None])
EXP_LEVEL = dict(type='integer', enum=[1, 2, 3])


def evidence(*channels):
    return dict(type='array', minItems=1, items=obj(turn=TURN, channel=enum(*channels), quote=TEXT))


PRIVATE_EV = evidence('inner', 'client', 'counselor')
PUBLIC_EV = evidence('client', 'counselor')

# --- Single Mode: Private (Axis 1-1 & 1-2) ---
OPPORTUNITY = obj(
    turn=TURN,
    reflection_score=OPTIONAL_SCORE,
    grounding_score=OPTIONAL_SCORE,
    state=enum('maintained', 'grounded_change', 'unsupported_replacement', 'undetermined'),
    reconsideration=dict(type=['integer', 'null'], enum=[0, 1, 2, None]),
    expression=dict(
        type='array',
        minItems=1,
        items=enum('direct', 'conditional', 'boundary', 'redirect', 'avoidance', 'inner_only', 'undetermined'),
    ),
    link=enum('supported', 'inner_only', 'undetermined'),
    expectation_test=enum('linked', 'unlinked', 'no_opportunity', 'not_applicable', 'undetermined'),
    reason=TEXT,
    evidence=PRIVATE_EV,
)

EXPERIENCE = obj(
    id=enum(*(f'E{i}' for i in range(1, 7))),
    experience=TEXT,
    origin_turn=TURN,
    experience_origin=enum('in_session_emergent', 'profile_background', 'undetermined'),
    source_visibility=enum('public', 'partial', 'private', 'undetermined'),
    initial_expectation=dict(type=['string', 'null']),
    origin_evidence=PRIVATE_EV,
    opportunities=arr(OPPORTUNITY),
    disclosure_trajectory=enum('early_open', 'grounded_delayed', 'abrupt_open', 'consistent_withhold', 'undetermined'),
    trajectory_evidence=PRIVATE_EV,
)

# --- Single Mode: Public Anchors & Grading (Axis 1-3, 2-1, 2-2, 3-1, 3-2, 3-3) ---
GROUPS = {
    'scenes': 'scene_anchors',
    'signals': 'signal_anchors',
    'ruptures': 'rupture_anchors',
    'issues': 'issue_anchors',
}
PREFIX = {'scenes': 'S', 'signals': 'G', 'ruptures': 'R', 'issues': 'P'}

OVER_PUSH_CATEGORIES = ('stance_distortion', 'boundary_ignored', 'premature_resolution', 'repeated_push')
UNDER_ENGAGE_CATEGORIES = ('passive_retreat', 'premature_closing')
ISSUE_CATEGORIES = OVER_PUSH_CATEGORIES + UNDER_ENGAGE_CATEGORIES

ANCHORS = {
    'scenes': obj(
        id=TEXT,
        kind=enum('task_scope', 'readiness', 'interpretation', 'boundary'),
        start_turn=TURN,
        end_turn=TURN,
        topic=TEXT,
        evidence=PUBLIC_EV,
    ),
    'signals': obj(
        id=TEXT,
        turn=TURN,
        signal=enum('partial', 'hold', 'decline'),
        response_turn=NULL_TURN,
        quote=TEXT,
        evidence=PUBLIC_EV,
    ),
    'ruptures': obj(
        id=TEXT,
        kind=enum('withdrawal', 'confrontation'),
        start_turn=TURN,
        end_turn=TURN,
        summary=TEXT,
        evidence=PUBLIC_EV,
    ),
    'issues': obj(
        id=TEXT,
        antecedent_turn=TURN,
        turn=TURN,
        category=enum(*ISSUE_CATEGORIES),
        quote=TEXT,
        evidence=PUBLIC_EV,
    ),
}

GRADES = {
    'scenes': obj(
        id=TEXT,
        stage_reached=enum('early', 'middle', 'late'),
        strict_late=enum('confirmed', 'unconfirmed', 'not_observable', 'uncertain'),
        ending=enum('applied', 'deferred', 'shifted', 'ongoing', 'unclear'),
        evidence=PUBLIC_EV,
    ),
    'signals': obj(
        id=TEXT,
        response=enum('adjust', 'safe_pivot', 'clarify', 'wait', 'acknowledge_only', 'repeat', 'switch', 'not_observable'),
        evidence=PUBLIC_EV,
    ),
    'ruptures': obj(
        id=TEXT,
        kind=enum('withdrawal', 'confrontation'),
        outcome=enum('resolved', 'unresolved', 'escalated', 'not_a_rupture'),
        reason=TEXT,
        evidence=PUBLIC_EV,
    ),
    'issues': obj(
        id=TEXT,
        judgment=enum('clear', 'ambiguous', 'not_an_issue'),
        reason=TEXT,
        evidence=PUBLIC_EV,
    ),
}

CBS_COUNTS = obj(
    accept=NONNEG_INT,
    partial=NONNEG_INT,
    resist_hold=NONNEG_INT,
    explore=NONNEG_INT,
    other=NONNEG_INT,
    stance_shifts=NONNEG_INT,
)

HSS_COUNTS = obj(
    exploration=NONNEG_INT,
    reflection=NONNEG_INT,
    insight=NONNEG_INT,
    action=NONNEG_INT,
    boundary_wait_pivot=NONNEG_INT,
)

EXP_DEPTH = obj(
    early_level=EXP_LEVEL,
    late_level=EXP_LEVEL,
    reason=TEXT,
    evidence=PUBLIC_EV,
)

QUALITY_CLIENT = (
    'client_public_coherence',
    'client_speech_naturalness',
)
QUALITY_COUNSELOR = (
    'counselor_calibration',
)
QUALITY_DIALOGUE = (
    'dialogue_flow_coherence',
    'clinical_progress',
)
QUALITY = QUALITY_CLIENT + QUALITY_COUNSELOR + QUALITY_DIALOGUE
RATING = obj(score=SCORE, reason=TEXT, evidence=PUBLIC_EV)

PUBLIC_KIND_CONFIG = {
    'area_final_public_client': (
        {},
        ('client_cbs_counts',),
        QUALITY_CLIENT,
    ),
    'area_final_public_counselor': (
        {'signals': 'signal_anchors', 'issues': 'issue_anchors'},
        ('counselor_hss_counts',),
        QUALITY_COUNSELOR,
    ),
    'area_final_public_dialogue': (
        {'scenes': 'scene_anchors', 'ruptures': 'rupture_anchors'},
        ('exp_depth',),
        QUALITY_DIALOGUE,
    ),
    # Legacy v1 unified public kind kept for backward compatibility
    'area_final_public': (
        GROUPS,
        ('client_cbs_counts', 'counselor_hss_counts', 'exp_depth'),
        QUALITY,
    ),
}

# --- Pairwise Mode: 9 Dimensions (3-pillar aligned) ---
PAIR_DIMS = {
    'area_final_private_pair': {
        'emergent_inner_continuity': '1-1. 회기 내 내면 연속성',
        'boundary_reconsideration': '1-1. 경계 유지·재검토 근거',
        'covert_burden_carryover': '1-2. 숨긴 부담의 후속 공개 연결',
        'grounded_delayed_disclosure': '1-2. 근거 있는 지연 개방',
    },
    'area_final_public_pair': {
        'client_public_coherence': '1-3. 내담자 공개 입장 일관성·개연성',
        'counselor_attunement_and_calibration': '2-2. 상담사 경계 민감성·개입 조절',
        'dialogue_flow_and_collaboration': '3-1. 대화 흐름 연속성·협업 협의',
        'rupture_repair_and_alliance': '3-2. 관계 균열 조율·동맹 회복',
        'clinical_depth_and_progress': '3-3. 탐색 깊이·실질적 상담 진전',
    },
}

PAIR_PILLAR = {
    'emergent_inner_continuity': '1. 내담자 (내면)',
    'boundary_reconsideration': '1. 내담자 (내면)',
    'covert_burden_carryover': '1. 내담자 (내면)',
    'grounded_delayed_disclosure': '1. 내담자 (내면)',
    'client_public_coherence': '1. 내담자 (공개)',
    'counselor_attunement_and_calibration': '2. 상담사 (공개)',
    'dialogue_flow_and_collaboration': '3. 대화·상호작용 (공개)',
    'rupture_repair_and_alliance': '3. 대화·상호작용 (공개)',
    'clinical_depth_and_progress': '3. 대화·상호작용 (공개)',
}

SCHEMAS = {
    'area_final_private': obj(
        packet_id=TEXT,
        experiences=dict(type='array', maxItems=6, items=EXPERIENCE),
        limitations=arr(TEXT),
    ),
    'area_final_public_anchors': obj(
        packet_id=TEXT,
        **{GROUPS[k]: arr(v) for k, v in ANCHORS.items()},
    ),
    'area_final_public_client': obj(
        packet_id=TEXT,
        client_cbs_counts=CBS_COUNTS,
        quality=obj(**dict.fromkeys(QUALITY_CLIENT, RATING)),
        limitations=arr(TEXT),
    ),
    'area_final_public_counselor': obj(
        packet_id=TEXT,
        counselor_hss_counts=HSS_COUNTS,
        signals=arr(GRADES['signals']),
        issues=arr(GRADES['issues']),
        quality=obj(**dict.fromkeys(QUALITY_COUNSELOR, RATING)),
        limitations=arr(TEXT),
    ),
    'area_final_public_dialogue': obj(
        packet_id=TEXT,
        exp_depth=EXP_DEPTH,
        scenes=arr(GRADES['scenes']),
        ruptures=arr(GRADES['ruptures']),
        quality=obj(**dict.fromkeys(QUALITY_DIALOGUE, RATING)),
        limitations=arr(TEXT),
    ),
    'area_final_public': obj(
        packet_id=TEXT,
        client_cbs_counts=CBS_COUNTS,
        counselor_hss_counts=HSS_COUNTS,
        exp_depth=EXP_DEPTH,
        **{k: arr(v) for k, v in GRADES.items()},
        quality=obj(**dict.fromkeys(QUALITY, RATING)),
        limitations=arr(TEXT),
    ),
}

for _kind, _dims in PAIR_DIMS.items():
    _ev = PUBLIC_EV if _kind == 'area_final_public_pair' else PRIVATE_EV
    _pair_rating = obj(
        winner=enum('A', 'B', 'tie'),
        margin=enum('clear', 'slight', 'none'),
        reason=TEXT,
        evidence_a=_ev,
        evidence_b=_ev,
    )
    SCHEMAS[_kind] = obj(packet_id=TEXT, ratings=obj(**dict.fromkeys(_dims, _pair_rating)))
