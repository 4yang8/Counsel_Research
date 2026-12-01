"""Version IDs and the shared pace clock for the Neon ablation."""
CLIENTS = ('Q4_neon3_base', 'Q4_neon3_pace', 'Q4_neon3_covert')
COUNSELORS = ('P4_neon3_base', 'P4_neon3_pace', 'P4_neon3_arc')


def session_progress(turn, planned=30, *, ongoing=False):
    if type(planned) is not int or planned < 1:
        raise ValueError('전체 회기 턴 수는 양의 정수여야 합니다.')
    if ongoing:
        phase = '회기 진행 중'
    elif turn >= planned - 4:
        phase = '회기 막바지'
    elif turn <= 4:
        phase = '회기 초반'
    else:
        phase = '회기 중반(충분한 시간 남음)'
    return {'current_turn': turn, 'planned_turns': planned, 'phase_hint': phase}
