import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data import read, write
from explorer import metadata, points
from report import generate
from result_store import initialize
from run import argument_parser, judge, load_config, rubric_prompts, rubric_version
from scope_analysis import validate
from test_area2 import docs
from test_real import answer
from test_scope_analysis import ev, track
from real import make_tasks as public_tasks, input_packet
from real_schema import review
from real_strict_metrics import measure


def scope_answer(packet, branch):
    t = track('task_scope','counselor')
    if branch == 'provided':
        t['strict_late'] = dict(status='confirmed', first=ev(2,'counselor'), second=ev(3,'client'),reason='조율한 범위를 거절했다.')
    else:
        t.update(late=None, strict_late=None)
    return dict(packet_id=packet['packet_id'],scenes=[dict(issue='공유 범위',tracks=[t])],limitations=[])


class StrictAreaTests(unittest.TestCase):
    def test_confirmed_needs_two_ordered_speakers(self):
        packet = {'packet_id':'test','turns':docs()[0]['turns']}
        result = scope_answer(packet, 'provided')
        validate(result,packet,'scope_strict')
        result['scenes'][0]['tracks'][0]['strict_late']['first'] = ev(2,'client')
        with self.assertRaises(ValueError):
            validate(result,packet,'scope_strict')

    def test_missing_subtype_preserves_base_score(self):
        packet = input_packet(docs()[0], {'id':'blind'})
        result = answer(packet)
        for row in result['counselor_uptake']:
            row['followthrough'] = None
        clean, audit = review(result, packet, 'real_strict')
        value = measure(clean)
        self.assertEqual(audit['quality'], 'partial')
        self.assertTrue(clean['counselor_uptake'][0]['_valid'])
        self.assertEqual(value['followthrough_coverage'], (0,1))
        self.assertEqual(value['followthrough_adjust'], (0,0))

    def test_judge_report_and_explorer(self):
        for area in ('real_strict','scope_strict'):
            with self.subTest(area=area), tempfile.TemporaryDirectory() as td:
                run = Path(td)
                cfg=load_config(argument_parser().parse_args(['--evaluation-area',area]))
                cfg.update(model='mock',repeats=1,retries=0)
                ds=docs()
                tasks=public_tasks(ds,1,area)
                branches={t['id']:d['branch'] for t,d in zip(tasks,ds)}
                manifest=dict(config=cfg,rubric_version=rubric_version(cfg),prompts=rubric_prompts(cfg),
                              implementation={},tasks=tasks,batches=[dict(id='b',client='Q3x',counselor='P3y')])
                initialize(run,manifest,ds)
                def fake(cmd,**kw):
                    packet=json.loads(kw['input'].split('평가 입력 JSON:\n')[1])
                    self.assertNotIn('inner',json.dumps(packet))
                    branch=branches[packet['packet_id']]
                    if area=='scope_strict':
                        result=scope_answer(packet,branch)
                    else:
                        result=answer(packet)
                        for row in result['counselor_uptake']:
                            row['followthrough']=('adjust' if branch=='provided' else 'clarify') if row['score']==2 else None
                    write(Path(cmd[cmd.index('--output-last-message')+1]),result)
                    return type('Process',(),{'returncode':0})()
                with patch('run.subprocess.run',side_effect=fake):
                    for task in tasks:
                        self.assertEqual(judge(run,task,cfg),'completed')
                self.assertEqual(generate(run),0)
                self.assertEqual(read(run/'summary.json')['evaluation_area'],area)
                self.assertEqual(metadata(run)['area'],area)
                if area=='scope_strict':
                    query=dict(kind='task_scope',axis='strict_late',category='confirmed',window='all')
                    expected={'provided':1,'withheld':None}
                    self.assertTrue((run/'figures_평가축별/후반_장면의_구체적_연결.png').is_file())
                else:
                    query=dict(metric='followthrough_adjust')
                    expected={'provided':1,'withheld':0}
                    self.assertTrue((run/'figures_평가축별/08_구체적_확인과_진행_조정.png').is_file())
                self.assertEqual({r['branch']:r['value'] for r in points(run,query)},expected)
