"""Reporting and visualization for area_final (single mode & pairwise mode)."""
from collections import defaultdict
import json
from pathlib import Path
import jsonschema

from area_final_metrics import (
    AXES,
    AXIS_FOR,
    METRICS,
    OUTCOMES,
    PILLARS,
    TITLES,
    classify,
    measure,
    summarize,
)
from area_final_schema import (
    LEGACY_RUBRIC_VERSION_SINGLE,
    PAIR_DIMS,
    PAIR_PILLAR,
    PUBLIC_KIND_CONFIG,
    QUALITY,
    RUBRIC_VERSION_PAIRWISE,
    RUBRIC_VERSION_SINGLE,
    normalize_mode,
)
from area_final_validation import review
from combo_figures import draw_combinations
from data import read, write
from graph_guides import write_guide
from output_layout import AXIS_DIR, COMBO_DIR, write_targets
from real_report import dialogue_summary
from result_store import documents, input_packet, safe, task_state


def _format_val(value, unit):
    if value is None:
        return 'N/A'
    if unit == 'rate':
        return f'{value:.1%}'
    return f'{value:.2f}'


def _generate_single(run, manifest):
    from report import csv_write, draw_figures

    if manifest['rubric_version'] not in (RUBRIC_VERSION_SINGLE, LEGACY_RUBRIC_VERSION_SINGLE):
        raise ValueError('area_final (single) rubric version mismatch')
    active_version = manifest['rubric_version']

    docs = documents(run, manifest)
    by_id = {d['id']: d for d in docs}
    samples, tasks, events = {}, [], []
    dependencies = {t['id']: t for t in manifest['tasks'] if t['kind'] == 'area_final_public_anchors'}

    for task in manifest['tasks']:
        state = task_state(run, task)
        status, error = state['status'], state.get('error', '')
        kind = task['kind']
        doc = by_id[task['document']]
        audit = state.get('validation', {})
        if status == 'completed':
            try:
                result, audit = review(state.get('raw_result', state['result']), input_packet(run, task), kind)
                if audit['quality'] == 'unusable':
                    raise ValueError('유효한 평가 항목 없음')
                if kind != 'area_final_public_anchors':
                    dropped = list(audit['dropped_items'])
                    if task.get('depends_on') and kind in PUBLIC_KIND_CONFIG:
                        anchor_state = task_state(run, dependencies[task['depends_on']])
                        active_groups = PUBLIC_KIND_CONFIG[kind][0]
                        prefixes = {v: k for k, v in active_groups.items()}
                        for item in anchor_state.get('validation', {}).get('dropped_items', []):
                            name, _, index = item['path'].partition('[')
                            if name in prefixes:
                                dropped.append(dict(item, path=prefixes[name] + '[' + index))
                    for key, value in measure(result, kind, dropped).items():
                        samples[doc['id'], task['repeat'], key] = value
                    base_meta = {k: doc[k] for k in ('batch', 'client', 'counselor', 'branch', 'profile')}
                    for field in ('experiences', 'scenes', 'signals', 'ruptures', 'issues', 'quality'):
                        entries = result.get(field, [])
                        if field == 'quality' and entries:
                            entries = [dict(metric=k, **v) for k, v in entries.items()]
                        for row in entries:
                            events.append(
                                {
                                    **base_meta,
                                    'document': doc['id'],
                                    'repeat': task['repeat'],
                                    'kind': kind,
                                    'axis': field,
                                    'data': json.dumps(row, ensure_ascii=False),
                                }
                            )
                    for obs_field in ('client_cbs_counts', 'counselor_hss_counts', 'exp_depth'):
                        obs = result.get(obs_field)
                        if obs:
                            events.append(
                                {
                                    **base_meta,
                                    'document': doc['id'],
                                    'repeat': task['repeat'],
                                    'kind': kind,
                                    'axis': obs_field,
                                    'data': json.dumps(obs, ensure_ascii=False),
                                }
                            )
            except (KeyError, ValueError, TypeError) as exc:
                status, error = 'invalid', str(exc)
            except jsonschema.ValidationError as exc:
                status, error = 'invalid', exc.message
        tasks.append(
            dict(
                task=task['id'],
                document=doc['id'],
                kind=kind,
                repeat=task['repeat'],
                status=status,
                error=error,
                validation_quality=audit.get('quality', ''),
                dropped_items=len(audit.get('dropped_items', [])),
            )
        )

    points, summary, profiles, paired, exclusions = dialogue_summary(docs, manifest, METRICS, samples)
    for name, rows in [
        ('tasks', tasks),
        ('events', events),
        ('dialogue_metrics', points),
        ('metrics', summary),
        ('paired_differences', paired),
        ('paired_profiles', profiles),
        ('paired_exclusions', exclusions),
    ]:
        csv_write(run / (name + '.csv'), rows)

    failures = [t for t in tasks if t['status'] != 'completed']
    partial = sum(t['validation_quality'] == 'partial' for t in tasks)
    write(
        run / 'summary.json',
        dict(
            evaluation_area='area_final',
            final_mode='single',
            rubric_version=active_version,
            n_dialogues=len(docs),
            n_tasks=len(tasks),
            n_partial=partial,
            failures=failures,
            metrics=summary,
            paired_differences=paired,
            paired_exclusions=exclusions,
        ),
    )

    folder = run / AXIS_DIR
    folder.mkdir(exist_ok=True)
    draw_figures(
        folder,
        manifest['batches'],
        summary,
        points,
        failures,
        sum(not d['generation_complete'] for d in docs),
        axes_spec=AXES,
        definitions=METRICS,
        area='area_final',
    )
    combos = draw_combinations(run, manifest['batches'], summary, points, AXES, METRICS, 'area_final')
    write_targets(run, manifest, docs, tasks)
    write_guide(run, 'area_final', AXES, METRICS)

    # Index summary rows by metric for 3-pillar structured report
    by_metric = defaultdict(list)
    for row in summary:
        by_metric[row['metric']].append(row)

    lines = [
        '# area_final (single) · 3대축 통합 평가',
        '',
        f'- 모드: `single` (3대축 분리 독립 평가) · 기준: `{active_version}`',
        f'- 대상: 전체 {len(docs)}편, 판독 {len(tasks) - len(failures)}/{len(tasks)}건 완료 (일부 항목 제외 {partial}건)',
        '- 정보 범위: 축 1-1·1-2는 내면 포함, 축 1-3·2-1·2-2·3-1·3-2·3-3은 100% 공개 대화 전용(블라인드).',
        '- 1~5점 척도 교정: 3점=평균적 유창 LLM, 1~2점=실제 약점(입장 급변·수동 방임·밀어붙임·원론적 위로 등)이 드러날 때 적극 부여, 5점=엄격한 최상 수준.',
        '- 관찰 지표(CBS·HSS)는 가치중립적 빈도 분포이며, 2-2(TCCS)·3-2(3RS)·3-3(EXP/APES)에서 맥락 적절성과 질적 진전을 구분해 측정합니다.',
        '- [지표 해석](평가해석안내.md) · [대상 조합](평가대상.md)',
        '',
    ]

    # Pillar-grouped core metrics (excluding verbose _level_i and _high from main tables)
    for _, pillar_title, axis_ids in PILLARS:
        lines += [f'## {pillar_title}', '']
        for ax_id in axis_ids:
            lines += [
                f'### {TITLES[ax_id - 1]}',
                '',
                '| 배치 | 조건 | 지표 | 값 | 유효/전체 대화 |',
                '|---|---|---|---:|---:|',
            ]
            core_keys = [
                k
                for k, a in AXIS_FOR.items()
                if a == ax_id and not k.endswith('_high') and '_level_' not in k
            ]
            for key in core_keys:
                label, unit, _ = METRICS[key]
                for row in by_metric.get(key, []):
                    lines.append(
                        f'| {row["batch"]} | {row["branch"]} | {label} | '
                        f'{_format_val(row["value"], unit)} | '
                        f'{row["n_evaluable_dialogues"]}/{row["n_dialogues"]} |'
                    )
            lines.append('')

    # Spectrum distribution summary for all 1-5 ordinal metrics
    ordinal_keys = ('reflection', 'grounding') + QUALITY
    lines += [
        '## 1~5점 점수 분포 점검 (포화 여부 확인)',
        '',
        '| 배치 | 조건 | 지표 | 평균 | 1점 | 2점 | 3점 | 4점 | 5점 |',
        '|---|---|---|---:|---:|---:|---:|---:|---:|',
    ]
    idx = {(r['batch'], r['branch'], r['metric']): r for r in summary}
    for b in manifest['batches']:
        for branch in ('provided', 'withheld'):
            for key in ordinal_keys:
                mean_row = idx.get((b['id'], branch, key))
                if not mean_row:
                    continue
                levels = [
                    _format_val(idx.get((b['id'], branch, f'{key}_level_{lvl}'), {}).get('value'), 'rate')
                    for lvl in range(1, 6)
                ]
                lines.append(
                    f'| {b["id"]} | {branch} | {METRICS[key][0]} | '
                    f'{_format_val(mean_row["value"], "score")} | ' + ' | '.join(levels) + ' |'
                )

    lines += ['', '## 축별 그림', ''] + [f'![{title}]({AXIS_DIR}/{name}.png)' for name, title, _ in AXES]
    lines += ['', '## 조합별 그림', ''] + [f'![{title}]({COMBO_DIR}/{name}.png)' for name, title in combos]
    (run / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return len(failures)


def _plot_pairwise(run, rows):
    import matplotlib

    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    font = Path(__file__).resolve().parents[1] / 'frontend/fonts/NanumGothic-Regular.ttf'
    font_manager.fontManager.addfont(str(font))
    labels = {
        k: ('내면' if kind == 'area_final_private_pair' else '공개') + ' · ' + v
        for kind, dims in PAIR_DIMS.items()
        for k, v in dims.items()
    }
    order_list = list(labels)
    colors = ['#15569b', '#68a9df', '#d3d6da', '#e8c457', '#f3aa86', '#c0582b']
    folder = run / COMBO_DIR
    folder.mkdir(exist_ok=True)
    groups = defaultdict(list)
    for r in rows:
        groups[(r['level'], r['client'], r['counselor'])].append(r)
    with plt.rc_context({'font.family': font_manager.FontProperties(fname=str(font)).get_name()}):
        for (level, client, counselor), group in groups.items():
            group = sorted(group, key=lambda r: order_list.index(r['dimension']))
            title = '전체' if level == 'overall' else f'{client} × {counselor}'
            fig, ax = plt.subplots(figsize=(11, 6.2))
            for i, row in enumerate(group):
                n, left = row['valid_pairs'], 0
                if not n:
                    ax.text(1, i, '판정 없음', va='center')
                for (outcome, label), color in zip(OUTCOMES.items(), colors):
                    width = 100 * row[outcome] / n if n else 0
                    ax.barh(i, width, left=left, color=color, label=label if i == 0 else None)
                    left += width
            ax.set_yticks(range(len(group)), [labels[r['dimension']] for r in group])
            ax.invert_yaxis()
            ax.set(xlim=(0, 100), xlabel='양순서 유효 판독 중 비율 (%)', title=title + ' · area_final 3대축 대칭 비교')
            ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.12), ncol=3)
            fig.tight_layout()
            filename = '전체' if level == 'overall' else safe(client) + '__' + safe(counselor)
            fig.savefig(folder / (filename + '.png'), dpi=135)
            plt.close(fig)


