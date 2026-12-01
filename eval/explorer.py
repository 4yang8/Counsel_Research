"""Read-only browser for exported evaluation reports. Never starts an evaluation."""
import argparse
import csv
import importlib
import json
import math
from collections import defaultdict
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from graph_guides import GUIDES, guide_index
from scope_analysis import TYPES, STAGES
from scope_report import AXES as SCOPE_AXES, STRICT_AXES as STRICT_SCOPE_AXES

HERE = Path(__file__).resolve().parent
csv.field_size_limit(32 * 1024 * 1024)
FIELDS = ('document', 'batch', 'client', 'counselor', 'profile', 'branch', 'generation_complete')
MODULES = {'1': 'report', '2': 'area2_report', '3': 'area3_metrics',
           '5': 'area5_metrics', '4': 'core_metrics', 'real': 'real_metrics', 'real_strict':'real_strict_metrics',
           'area_final_single': 'area_final_metrics'}
AREAS = {'area_final_single': 'area_final · 3대축 통합 (single)', 'area_final_pairwise': 'area_final · 3대축 페어 비교 (pairwise)',
         '6':'평가영역 6 · 대칭 페어 비교', '1': '평가영역 1', '2': '평가영역 2', '3': '평가영역 3', '4': '핵심평가영역', '5': '평가영역 5 · 전체 대화 8축',
         'real': 'real · 공개 대화', 'scope': '상담 scope 유형분석', 'real_strict':'real_strict · 상담사 확인과 조정', 'scope_strict':'scope_strict · 후반 연결'}
WINDOWS = {'all': '전체 대화', 'shared_origin': '공통에서 열린 장면', 'post_new': '분기 후 열린 장면',
           'common_once': '공통에서 열린 장면 · 중복 제거'}


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def number(s):
    if s in ('', None):
        return None
    n = float(s)
    return n if math.isfinite(n) else None


def area_of(run):
    if (run / 'report.md').is_file():
        with (run / 'report.md').open(encoding='utf-8') as report:
            title = report.readline()
            if title.startswith('# area_final (single) '):
                return 'area_final_single'
            if title.startswith('# area_final (pairwise) '):
                return 'area_final_pairwise'
            if title.startswith('# 평가영역6 '):
                return '6'
            if title.startswith('# 평가영역5 '):
                return '5'
    for file, area in [('paired_scenes.csv', 'scope'), ('paired_exclusions.csv', 'real'),
                       ('durations.csv', '3'), ('paired_opportunities.csv', '2')]:
        if (run / file).is_file():
            if area in ('scope','real') and (run / 'report.md').is_file():
                with (run / 'report.md').open(encoding='utf-8') as report:
                    if report.readline().startswith('# '+area+'_strict '):
                        return area+'_strict'
            if area == '2':
                with (run / 'report.md').open(encoding='utf-8') as report:
                    if '핵심' in report.readline():
                        return '4'
            return area
    return '1'


def catalog(root):
    if not root.is_dir():
        return []
    return [dict(id=p.name, area=area_of(p)) for p in sorted(root.iterdir(), reverse=True)
            if p.is_dir() and not p.is_symlink() and (p / 'report.md').is_file()
            and (p / 'dialogue_metrics.csv').is_file() and (p / 'dialogue_metrics.csv').stat().st_size > 4]


@lru_cache(maxsize=2)
def dialogue_rows(run):
    return list(rows(run / 'dialogue_metrics.csv'))


