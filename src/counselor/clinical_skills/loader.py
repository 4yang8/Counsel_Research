from pathlib import Path

from counselor.proposal_routing import HESITATION

DIRECTORY = Path(__file__).parent
SKILLS = {
    'opening_rapport': ('첫 만남', '초반에 일상과 상담에 온 이유를 알아갈 때'),
    'boundary_attunement': ('경계와 망설임', '내담자가 부담이나 한계를 표현할 때'),
    'scope_negotiation': ('작업 범위 협의', '실제 해볼 일이나 해석의 범위를 조율할 때'),
    'life_scene_deepening': ('생활 장면 탐색', '합의 뒤 일상이나 걸림돌로 돌아갈 때'),
    'delayed_disclosure_and_closing': ('뒤늦은 이야기와 마무리', '막바지에 새 이야기나 남은 일을 다룰 때'),
}


def skill_catalog(*, ongoing=False, deepening_v2=False):
    return [dict(id='life_scene_deepening_v2' if deepening_v2 and k == 'life_scene_deepening' else k,
                 title=v[0], when_to_use=v[1]) for k, v in SKILLS.items()
            if not ongoing or k != 'delayed_disclosure_and_closing']


def load_skill(skill_id, *, ongoing=False, deepening_v2=False):
    if deepening_v2 and skill_id == 'life_scene_deepening':
        skill_id = 'life_scene_deepening_v2'
    if skill_id not in {s['id'] for s in skill_catalog(ongoing=ongoing, deepening_v2=deepening_v2)}:
        raise ValueError('목차에서 임상 스킬을 선택하세요.')
    return (DIRECTORY / (skill_id + '.md')).read_text(encoding='utf-8').strip()


def select_clinical_skill(data, latest, *, ongoing=False, deepening_v2=False):
    turn = data['current_turn']
    deepening = 'life_scene_deepening_v2' if deepening_v2 else 'life_scene_deepening'
    if not ongoing and turn >= data.get('planned_turns', 30) - 3:
        return 'delayed_disclosure_and_closing'
    if any(s['kind'] == 'proposal_tuning_saturated' for s in data['runtime_stall_signals']):
        return deepening
    if 'proposal_boundary' in data['route_reasons'] or HESITATION.search(latest):
        return 'boundary_attunement'
    if data['route'] == 'full':
        return 'scope_negotiation'
    return 'opening_rapport' if turn <= 4 else deepening

