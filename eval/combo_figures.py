"""Alternate view of the existing summary: one dashboard per batch/version pair."""
from pathlib import Path
from output_layout import area_label
import re
import textwrap

from output_layout import COMBO_DIR


def draw_combinations(run, batches, summary, points, axes_spec, metrics, area, suffix=""):
    from graph_guides import add_guide,guide_index
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import Patch
    font = Path(__file__).resolve().parent.parent / 'frontend/fonts/NanumGothic-Regular.ttf'
    font_manager.fontManager.addfont(str(font))
    plt.rcParams['font.family'] = font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams['axes.unicode_minus'] = False
    folder = Path(run) / COMBO_DIR
    folder.mkdir(exist_ok=True)
    panels = [(guide_index(name)+1, title, key) for name, title, keys in axes_spec for key in keys]
    index = {(s['batch'], s['branch'], s['metric']): s for s in summary}
    colors = ('#2878B5', '#E07A35')
    names = []
    for batch in batches:
        nrows = (len(panels) + 2) // 3
        fig, axs = plt.subplots(nrows, 3, figsize=(18, 3.8 * nrows + 1), squeeze=False)
        for ax, (group, _, metric) in zip(axs.flat, panels):
            label, unit = metrics[metric][:2]
            factor = 100 if unit == 'rate' else 1
            values = [p['value'] for p in points if p['metric'] == metric and p['value'] is not None]
            values += [s['value'] for s in summary if s['metric'] == metric and s['value'] is not None]
            # Same metric has the same scale in every combo dashboard.
            top = 118 if unit == 'rate' else 5.9 if unit == 'score' else 2.4 if unit == 'score2' else max(values + [1]) * 1.25
            for i, branch in enumerate(('provided', 'withheld')):
                row = index[batch['id'], branch, metric]
                value = row['value']
                if value is not None:
                    ax.bar(i, value * factor, width=.55, color=colors[i], alpha=.8)
                    ps = [p['value'] * factor for p in points if p['batch'] == batch['id'] and p['branch'] == branch and p['metric'] == metric and p['value'] is not None]
                    xs = [i + (j - (len(ps) - 1) / 2) * .16 / max(len(ps), 1) for j in range(len(ps))]
                    ax.scatter(xs, ps, s=14, color=colors[i], edgecolors='white', linewidths=.5, zorder=3)
                number = 'N/A' if value is None else f'{value * factor:.1f}' + ('%' if unit == 'rate' else '')
                ax.text(i, (0 if value is None else value * factor) + top * .025, number, ha='center', fontsize=10)
            ax.set_xticks([0, 1], [f'{name}\nn={index[batch["id"], branch, metric]["n_evaluable_dialogues"]}/{index[batch["id"], branch, metric]["n_dialogues"]}'
                                   for name, branch in zip(('내면 제공', '내면 미제공'), ('provided', 'withheld'))])
            ax.set_xlim(-.65, 1.65)
            ax.set_ylim(0, top)
            ax.set_title(f'평가축 {group} · ' + '\n'.join(textwrap.wrap(label, 25)), fontsize=11, pad=10)
            ax.set_ylabel({'rate': '대화별 비율의 평균 (%)', 'count': '대화별 값의 평균 (횟수·연속 턴)' if area==3 else '대화당 평균 횟수·경험 수', 'score': '대화별 평균 점수 (1~5)', 'score2': '대화별 연결 수준 평균 (0~2)', 'turns': '평균 턴 간격'}[unit], fontsize=9)
            if unit == 'score': ax.set_yticks(range(1, 6))
            if unit == 'score2': ax.set_yticks(range(3))
            ax.grid(axis='y', alpha=.2)
        for ax in list(axs.flat)[len(panels):]: ax.set_visible(False)
        bottom=add_guide(fig,area,[guide_index(name) for name,_,_ in axes_spec], '막대: 대화별 평균 | 점: 개별 대화 | n: 지표별 유효/전체 대화')
        height=fig.get_size_inches()[1]
        fig.suptitle(f'{area_label(area)} · 조합별 평가\n{batch["client"]} × {batch["counselor"]} · 배치 {batch["id"]}{suffix}', fontsize=16, y=1-.15/height)
        fig.legend(handles=[Patch(color=c, label=l) for c, l in zip(colors, ('내면 제공', '내면 미제공'))], loc='upper center', bbox_to_anchor=(.5, 1-.8/height), ncol=2)
        fig.tight_layout(rect=(0, bottom, 1, 1-1.25/height), h_pad=2.5, w_pad=2.5)
        safe = lambda s: re.sub(r'[^A-Za-z0-9_가-힣-]', '_', str(s))
        name = '조합_' + '__'.join(safe(batch[k]) for k in ('client', 'counselor', 'id')) + suffix
        fig.savefig(folder / (name + '.png'), dpi=140)
        fig.savefig(folder / (name + '.svg'))
        plt.close(fig)
        names.append((name, f'{batch["client"]} × {batch["counselor"]} · {batch["id"]}'))
    return names
