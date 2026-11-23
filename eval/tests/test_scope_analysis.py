import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_area2 import docs
from scope_analysis import RUBRIC_VERSION, make_tasks, input_packet, validate
from result_store import initialize, save_task
from run import argument_parser, load_config, rubric_prompts, judge
from output_layout import reserve_run
from data import read, write
from report import generate


def ev(n, who):
    return dict(turn=n,channel=who,quote='공개 근거')


def track(kind, who):
    return dict(kind=kind,opening=ev(2,who),initiator=who,early=None,middle=None,late=ev(3,'client'),
                returns=[],ending='deferred',last_evidence=ev(3,'client'),reason='공개 범위에 관한 유보')


class ScopeTests(unittest.TestCase):
    def test_public_input_partial_and_validation(self):
        d=docs()[0]
        d['trailing_counselor']={'turn':4,'counselor':'마지막 질문','private':'SECRET'}
        p=input_packet(d,{'id':'blind'})
        self.assertEqual(set(p),{'turns','packet_id'})
        self.assertNotIn('SECRET',json.dumps(p))
        self.assertNotIn('inner',json.dumps(p))
        self.assertEqual(p['turns'][-1],{'turn':4,'counselor':'마지막 질문'})
        t=track('boundary','client')
        answer=dict(packet_id='blind',scenes=[dict(issue='공유 여부',tracks=[t])],limitations=[])
        validate(answer,p)
        t['late']=ev(4,'client')
        with self.assertRaises(ValueError):validate(answer,p)
        t['late']=None
        t['returns']=[dict(exit=ev(3,'client'),resume=ev(3,'counselor'))]
        with self.assertRaises(ValueError):validate(answer,p)

    def test_public_judge_and_pie_report(self):
        args=argument_parser().parse_args(['--evaluation-area','scope'])
        cfg=load_config(args)
        cfg.update(model='mock',effort='high',repeats=1,retries=0)
        with tempfile.TemporaryDirectory() as td:
            run=reserve_run(td,'scope')
            self.assertTrue(run.name.endswith('_상담scope유형분석'))
            ds=docs()
            tasks=make_tasks(ds,1)
            manifest=dict(config=cfg,rubric_version=RUBRIC_VERSION,prompts=rubric_prompts(cfg),
                          implementation={},tasks=tasks,batches=[dict(id='b',client='Q3x',counselor='P3y')])
            initialize(run,manifest,ds)
            def fake(cmd,**kw):
                p=json.loads(kw['input'].split('평가 입력 JSON:\n')[1])
                self.assertNotIn('scope',p)
                tracks=[track('task_scope','counselor')]
                if p['packet_id']==tasks[0]['id']:
                    tracks.append(track('boundary','client'))
                r=dict(packet_id=p['packet_id'],scenes=[dict(issue='메모의 공유',tracks=tracks)],limitations=[])
                write(Path(cmd[cmd.index('--output-last-message')+1]),r)
                return type('P',(),dict(returncode=0))()
            with patch('run.subprocess.run',side_effect=fake) as calls:
                for t in tasks:self.assertEqual(judge(run,t,cfg),'completed')
                self.assertEqual(judge(run,tasks[0],cfg),'cached')
                self.assertEqual(calls.call_count,2)
            self.assertEqual(generate(run),0)
            m=read(run/'summary.json')['metrics']
            def metric(branch,window,kind,axis,cat):
                return next(r for r in m if (r['branch'],r['window'],r['kind'],r['axis'],r['category'])==(branch,window,kind,axis,cat))
            self.assertEqual(metric('shared','common_once','task_scope','occurrence','yes')['denominator'],1)
            self.assertEqual(metric('provided','post_new','boundary','occurrence','yes')['rate'],1)
            self.assertEqual(metric('provided','post_new','task_scope','occurrence','yes')['rate'],0)
            self.assertEqual(metric('provided','all','task_scope','early','yes')['rate'],0)
            self.assertEqual(metric('provided','all','task_scope','late','yes')['rate'],1)
            self.assertIsNone(metric('provided','all','priority','ending','applied')['rate'])
            def rows(name):
                with (run/name).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
            pair=rows('paired_scenes.csv')[0]
            self.assertEqual(pair['status'],'matched_opening')
            self.assertEqual(pair['provided_shared_stage'],'opening')
            self.assertEqual(pair['provided_new_stages'],'late')
            self.assertEqual(pair['late_comparison'],'same_utterance')
            self.assertEqual(rows('dialogue_metrics.csv')[0]['unique_scenes'],'1')
            from scope_figures import PANELS, filename
            for folder,names in [('figures_조합별',{'Q3x__P3y.png'}),
                                 ('figures_평가축별',{filename(p[3]) for p in PANELS})]:
                paths=list((run/folder).glob('*.png'))
                self.assertEqual({p.name for p in paths},names)
                self.assertTrue(all(p.stat().st_size>1000 for p in paths))
                self.assertTrue(all(p.relative_to(run).as_posix() in (run/'report.md').read_text() for p in paths))
            save_task(run,tasks[0],dict(status='failed',error='failed'))
            save_task(run,tasks[1],dict(status='completed',result=dict(packet_id=tasks[1]['id'],scenes=[],limitations=[])))
            with patch('scope_figures.draw',return_value=[]):self.assertEqual(generate(run),1)
            m=read(run/'summary.json')['metrics']
            self.assertIsNone(metric('provided','all','boundary','occurrence','yes')['rate'])
            self.assertEqual(metric('withheld','all','boundary','occurrence','yes')['rate'],0)
            self.assertEqual(rows('paired_scenes.csv')[0]['status'],'missing_valid_provided')