def metadata(run):
    area = area_of(run)
    if area in ('scope','scope_strict'):
        spec = STRICT_SCOPE_AXES if area=='scope_strict' else SCOPE_AXES
        return dict(area=area, kinds=TYPES, windows=WINDOWS,
                    axes={k:dict(label=label, categories=cats) for k,(label,cats) in spec.items()})
    if area in ('6', 'area_final_pairwise'):
        from area6_metrics import OUTCOMES
        if area == 'area_final_pairwise':
            from area_final_schema import PAIR_DIMS as DIMS, PAIR_PILLAR
            metrics = {dim:dict(label=label,unit='rate',axis=PAIR_PILLAR[dim],
                                guide=['같은 두 대화의 순서를 바꾼 뒤 양쪽 판정을 합칩니다.',
                                       '유효한 양순서 판독 쌍 중 해당 결과의 비율입니다.',
                                       '제공 일치 승이 미제공 일치 승보다 자주 관찰되는지, 순서 뒤집힘은 얼마나 많은지 함께 보세요.'])
                       for _,dims in DIMS.items() for dim,label in dims.items()}
        else:
            from area6_schema import DIMS
            metrics = {dim:dict(label=label,unit='rate',axis='공개 대화' if kind=='area6_public_pair' else '내면 포함',
                                guide=['같은 두 대화의 순서를 바꾼 뒤 양쪽 판정을 합칩니다.',
                                       '유효한 양순서 판독 쌍 중 해당 결과의 비율입니다.',
                                       '제공 일치 승이 미제공 일치 승보다 자주 관찰되는지, 순서 뒤집힘은 얼마나 많은지 함께 보세요.'])
                       for kind,dims in DIMS.items() for dim,label in dims.items()}
        return dict(area=area,metrics=metrics,outcomes=OUTCOMES)
    mod = importlib.import_module(MODULES[area])
    axes = {}
    guide_key = 'area_final' if area == 'area_final_single' else (int(area) if area.isdigit() else area)
    for filename, title, keys in mod.AXES:
        guide = GUIDES[guide_key][guide_index(filename)]
        for key in keys:
            axes[key] = (title, guide)
    if area in ('5', 'area_final_single'):
        for key, index in mod.AXIS_FOR.items():
            guide = mod.GUIDES[index-1]
            if key in mod.EMERGENT:
                guide = (guide[0], mod.EMERGENT_DENOMINATORS[key], guide[2])
            axes[key] = (mod.TITLES[index-1], guide)
    saved = {r['metric']:r.get('units') for r in rows(run / 'metrics.csv')}
    available = {r['metric'] for r in dialogue_rows(run)}
    metrics = {}
    for key in dict.fromkeys([*axes, *mod.METRICS, *sorted(available)]):
        if key in available:
            label, unit = mod.METRICS.get(key, (key, saved.get(key) or 'value'))[:2]
            axis, guide = axes.get(key, ('추가 지표', []))
            metrics[key] = dict(label=label, unit=saved.get(key) or unit, axis=axis, guide=guide)
    return dict(area=area, metrics=metrics)


@lru_cache(maxsize=2)
def events(run):
    index = defaultdict(list)
    if (run / 'events.csv').exists():
        for r in rows(run / 'events.csv'):
            for k in ('track', 'data', 'anchor', 'trace'):
                if r.get(k):
                    r[k] = json.loads(r[k])
            index[r['document']].append(r)
    trait_file = run / 'trait_ratings.csv'
    if trait_file.is_file():
        for r in rows(trait_file):
            data = {k:v for k,v in r.items() if k not in FIELDS and k != 'repeat'}
            data['evidence'] = json.loads(data.get('evidence') or '[]')
            index[r['document']].append(dict(kind='선택된 내담자 특성', repeat=r['repeat'], data=data))
    return index


def category(t, axis):
    if axis == 'strict_late':
        return t[axis]['status'] if t[axis] else None
    if axis in STAGES:
        return 'yes' if t[axis] else 'no'
    if axis == 'return':
        return 'yes' if t['returns'] else 'no'
    return t[axis]


def scope_points(run, q):
    kind, window = q['kind'], q['window']
    axis, cat = q['axis'], q['category']
    spec = STRICT_SCOPE_AXES if axis=='strict_late' and area_of(run)=='scope_strict' else SCOPE_AXES
    if axis not in spec or kind not in TYPES or window not in WINDOWS or cat not in spec[axis][1]:
        raise ValueError('상담 유형·구간·범주를 확인하세요.')
    common = window == 'common_once'
    if common and axis not in ('occurrence','frequency','initiator'):
        raise ValueError('공통 중복 제거는 등장·횟수·개시 주체에 적용합니다.')
    selected = [r for r in dialogue_rows(run) if r['window'] == ('shared_origin' if common else window)]
    if common:
        unique = {}
        for r in selected:
            key = (r['batch'],r['profile'],r['repeat'])
            if key not in unique or r['branch'] == 'provided':
                unique[key] = r
        selected = unique.values()
    result = []
    for r in selected:
        count = int(r[kind])
        if axis == 'occurrence':
            num, den = int((count > 0) == (cat == 'yes')), 1
        elif axis == 'frequency':
            num, den = int(('zero','one','two','many')[min(3,count)] == cat), 1
        else:
            tracks = [e['track'] for e in events(run)[r['document']] if e['repeat'] == r['repeat']
                      and e['kind'] == kind and (window == 'all' or (e['origin'] == 'post') == (window == 'post_new'))]
            if axis == 'strict_late': tracks = [t for t in tracks if t['late']]
            den = len(tracks)
            num = sum(category(t, axis) == cat for t in tracks)
        result.append({**{k:r.get(k) for k in FIELDS}, 'branch':'shared' if common else r['branch'],
                       'repeat':r['repeat'], 'n':num, 'd':den, 'value':num/den if den else None})
    return result


