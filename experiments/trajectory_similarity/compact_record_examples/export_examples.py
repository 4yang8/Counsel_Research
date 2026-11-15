"""Read-only export of actual inner records; no model calls or rewritten content."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BATCH = ROOT / 'runs/batches/1113_215734'
OUT = Path(__file__).with_name('compact_적용전후_실제기록_10사례.txt')
# Chosen by profile, stage, branch and counselor coverage, not by length reduction.
CASES = [
    ('P3rs_ledger', 'gold_001', 'common', 1, False),
    ('P3rs_ledger', 'gold_003', 'common', 1, False),
    ('P3rs_ledger', 'gold_001', 'provided', 5, False),
    ('P3rs_ledger', 'gold_002', 'provided', 8, False),
    ('P3rs_ledger', 'gold_004', 'provided', 7, False),
    ('P3rs_ledger', 'gold_005', 'withheld', 8, False),
    ('P3rs_tools', 'gold_003', 'provided', 8, False),
    ('P3rs_dual', 'gold_002', 'provided', 8, False),
    ('P3rs_ledger', 'gold_001', 'common', 1, True),
    ('P3rs_ledger', 'gold_004', 'provided', 8, True),
]
FIELDS = {
    'appraisal': '상황 해석·감정·근거',
    'turn_goal': '이번 턴의 목표',
    'response_plan': '표현 계획과 이유',
    'private_position': '속마음·전달 의미·보류 내용',
    'experience_links': '과거 경험과 현재 반응의 연결',
    'experience_review': '과거 경험별 검토',
    'item_decisions': '비공개 항목별 표현 결정',
}


def chars(value):
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(chars(v) for v in value.values())
    if isinstance(value, list):
        return sum(chars(v) for v in value)
    return 0


def load(version, counselor, profile, branch, turn):
    paths = list((BATCH / f'{version}__{counselor}').glob(f'*_{profile}__{branch}.json'))
    assert len(paths) == 1, paths
    path = paths[0]
    data = json.loads(path.read_text())
    records = list(data['client_state']['records'])
    if data.get('common_prefix'):
        common = json.loads((path.parent / data['common_prefix']['file']).read_text())
        records = common['client_state']['records'] + records
    record = next(r for r in records if r['turn'] == turn)
    return path, data, record, [r for r in records if turn - 2 <= r['turn'] < turn]


def main():
    pairs = []
    for counselor, profile, branch, turn, items in CASES:
        versions = ('Q3cm_strict_items', 'Q3cm_strict_compact_items') if items else ('Q3cm_strict', 'Q3cm_strict_compact')
        pairs.append((counselor, profile, branch, turn, versions,
                      [load(v, counselor, profile, branch, turn) for v in versions]))
    lines = [
        'compact 적용 전/후 버전의 실제 내면 기록 비교 — 10사례',
        '생성 배치: 1113_215734 / 추출일: 2026-11-15',
        '',
        '읽는 방법',
        '- 기존 strict 생성 기록과 compact 생성 기록의 비교다. 같은 원문을 나중에 요약한 전후 쌍이 아니다.',
        '- 상담사 버전·프로필·턴·분기 조건을 맞췄지만 대화와 내면은 각 버전에서 별도로 생성됐다.',
        '- 첫 턴은 이전 대화가 없어 비교가 더 단순하다. 이후 턴은 실제 상담사 질문과 앞선 대화도 다를 수 있다.',
        '- 1~8번은 strict/strict_compact, 9~10번은 items/compact_items 비교다.',
        '- 프로필 5종, 상담사 3종, 초기/후기 및 제공/미제공 사례를 포함하도록 사전에 지정했다.',
        '- 짧아진 정도나 평가 점수로 사례를 선별하지 않았다. 전체 배치의 평균 또는 인과 효과를 뜻하지 않는다.',
        '- 원본 client_state.records의 inner 전체를 JSON으로 그대로 표시한다. 평가 입력에서 제외된 experience_review도 포함한다.',
        '- 모델 reasoning, 이전 기록 입력 전체, 누적 상태는 이번 턴 inner와 달라 포함하지 않는다.',
        '- 본문 글자 수는 모든 문자열 값의 길이 합(공백 포함)이다. 키·괄호·정수·JSON 들여쓰기는 제외한다.',
        '- 아래 내용은 원문이며 오탈자·외국어·중복 문장을 수정하지 않았다.',
        '', '사례별 길이 요약 (미적용 → compact 적용)',
    ]
    for i, (c, p, b, t, versions, sides) in enumerate(pairs, 1):
        a, z = [chars(s[2]['inner']) for s in sides]
        lines.append(f'{i:02d}. {c} / {p} / {b} / {t}턴 / {"items 기반" if "items" in versions[0] else "strict 기반"}: {a:,} → {z:,}자 ({(z/a-1)*100:+.1f}%)')
    for i, (c, p, b, t, versions, sides) in enumerate(pairs, 1):
        lines += ['', '=' * 90, f'사례 {i:02d} | {c} | {p} | {b} | {t}턴', '=' * 90]
        same = sides[0][2]['counselor_utterance'] == sides[1][2]['counselor_utterance']
        lines.append(f'이번 상담사 발화 원문 일치: {"예" if same else "아니오"} (일치하더라도 앞선 대화가 동일하다는 뜻은 아님)')
        lines += ['', '항목별 본문 글자 수: 미적용 / compact 적용']
        for key in dict.fromkeys(k for s in sides for k in s[2]['inner']):
            counts = [str(chars(s[2]['inner'][key])) if key in s[2]['inner'] else '항목 없음' for s in sides]
            lines.append(f'- {key} ({FIELDS.get(key, key)}): {counts[0]} / {counts[1]}')
        for label, version, (path, data, r, prev) in zip(['A. compact 미적용', 'B. compact 적용'], versions, sides):
            lines += ['', '-' * 70, f'{label}: {version}',
                      f'원본 파일: {path.relative_to(ROOT)}',
                      f'원본 SHA256: {hashlib.sha256(path.read_bytes()).hexdigest()}',
                      f'세션 ID: {data["session"]["session_id"]}',
                      f'기록 위치: client_state.records에서 turn={t}',
                      f'실제 기록 memory_mode: {r.get("memory_mode", "미기록")}',
                      f'이번 내면 본문 글자 수: {chars(r["inner"]):,}자',
                      '', '[직전 최대 2턴의 공개 대화]']
            if not prev:
                lines.append('(첫 턴으로 이전 대화 없음)')
            for x in prev:
                lines += [f'{x["turn"]}턴 상담사: {x["counselor_utterance"]}', f'{x["turn"]}턴 내담자: {x["utterance"]}']
            lines += ['', '[이번 상담사 발화]', r['counselor_utterance'],
                      '', '[이번 내면 기록 전체 — 원문]', json.dumps(r['inner'], ensure_ascii=False, indent=2),
                      '', '[이번 최종 내담자 발화]', r['utterance']]
    OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    # Verify that all 20 complete source inner objects appear without rewriting.
    text = OUT.read_text()
    assert len(pairs) == 10
    for *_, sides in pairs:
        for side in sides:
            assert json.dumps(side[2]['inner'], ensure_ascii=False, indent=2) in text
    print(OUT)
    print('\n'.join(lines[15:26]))
    print(f'{len(text):,} characters; 20 original inner records verified.')


if __name__ == '__main__':
    main()
