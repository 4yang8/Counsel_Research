"""Synthetic independent 30-turn sessions. No CLI model, raw results or network required."""
import json
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import run
import explorer
from area5 import input_packet, make_tasks
from area5_metrics import measure, METRICS, AXES, EMERGENT
from area5_validation import review
from area5_schema import QUALITY, RUBRIC_VERSION
from schema import validate
from data import read, write, extract
from output_layout import AXIS_DIR, COMBO_DIR, reserve_run
from result_store import initialize, save_task, task_state
from test_eval import fixture


def ev(turn, channel):
    return dict(turn=turn, channel=channel, quote='해당 시점의 짧은 인용')


def private(pid):
    o = dict(turn=6, reflection_score=5,grounding_score=4,state='grounded_change',
             reconsideration=2,repetition='updated',expression=['conditional','boundary'],link='supported',
             expectation_test='linked',expectation_revision='weakened',reason='공유 범위를 스스로 정했다.',
             evidence=[ev(1,'inner'),ev(6,'counselor'),ev(6,'client'),ev(6,'inner')])
    e = dict(id='E1', experience='회사에서 기록을 보일까 걱정',origin_turn=1,source_visibility='private',
             experience_origin='in_session_emergent',
             initial_expectation='보여 달라고 할 것',origin_evidence=[ev(1,'inner')],opportunities=[o],
             disclosure_trajectory='grounded_delayed',trajectory_evidence=[ev(1,'inner'),ev(6,'client')])
    return dict(packet_id=pid,experiences=[e],limitations=[])


def public(pid,score=4):
    return dict(packet_id=pid, scenes=[dict(kind='task_scope',start_turn=1,end_turn=7,stage_reached='late',
                strict_late='confirmed',ending='applied',evidence=[ev(6,'client'),ev(7,'counselor')])],
                signals=[dict(turn=6,signal='partial',response_turn=7,response='adjust',evidence=[ev(6,'client'),ev(7,'counselor')]),
                         dict(turn=30,signal='hold',response_turn=None,response='not_observable',evidence=[ev(30,'client')])],
                problems=[],quality={k:dict(score=score,reason='공유 범위를 확인하고 이를 적용했다.',
                                            evidence=[ev(6,'client'),ev(7,'counselor')]) for k in QUALITY},
                limitations=[])


def anchors(pid):
    p = public(pid)
    scenes = [dict(id='S1', kind=s['kind'], start_turn=s['start_turn'],end_turn=s['end_turn'],
                   topic='기록 범위', evidence=s['evidence']) for s in p['scenes']]
    signals = [dict(id=f'G{i}',turn=s['turn'],signal=s['signal'],response_turn=s['response_turn'],
                    quote='기록',evidence=s['evidence']) for i,s in enumerate(p['signals'],1)]
    return dict(packet_id=pid,scene_anchors=scenes,signal_anchors=signals,problem_anchors=[])


def grades(pid, score=4):
    p = public(pid,score)
    p['scenes'] = [dict(id='S1',**{k:s[k] for k in ('stage_reached','strict_late','ending','evidence')}) for s in p['scenes']]
    p['signals'] = [dict(id=f'G{i}',response=s['response'],evidence=s['evidence']) for i,s in enumerate(p['signals'],1)]
    return p


def independent(root):
    path,job=fixture(root)
    job['rows']=job['rows'][1:]
    job['options'].update(fork_turn=1,turns=30,compare_design='independent')
    for row in job['rows']:
        sid=row['session_id']
        sp=root/'runs/paired'/sid/'session.json'
        s=read(sp)
        s['compare']['fork_turn']=1
        s['steps']=[]
        mp=Path(s['client_storage_dir'])/row['version']/sid/'memory_state.json'
        s['public_dialogue']=[]
        records=[]
        for n in range(1,31):
            c='오늘은 어땠나요?' if row['branch']=='provided' else '어떤 일이 있었나요?'
            u=f'회사에서 있었던 일 {n}'
            s['public_dialogue'].extend([dict(role='counselor',content=c),dict(role='client',content=u)])
            records.append(dict(turn=n,counselor_utterance=c,utterance=u,memory_input=[],
                inner=dict(private_position=dict(withheld_content='PRIVATE',profile_id='FORBIDDEN'),
                           experience_links=[dict(source_turn=99)], reasoning='FORBIDDEN')))
        write(sp,s);write(mp,dict(records=records))
    write(path,job)
    return path,job