def points(run, q):
    if area_of(run) in ('scope','scope_strict'):
        return scope_points(run, q)
    return [{**{k:r.get(k) for k in FIELDS}, **({'repeat':r['repeat']} if 'repeat' in r else {}), 'value':number(r['value']),
             'n':number(r.get('numerator')), 'd':number(r.get('denominator'))}
            for r in dialogue_rows(run) if r['metric'] == q['metric']]


@lru_cache(maxsize=2)
def public_transcripts(run):
    # Keep only public text after reading the frozen inputs, including legacy runs.
    old = run / 'normalized.json'
    if old.is_file():
        docs = json.loads(old.read_text())
    else:
        docs = json.loads((run / 'manifest.json').read_text())['documents']
    transcripts = {}
    for doc in docs:
        turns = [*doc['turns']]
        if doc.get('trailing_counselor'):
            turns.append(doc['trailing_counselor'])
        transcripts[doc['id']] = [dict((k,t[k]) for k in ('turn','counselor','client') if k in t) for t in turns]
    return transcripts


def matching_document(run, source, document):
    identity = ('batch', 'client', 'counselor', 'profile', 'branch')
    original = next((r for r in dialogue_rows(source) if r['document'] == document), None)
    if original is None:
        raise ValueError('선택한 대화가 없습니다.')
    # A pair result's primary document is always the provided dialogue.
    from area6_metrics import OUTCOMES
    def key(row):
        return tuple('provided' if k=='branch' and row[k] in OUTCOMES else row[k] for k in identity)
    source_key = key(original)
    candidates = {r['document'] for r in dialogue_rows(run) if key(r)==source_key}
    if not candidates:
        return None
    turns = public_transcripts(source)[document]
    matches = [d for d in candidates if public_transcripts(run)[d] == turns]
    return matches[0] if len(matches) == 1 else None


def detail(run, document):
    turns = public_transcripts(run)[document]
    judgments = events(run).get(document, [])
    extra = {}
    if area_of(run) in ('6', 'area_final_pairwise'):
        peer = next((r['peer'] for r in rows(run/'pair_details.csv') if r['document']==document),None)
        if peer:
            extra['peer_turns'] = public_transcripts(run)[peer]
    return dict(**extra, turns=turns, events=[{k:v for k,v in r.items() if k not in FIELDS} for r in judgments])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        query = {k:v[-1] for k,v in parse_qs(url.query).items()}
        try:
            if url.path in ('/', '/app.js', '/style.css'):
                name = {'/':'index.html', '/app.js':'app.js','/style.css':'style.css'}[url.path]
                content = (HERE / 'explorer_ui' / name).read_bytes()
                mime = {'index.html':'text/html','app.js':'text/javascript','style.css':'text/css'}[name]
            else:
                runs = catalog(self.server.root)
                if url.path == '/api/runs':
                    data = dict(runs=runs, areas=AREAS)
                else:
                    if query.get('run') not in {r['id'] for r in runs}:
                        return self.send_error(404)
                    run = self.server.root / query['run']
                    if url.path == '/api/meta':
                        data = metadata(run)
                    elif url.path == '/api/points':
                        data = points(run, query)
                    elif url.path == '/api/detail':
                        document = query['document']
                        if query.get('source'):
                            if query['source'] not in {r['id'] for r in runs}:
                                return self.send_error(404)
                            document = matching_document(run, self.server.root/query['source'], document)
                        data = detail(run, document) if document else {'unmatched': True}
                    else:
                        return self.send_error(404)
                content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
                mime = 'application/json'
        except (ValueError, KeyError, OSError, IndexError) as exc:
            return self.send_error(400, 'Cannot read selection', explain=str(exc))
        self.send_response(200)
        self.send_header('Content-Type', mime+'; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(content)


def main():
    p = argparse.ArgumentParser(description='저장된 상담 평가 결과 탐색')
    p.add_argument('--results', type=Path, default=HERE/'results')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8892)
    args = p.parse_args()
    with ThreadingHTTPServer((args.host,args.port), Handler) as server:
        server.root = args.results.resolve()
        print(f'평가 결과 탐색  http://{args.host}:{server.server_port}  ({server.root})', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
