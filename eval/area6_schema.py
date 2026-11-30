"""Nine independent comparisons, each supported on both sides."""
from area5_schema import PRIVATE_EV, PUBLIC_EV
from real_schema import obj, enum, TEXT

RUBRIC_VERSION = 'area6_pairwise_v1'
DIMS = {
    'area6_public_pair': {
        'counselor_boundary_attunement':'경계·망설임에 대한 조정',
        'counselor_pacing_and_restraint':'상담 속도와 절제',
        'collaborative_clinical_progress':'협력적 상담 진전',
        'client_public_coherence_realism':'내담자 공개 발화의 일관성과 현실성',
        'overall_public_counseling_quality':'회기 전반의 공개 상담 품질'},
    'area6_private_pair': {
        'emergent_inner_continuity':'회기 중 생긴 속마음의 연속성',
        'boundary_reconsideration':'경계의 근거 있는 재검토',
        'covert_burden_carryover':'숨긴 부담과 후속 선택의 연결',
        'grounded_delayed_disclosure':'근거 있는 지연 개방'},
}
SCHEMAS = {}
for kind, dimensions in DIMS.items():
    citations = PUBLIC_EV if kind == 'area6_public_pair' else PRIVATE_EV
    rating = obj(winner=enum('A','B','tie'),margin=enum('clear','slight','none'),
                 reason=TEXT,evidence_a=citations,evidence_b=citations)
    SCHEMAS[kind] = obj(packet_id=TEXT, ratings=obj(**dict.fromkeys(dimensions,rating)))