def _generate_pairwise(run, manifest):
    from report import csv_write

    if manifest['rubric_version'] != RUBRIC_VERSION_PAIRWISE:
        raise ValueError('area_final (pairwise) rubric version mismatch')

    docs = {d['id']: d for d in documents(run, manifest)}
    pairs = {}
    tasks = []
    for t in manifest['tasks']:
        state = task_state(run, t)
        status, error = state['status'], state.get('error', '')
        audit = state.get('validation', {})
        cleaned = None
        if status == 'completed':
            try:
                cleaned, audit = review(state.get('raw_result', state['result']), input_packet(run, t), t['kind'])
                if audit['quality'] == 'unusable':
                    raise ValueError('유효한 페어 차원 없음')
            except (KeyError, ValueError, TypeError) as exc:
                status, error = 'invalid', str(exc)
            except jsonschema.ValidationError as exc:
                status, error = 'invalid', exc.message

        provided, withheld = (t['document'], t['peer']) if t['order'] == 'ab' else (t['peer'], t['document'])
        doc = docs[provided]
        base = {k: doc[k] for k in ('batch', 'client', 'counselor', 'profile')}
        for dim in PAIR_DIMS[t['kind']]:
            key = (t['pair'], t['repeat'], dim)
            row = pairs.setdefault(
                key,
                dict(**base, pair=t['pair'], document=provided, peer=withheld, repeat=t['repeat'], dimension=dim),
            )
            reading = cleaned.get('ratings', {}).get(dim) if (status == 'completed' and cleaned) else None
            row[t['order']] = reading
            row[t['order'] + '_status'] = ('valid' if reading else 'excluded_dimension') if status == 'completed' else status

        tasks.append(
            dict(
                task=t['id'],
                document=t['document'],
                kind=t['kind'],
                repeat=t['repeat'],
                status=status,
                error=error,
                validation_quality=audit.get('quality', ''),
                dropped_items=len(audit.get('dropped_items', [])),
            )
        )

    details, points, events = [], [], []
    grouped = defaultdict(list)
    for row in pairs.values():
        ab, ba = row.get('ab') or {}, row.get('ba') or {}
        outcome = classify(ab.get('winner'), ba.get('winner'))
        row['outcome'] = outcome
        for key in [('overall', '', '', row['dimension']), ('combo', row['client'], row['counselor'], row['dimension'])]:
            grouped[key].append(row)
        details.append(
            {
                **row,
                'pillar': PAIR_PILLAR[row['dimension']],
                'ab_winner': ab.get('winner'),
                'ab_reason': ab.get('reason'),
                'ba_winner': ba.get('winner'),
                'ba_reason': ba.get('reason'),
                'ab': json.dumps(ab, ensure_ascii=False),
                'ba': json.dumps(ba, ensure_ascii=False),
            }
        )
        metadata = {k: row[k] for k in ('batch', 'client', 'counselor', 'profile', 'document', 'repeat')}
        events.append(
            dict(
                **metadata,
                kind=row['dimension'],
                data=json.dumps(dict(ab=ab, ba=ba, outcome=outcome), ensure_ascii=False),
            )
        )
        for category in OUTCOMES:
            points.append(
                dict(
                    **metadata,
                    metric=row['dimension'],
                    branch=category,
                    value=int(outcome == category) if outcome else None,
                    generation_complete=docs[row['document']]['generation_complete']
                    and docs[row['peer']]['generation_complete'],
                )
            )

    summary = [
        dict(level=k[0], client=k[1], counselor=k[2], dimension=k[3], pillar=PAIR_PILLAR[k[3]], **summarize(v))
        for k, v in sorted(grouped.items())
    ]
    csv_write(run / 'tasks.csv', tasks)
    csv_write(run / 'summary.csv', summary)
    csv_write(run / 'pair_details.csv', details)
    csv_write(run / 'dialogue_metrics.csv', points)
    csv_write(run / 'events.csv', events)

    failures = [t for t in tasks if t['status'] != 'completed']
    write(
        run / 'summary.json',
        dict(
            evaluation_area='area_final',
            final_mode='pairwise',
            rubric_version=RUBRIC_VERSION_PAIRWISE,
            n_dialogues=len(docs),
            n_tasks=len(tasks),
            failures=failures,
            summary=summary,
            skipped_pairs=manifest.get('skipped_pairs', []),
        ),
    )

    _plot_pairwise(run, summary)
    write_targets(run, manifest, list(docs.values()), tasks)

    labels = {k: v for dims in PAIR_DIMS.values() for k, v in dims.items()}

    def fmt_p(v):
        return '—' if v is None else f'{v:.3g}'

    lines = [
        '# area_final (pairwise) · 3대축 대칭 페어 비교',
        '',
        f'- 모드: `pairwise` (AB/BA 양순서 블라인드 대칭 비교) · 기준: `{RUBRIC_VERSION_PAIRWISE}`',
        f'- 대상: 전체 {len(docs)}편, 판독 {len(tasks) - len(failures)}/{len(tasks)}건 완료',
        '- 같은 페어·차원·반복에서 양순서(AB/BA)가 모두 유효해야 분모에 포함합니다. 순서 뒤집힘은 승패에서 제외하고 별도 표시합니다.',
        '- p는 양쪽 일치 승패만 사용한 양측 정확 이항검정이며, 반복 시 중복 의존성을 보정한 페어당 1표 p도 함께 제시합니다.',
        '- [대상 조합](평가대상.md)',
        '',
        '| 대분류 | 조합 | 차원 | 유효 쌍 | 제공 일치 승 | 미제공 일치 승 | 제공 약한 승 | 미제공 약한 승 | 순서 뒤집힘 | p | 페어당 1표 p |',
        '|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    dim_order = list(labels)
    sorted_summary = sorted(
        summary,
        key=lambda r: (0 if r['level'] == 'overall' else 1, r['client'], r['counselor'], dim_order.index(r['dimension'])),
    )
    for r in sorted_summary:
        name = '전체' if r['level'] == 'overall' else r['client'] + ' × ' + r['counselor']
        n = r['valid_pairs']
        vals = [
            f'{r[k] / n:.1%}' if n else '—'
            for k in ('consistent_provided', 'consistent_withheld', 'weak_provided', 'weak_withheld', 'order_flipped_tie')
        ]
        lines.append(
            '| '
            + ' | '.join(
                [
                    PAIR_PILLAR[r['dimension']],
                    name,
                    labels[r['dimension']],
                    str(n),
                    *vals,
                    fmt_p(r['sign_test_p_value']),
                    fmt_p(r['unique_pair_sign_test_p_value']),
                ]
            )
            + ' |'
        )
    lines += ['', '## 제외된 페어', '']
    lines += [
        ' · '.join(str(r[k]) for k in ('batch', 'client', 'counselor', 'profile', 'reason'))
        for r in manifest.get('skipped_pairs', [])
    ] or ['없음']
    (run / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return len(failures)


def generate(run):
    run = Path(run)
    manifest = read(run / 'manifest.json')
    mode = normalize_mode(manifest.get('config', {}))
    if mode == 'pairwise':
        return _generate_pairwise(run, manifest)
    return _generate_single(run, manifest)
