"""Human-readable run names and target inventory, shared by CLI/local/UI."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

AXIS_DIR = 'figures_평가축별'
COMBO_DIR = 'figures_조합별'
KST = timezone(timedelta(hours=9))


def area_label(area):
    if area == 'area_final': return 'area_final'
    if area == 'area6': return '평가영역6'
    if area == 'area5': return '평가영역5'
    if area in ('real_strict','scope_strict'): return area_label(area.removesuffix('_strict'))+'_strict'
    if area=='scope': return '상담scope유형분석'
    if area=='real': return 'real평가영역'
    return '핵심평가영역' if area in (4,'core') else f'평가영역{area}'


def reserve_run(parent, area, now=None):
    if area not in (1, 2, 3, 4, 5, 6, 'area6', 'area5', 'area_final', 'core', 'real', 'scope', 'real_strict', 'scope_strict'):
        raise ValueError('평가영역은 1, 2, 3, 핵심(4/core), 5/area5, 6/area6, area_final, real, scope, real_strict, scope_strict 중 하나여야 합니다.')
    stamp = (now or datetime.now(KST)).astimezone(KST).strftime('%Y%m%d_%H%M%S')
    base = f'{stamp}_{area_label(area)}'
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    serial = 1
    while True:
        path = parent / (base if serial == 1 else f'{base}_{serial:02d}')
        try:
            path.mkdir(mode=0o700)
            return path
        except FileExistsError:
            serial += 1


def write_targets(run, manifest, docs, task_rows=None):
    """Counts are evaluation tasks, not fabricated dialogue quality judgments."""
    config = manifest['config']
    area = config.get('evaluation_area', 1)
    created = manifest.get('created_at')
    when = datetime.fromisoformat(created).astimezone(KST).strftime('%Y-%m-%d %H:%M:%S KST') if created else '미기록'
    by_doc = {d['id']: d for d in docs}
    rows = {r['task']: r for r in (task_rows or [])}
    counts = {}
    for b in manifest['batches']:
        counts[b['id']] = Counter()
    for t in manifest['tasks']:
        row = rows.get(t['id'], {})
        status = row.get('status', 'pending')
        if status == 'completed':
            quality = row.get('validation_quality', '')
            status = quality if quality in ('partial', 'unusable') else 'success'
        elif status in ('failed', 'invalid'):
            status = 'failed'
        elif status != 'blocked':
            status = 'pending'
        counts[by_doc[t['document']]['batch']][status] += 1
    esc = lambda v: str(v).replace('|', '\\|').replace('\n', ' ')
    lines = ['# 평가 대상', '',
             f'- 입력 고정 시각: {when}',
             f'- 평가영역: {area_label(area)}',
             f'- 평가 기준: `{manifest.get("rubric_version", "미기록")}`',
             f'- 평가자: `{config.get("agent", "codex")}` / 모델: `{config.get("model", "미기록")}` / effort: `{config.get("effort", "미기록")}` / 반복: {config.get("repeats", 1)}',
             f'- 대상: {len(manifest["batches"])}개 배치·조합 행, {len(docs)}개 분기 대화, {len(manifest["tasks"])}개 평가 작업',
             '- 공통 구간은 분기 대화 수에 중복 추가하지 않습니다. 평가영역2·3·핵심의 공통 경험 선정 작업은 한 번만 셉니다.',
             '- 아래 작업 상태는 입력 준비 또는 마지막 보고서 생성 시점의 상태입니다. 실시간 진행은 progress.json을 참조하세요.',
             '', '## 배치와 조합', '',
             '| 배치 | 내담자 | 상담사 | 제공 대화 | 미제공 대화 | 부분 생성 대화 | 분기 턴 | 계획 턴 |',
             '|---|---|---|---:|---:|---:|---:|---:|']
    if area == 5:
        lines = [line.replace('분기 대화','대화') if not line.startswith('- 공통 구간은') else
                 '- 각 대화 전체를 독립적으로 읽습니다. 공개 앵커는 한 번 고정하고 매 반복에서 내면과 공개를 각각 채점합니다.' for line in lines]
    if area == 'area_final':
        final_mode = config.get('final_mode', 'single')
        note = ('- [single 모드] 각 대화 전체를 독립적으로 읽습니다. Phase 0에서 내면·내담자 공개 평가와 공개 앵커를 고정하고, Phase 1에서 상담사·대화 상호작용을 각 축 전용 기준표로 독립 채점합니다.'
                if final_mode == 'single' else
                '- [pairwise 모드] 같은 프로필의 제공/미제공 대화를 AB/BA 양순서 블라인드로 대칭 비교합니다.')
        lines = [line.replace('분기 대화', '대화') if not line.startswith('- 공통 구간은') else note for line in lines]
    for b in manifest['batches']:
        ds = [d for d in docs if d['batch'] == b['id']]
        values = [b['id'], b['client'], b['counselor'],
                  sum(d['branch'] == 'provided' for d in ds), sum(d['branch'] == 'withheld' for d in ds),
                  sum(not d.get('generation_complete', True) for d in ds), b.get('fork_turn', '미기록'), b.get('turns', '미기록')]
        lines.append('| ' + ' | '.join(map(esc, values)) + ' |')
    lines += ['', '## 평가 작업 상태', '',
              '성공·부분 평가·사용 불가·실패·의존 실패·대기는 서로 겹치지 않는 작업 수입니다. 부분 생성 대화와 부분 평가는 다른 개념입니다.',
              '부분 평가는 유효 항목만 집계하고, 사용 불가는 응답은 처리됐지만 사용할 수 있는 추적 판단이 없는 경우입니다.', '',
              '| 배치 | 성공 | 부분 평가 | 사용 불가 | 실패 | 의존 실패 | 대기·미평가 |',
              '|---|---:|---:|---:|---:|---:|---:|']
    for b in manifest['batches']:
        c = counts[b['id']]
        lines.append('| ' + esc(b['id']) + ' | ' + ' | '.join(str(c[k]) for k in ('success', 'partial', 'unusable', 'failed', 'blocked', 'pending')) + ' |')
    lines += ['', '## 그래프', '',
              f'- `{AXIS_DIR}/`: 같은 평가축에서 여러 조합 비교.',
              f'- `{COMBO_DIR}/`: 같은 조합의 여러 평가축을 한 이미지에서 비교.',
              ('- 같은 조합의 여러 배치는 한 그림 안에서 배치별로 구분합니다.' if area in ('scope','scope_strict') else
               '- 동일 조합의 배치가 여러 개면 배치별로 별도 그림을 저장하며 합쳐 평균 내지 않습니다.'),
              '- 두 그래프는 동일 집계값을 사용합니다. 평가 불가(N/A)는 0점이 아닙니다.',
              '- 측정 목적·척도·가설 지지 방향과 한계는 평가해석안내.md를 참조하세요.',
              '- 세부 입력·프로필·원본 경로와 설정은 manifest.json, 평가 결과는 report.md와 대화별 JSON에 보존됩니다.']
    if area == 6 or (area == 'area_final' and config.get('final_mode') == 'pairwise'):
        lines = [line for line in lines if not line.startswith('- 공통 구간은')]
        lines[lines.index('## 그래프'):] = ['## 페어 비교 결과','',
            'report.md와 summary.csv에서 전체·조합별 차원을 비교합니다. pair_details.csv에는 순서별 원 판정과 근거가 있습니다.',
            'figures_조합별에는 전체 및 조합별 양순서 판정 분포를 저장합니다.']
    target = Path(run) / '평가대상.md'
    temp = target.with_suffix('.md.tmp')
    temp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    temp.replace(target)