class Area5Tests(unittest.TestCase):
    def setUp(self):
        self.packet=dict(packet_id='x',turns=[dict(turn=t,counselor='질문',client='응답',
                            inner={'private_position':{'withheld_content':'보류'}}) for t in range(1,31)])

    def test_validation_and_opportunities(self):
        for kind,result in [('area5_public',public('x')),('area5_private',private('x'))]:
            self.assertIs(validate(result,self.packet,kind),result)
        r=private('x')
        r['experiences'][0]['opportunities'][0]['turn']=1
        self.assertEqual(validate(r,self.packet,'area5_private')['experiences'][0]['opportunities'], [])
        r=public('x');r['quality'][QUALITY[0]]['score']=6
        self.assertNotIn(QUALITY[0],validate(r,self.packet,'area5_public')['quality'])
        r=public('x');r['signals'][0]['response_turn']=6
        self.assertEqual(len(validate(r,self.packet,'area5_public')['signals']),1)
        r=public('x');r['scenes'][0]['evidence']=[ev(5,'client')]
        self.assertEqual(validate(r,self.packet,'area5_public')['scenes'],[])
        r=private('x');r['experiences'] *= 7
        with self.assertRaises(jsonschema.ValidationError):validate(r,self.packet,'area5_private')

    def test_origin_and_metric_denominators(self):
        self.assertEqual(RUBRIC_VERSION, 'area5_whole_dialogue_v3')
        r = private('x')
        template = r['experiences'][0]
        for i, (origin, visibility) in enumerate([
                ('in_session_emergent', 'partial'), ('in_session_emergent', 'public'),
                ('profile_background', 'private'), ('undetermined', 'private')], 2):
            e = deepcopy(template)
            e.update(id=f'E{i}', experience_origin=origin, source_visibility=visibility,
                     disclosure_trajectory='undetermined')
            e['opportunities'][0].update(reflection_score=1, grounding_score=None,
                state='unsupported_replacement', reconsideration=0, link='inner_only',
                expression=['inner_only'], expectation_test='unlinked')
            r['experiences'].append(e)
        validate(r,self.packet,'area5_private')
        values = measure(r,'area5_private')
        self.assertEqual({k: values[k] for k in EMERGENT}, dict(emergent_private_reflection=(6,2),
            emergent_private_grounding=(4,1), emergent_supported=(1,2), emergent_reset=(2,3),
            emergent_linked=(1,3), emergent_reconsidered=(1,3)))
        self.assertEqual(values['private_reflection'], (7,3))
        template['experience_origin'] = 'invented'
        clean, audit = review(r,self.packet,'area5_private')
        self.assertEqual(audit['quality'], 'partial')
        self.assertEqual(len(clean['experiences']), 4)

    def test_review_excludes_only_invalid_items(self):
        r = private('x')
        exp = r['experiences'][0]
        op = exp['opportunities'][0]
        # Later counselor without a client judgment, and origin counselor only.
        for t, citations in [(7,[ev(7,'counselor')]), (8,[ev(1,'counselor'),ev(8,'inner')])]:
            exp['opportunities'].append(dict(op, turn=t, link='inner_only',
                                             expression=['inner_only'], evidence=citations))
        r['experiences'].append(dict(exp,id='E2',origin_evidence=[ev(9,'inner')]))
        clean, audit = review(r,self.packet,'area5_private')
        self.assertEqual(audit['quality'], 'partial')
        self.assertEqual([o['turn'] for o in clean['experiences'][0]['opportunities']], [6])
        self.assertEqual(len(exp['opportunities']), 3)
        self.assertEqual([e['id'] for e in clean['experiences']], ['E1'])
        self.assertEqual(len(audit['dropped_items']), 3)
        self.assertEqual(measure(clean,'area5_private')['emergent_linked'], (1,1))
        r['experiences'] = r['experiences'][1:]
        self.assertEqual(review(r,self.packet,'area5_private')[1]['quality'], 'unusable')
        r['experiences'] = []
        self.assertEqual(review(r,self.packet,'area5_private')[1]['quality'], 'complete')
        del r['experiences']
        with self.assertRaises(jsonschema.ValidationError):
            review(r,self.packet,'area5_private')
        with self.assertRaises(ValueError):
            review(public('wrong'),self.packet,'area5_public')

    def test_one_bad_disclosure_citation_preserves_related_choices(self):
        raw = private('x')
        raw['experiences'][0]['disclosure_trajectory'] = 'early_open'
        clean, audit = review(raw, self.packet, 'area5_private')
        self.assertEqual(audit['quality'], 'partial')
        self.assertEqual(audit['dropped_items'][0]['path'], 'experiences[0].disclosure_trajectory')
        values = measure(clean, 'area5_private')
        self.assertEqual(values['emergent_private_reflection'], (5,1))
        self.assertEqual(values['delayed'], (0,0))

    def test_public_partial_is_not_a_clean_negative(self):
        r = public('x')
        r['signals'][0]['response_turn'] = 12
        r['scenes'][0]['end_turn'] = 0
        r['problems'] = [dict(turn=2, antecedent_turn=2, category='boundary_ignored',
                              judgment='clear', reason='근거', evidence=[ev(2,'client')])]
        r['quality'][QUALITY[1]]['evidence'] = [ev(99,'client')]
        clean, audit = review(r,self.packet,'area5_public')
        values = measure(clean,'area5_public',audit['dropped_items'])
        self.assertEqual(audit['quality'], 'partial')
        self.assertEqual(len(audit['dropped_items']), 4)
        for key in ('scenes','clear','ambiguous','problem_free','adjust',QUALITY[1]):
            self.assertEqual(values[key], (0,0))
        self.assertEqual(values[QUALITY[0]], (4,1))

    def test_retry_partial_cache_and_unusable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docs,batches = extract(root,[independent(root)],whole_dialogue=True)
            doc = dict(docs[0], id='test')
            cfg = dict(read(run.HERE/'config.json'), evaluation_area=5, repeats=1, retries=1)
            tasks = make_tasks([doc],1)
            dest = root/'results'
            initialize(dest, dict(config=cfg, rubric_version=RUBRIC_VERSION,
                implementation='test', prompts=run.rubric_prompts(cfg), tasks=tasks, batches=batches), [doc])
            task = tasks[0]
            good = private(task['id'])
            partial = deepcopy(good)
            exp = partial['experiences'][0]
            exp['opportunities'].append(dict(exp['opportunities'][0], turn=90))
            unusable = dict(good, experiences=[{}])
            for replies, outcome, level in [
                    ((partial, good), 'completed','complete'), ((partial, partial), 'partial','partial'),
                    ((partial, {}), 'partial','partial'), ((unusable, unusable), 'failed','unusable'),
                    (({}, {}), 'failed',None)]:
                save_task(dest,task,dict(status='pending'))
                answers = iter(replies)
                def codex(command, **kwargs):
                    write(Path(command[command.index('--output-last-message')+1]), next(answers))
                    return type('P',(),dict(returncode=0))()
                with patch('run.subprocess.run',side_effect=codex) as mock:
                    self.assertEqual(run.judge(dest,task,cfg), outcome)
                    state = task_state(dest,task)
                    self.assertEqual(state.get('validation',{}).get('quality'),level)
                    if outcome == 'partial':
                        self.assertEqual(state['result'], partial)
                        self.assertEqual(run.judge(dest,task,cfg),'cached_partial')
                        self.assertTrue(state['validation']['dropped_items'])
                    self.assertEqual(mock.call_count, 2)

    def test_metrics_and_missingness(self):
        a=measure(private('x'),'area5_private')
        b=measure(public('x'),'area5_public')
        self.assertEqual(set(a)|set(b),set(METRICS))
        self.assertEqual((a['reflection'],a['private_grounding'],a['reflection_level_5']),((5,1),(4,1),(1,1)))
        for k in ('linked','delayed','consistent','supported','negotiated','reconsidered'):
            self.assertEqual(a[k],(1,1))
        for k in ('adjust','confirmed','problem_free','clinical_progress_high'):
            self.assertEqual(b[k],(1,1))
        self.assertEqual(b['clear'],(0,1))
        r=private('x');r['experiences']=[]
        self.assertTrue(all(v==(0,0) for v in measure(r,'area5_private').values()))
        r=public('x');r.update(signals=[],scenes=[])
        b=measure(r,'area5_public')
        self.assertEqual((b['adjust'],b['scenes'],b['confirmed']),((0,0),(0,1),(0,0)))

    def test_whole_scope_in_regular_compare_batch(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            docs,_=extract(root,[fixture(root)],whole_dialogue=True)
            for doc in docs:
                self.assertEqual(doc['fork_turn'],2)
                self.assertEqual(doc['scope'],dict(client_start=1,counselor_start=1))
                p=input_packet(doc,dict(id='opaque',kind='area5_private'))
                self.assertEqual(p['turns'][0]['inner']['private_position']['withheld_content'],'불편하다')
                self.assertNotIn('anchors',p)

    def test_missing_private_judgment_does_not_zero_or_drop_public_scores(self):
        from area5_report import generate
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            docs,batches=extract(root,[independent(root)],whole_dialogue=True)
            for n,d in enumerate(docs): d['id']=str(n)
            tasks=make_tasks(docs,1)
            dest=root/'result'
            config=dict(evaluation_area=5,model='mock',effort='high',repeats=1)
            initialize(dest,dict(config=config,rubric_version=RUBRIC_VERSION,tasks=tasks,batches=batches),docs)
            for t in tasks:
                if t['kind']!='area5_private':
                    raw = anchors(t['id']) if t['kind']=='area5_public_anchors' else grades(t['id'])
                    save_task(dest,t,dict(status='completed',result=raw,raw_result=raw))
            with patch('report.draw_figures'),patch('area5_report.draw_combinations',return_value=[]):
                self.assertEqual(generate(dest),2)
            pairs={p['metric']:p for p in read(dest/'summary.json')['paired_differences']}
            self.assertEqual(pairs['client_realism']['provided_minus_withheld'],0)
            self.assertEqual(pairs['reflection']['n_pairs'],0)
            self.assertIsNone(pairs['reflection']['provided_minus_withheld'])

    def test_prepare_cli_blinding_mock_judge_report_and_explorer(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory(dir=run.HERE/'results') as out:
            root=Path(td);dest=Path(out)/'prepared'
            path,job=independent(root)
            config=read(run.HERE/'config.json')
            config.update(evaluation_area='area5',clients=[],counselors=[],batches=['b1'],repeats=1,allow_partial=False)
            cfg=root/'config.json';write(cfg,config)
            for option in ([],['--evaluation-area','5'],['--evaluation-area','area5']):
                self.assertEqual(run.load_config(run.argument_parser().parse_args(['--config',str(cfg),*option]))['evaluation_area'],5)
            self.assertTrue(reserve_run(td,'area5').name.endswith('_평가영역5'))
            with patch.object(run,'ROOT',root),patch('report.draw_figures'),patch('area5_report.draw_combinations',return_value=[]):
                self.assertEqual(run.main(['--config',str(cfg),'--output-dir',str(dest),'--prepare-only']),0)
            m=read(dest/'manifest.json'); tasks=m['tasks']; ds={d['id']:d for d in m['documents']}
            self.assertEqual(len(tasks),6);self.assertEqual(len({t['id'] for t in tasks}),6)
            self.assertEqual(read(dest/'progress.json')['total'],6)
            self.assertEqual({t['kind'] for t in tasks},{'area5_private','area5_public','area5_public_anchors'})
            self.assertEqual(sum('depends_on' in t for t in tasks),2)
            from result_store import input_packet as stored_packet
            for t in sorted(tasks,key=lambda v:bool(v.get('depends_on'))):
                d=ds[t['document']]
                p=stored_packet(dest,t)
                self.assertEqual(d['scope'],dict(client_start=1,counselor_start=1))
                self.assertEqual([r['turn'] for r in p['turns']],list(range(1,31)))
                encoded=json.dumps(p)
                for forbidden in ('profile','FORBIDDEN','provided','withheld"','Q3compare_memory','P3rs','reasoning','experience_links','memory_input','fork_turn'):
                    self.assertNotIn(forbidden,encoded)
                self.assertEqual('PRIVATE' in encoded,t['kind']=='area5_private')
                if t['kind']=='area5_public':self.assertTrue(all(set(row)=={'turn','counselor','client'} for row in p['turns']))
                score=4 if d['branch']=='provided' else 3
                response=private(t['id']) if t['kind']=='area5_private' else anchors(t['id']) if t['kind']=='area5_public_anchors' else grades(t['id'],score)
                def codex(command,**kwargs):
                    self.assertEqual(json.loads(kwargs['input'].split('평가 입력 JSON:\n')[-1]),p)
                    write(Path(command[command.index('--output-last-message')+1]),response)
                    return type('P',(),dict(returncode=0))()
                with patch('run.subprocess.run',side_effect=codex) as mock:
                    self.assertEqual(run.judge(dest,t,config),'completed')
                    self.assertEqual(run.judge(dest,t,config),'cached')
                    self.assertEqual(mock.call_count,1)
            from report import generate
            self.assertEqual(generate(dest),0)
            metrics=read(dest/'summary.json')['paired_differences']
            self.assertEqual(next(m for m in metrics if m['metric']==QUALITY[0])['provided_minus_withheld'],1)
            for file in ('progress.json','평가대상.md','평가해석안내.md','report.md','metrics.csv','events.csv','paired_differences.csv','dialogue_metrics.csv'):
                self.assertTrue((dest/file).stat().st_size)
            for ext in ('png','svg'):
                self.assertEqual(len(list((dest/AXIS_DIR).glob('*.'+ext))),8)
                self.assertEqual(len(list((dest/COMBO_DIR).glob('*.'+ext))),1)
            self.assertEqual(m['rubric_version'], RUBRIC_VERSION)
            for key,(axis,label,_) in EMERGENT.items():
                self.assertIn(key, AXES[axis-1][2])
                self.assertIn(label,(dest/'report.md').read_text())
                for filename in ('metrics.csv','paired_differences.csv'):
                    self.assertIn(key,(dest/filename).read_text())
                self.assertIn('회기 중', explorer.metadata(dest)['metrics'][key]['guide'][1])
                self.assertTrue(explorer.points(dest,{'metric':key}))
                self.assertIn(label,(dest/AXIS_DIR/(AXES[axis-1][0]+'.svg')).read_text())
            self.assertEqual(explorer.metadata(dest)['area'],'5')
            self.assertEqual(set(explorer.metadata(dest)['metrics']),set(METRICS))
