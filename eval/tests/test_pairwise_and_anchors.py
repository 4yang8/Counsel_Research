import csv
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import area5
import area6
import explorer
import run
from area5_validation import review
from area6_metrics import classify, summarize
from area6_schema import DIMS, RUBRIC_VERSION
from area6_validation import review as pair_review
from data import read, write
from result_store import initialize, input_packet, save_task, task_state
from test_area5 import anchors, grades, ev


def doc(b):
    turns = [dict(turn=n, client=b[0]+' 내 말', counselor='공개 질문',
                  inner={'private_position':{'actual_wish':'비공개','condition':'누출'},'retrieved_turns':[123]})
             for n in range(1,31)]
    return dict(id=b,branch=b,turns=turns,profile='profileABC',batch='batchDEF',client='clientGHI',
                counselor='counselorJKL',generation_complete=True,fork_turn=1,total_turns=30)


class NewHarnesses(unittest.TestCase):
    def test_fixed_anchor_selection_and_grade_validation(self):
        d = doc('provided')
        tasks = area5.make_tasks([d],3)
        a, = [t for t in tasks if t['kind']=='area5_public_anchors']
        scored = [t for t in tasks if t['kind']=='area5_public']
        self.assertEqual((len(tasks),a['repeat'],{t['depends_on'] for t in scored}),(7,0,{a['id']}))
        cfg = dict(repeats=3,model='mock',effort='high',evaluation_area=5)
        batch = dict(id=d['batch'],client=d['client'],counselor=d['counselor'])
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)
            initialize(path,dict(tasks=tasks,batches=[batch],config=cfg),[d])
            with self.assertRaises(ValueError):
                input_packet(path,scored[0])
            raw = anchors(a['id'])
            raw['problem_anchors'] = [dict(id='P1',antecedent_turn=1,turn=2,category='repeated_push',
                                   quote='공개 질문',evidence=[ev(1,'client'),ev(2,'counselor')])]
            raw['signal_anchors'].append(dict(raw['signal_anchors'][0],id='G3',turn=99))
            clean,audit = review(raw,input_packet(path,a),a['kind'])
            self.assertEqual(audit['quality'],'partial')
            save_task(path,a,dict(status='completed',result=clean,raw_result=raw,validation=audit))
            packets=[input_packet(path,t) for t in scored]
            self.assertTrue(all(p['fixed_anchors']==packets[0]['fixed_anchors'] for p in packets))
            packet = packets[0]
            value = grades(packet['packet_id'])
            value['problems'] = [dict(id='P1',judgment='not_a_problem',reason='한 번 조정함',
                                      evidence=[ev(1,'client'),ev(2,'counselor')])]
            clean, audit = review(value,packet,'area5_public')
            self.assertEqual((audit['quality'],clean['problems']),('complete',[]))
            self.assertEqual(clean['scenes'][0]['kind'],'task_scope')
            value['signals'][0]['id']='G100'
            value['scenes']*=2
            clean,audit = review(value,packet,'area5_public')
            self.assertEqual(audit['quality'],'partial')
            self.assertEqual((len(clean['signals']),len(clean['scenes'])),(1,0))
            self.assertTrue(any(i['path']=='signals[G1]' for i in audit['dropped_items']))

    def test_swap_categories(self):
        pairs = [('A','B','consistent_provided'),('B','A','consistent_withheld'),
                 ('A','tie','weak_provided'),('tie','A','weak_withheld'),
                 ('tie','tie','consistent_tie'),('A','A','order_flipped_tie')]
        for a,b,outcome in pairs:
            self.assertEqual(classify(a,b),outcome)
        self.assertIsNone(classify('A',None))
        rows=[dict(pair=i,outcome=c) for i,(_,_,c) in enumerate(pairs)]
        stats=summarize(rows)
        self.assertAlmostEqual(stats['position_flip_rate'],1/6)
        self.assertEqual(stats['strict_decisive_provided_rate'],.5)
        self.assertEqual(summarize([rows[0]]*5)['sign_test_p_value'],.0625)
        self.assertEqual(summarize([rows[0]]*5)['unique_pair_sign_test_p_value'],1.)
        self.assertIsNone(summarize([])['strict_decisive_provided_rate'])

    def test_blind_packets_judge_report_and_explorer(self):
        import area6_report
        ds=[doc(b) for b in ('provided','withheld')]
        ds += [dict(ds[0],profile='solo',id='solo')]
        tasks,skips=area6.make_tasks(ds,2)
        self.assertEqual((len(tasks),skips[0]['reason']),(8,'missing_branch'))
        cfg=dict(read(run.HERE/'config.json'),repeats=2,retries=0,evaluation_area=6)
        batch={k:ds[0][k] for k in ('client','counselor')}
        m=dict(tasks=tasks,batches=[dict(batch,id=ds[0]['batch'])],config=cfg,rubric_version=RUBRIC_VERSION,
               implementation={},prompts=run.rubric_prompts(cfg),skipped_pairs=skips)
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'run'
            initialize(path,m,ds)
            for t in tasks:
                p=input_packet(path,t)
                self.assertEqual(set(p),{'packet_id','dialogue_a','dialogue_b'})
                raw=json.dumps(p,ensure_ascii=False)
                for forbidden in ['provided','withheld','누출','retrieved_turns','profileABC','batchDEF','clientGHI','counselorJKL']:
                    self.assertNotIn(forbidden,raw)
                self.assertEqual('비공개' in raw,t['kind']=='area6_private_pair')
                self.assertEqual(p['dialogue_a']['turns'][0]['client'][0],'p' if t['order']=='ab' else 'w')
                dims=list(DIMS[t['kind']])
                ballot=dict(winner='A' if t['order']=='ab' else 'B',margin='clear',reason='양쪽의 실제 선택을 비교했다.',
                            evidence_a=[ev(1,'client')],evidence_b=[ev(2,'counselor')])
                response=dict(packet_id=t['id'],ratings={dim:deepcopy(ballot) for dim in dims})
                broken=deepcopy(response)
                broken['ratings'][dims[0]]['evidence_b'][0]['turn']=99
                clean,audit=pair_review(broken,p,t['kind'])
                self.assertEqual((len(clean['ratings']),audit['quality']),(len(dims)-1,'partial'))
                self.assertEqual(pair_review(dict(broken,ratings={}),p,t['kind'])[1]['quality'],'unusable')
                def cli(cmd,**kwargs):
                    self.assertEqual(json.loads(kwargs['input'].split('평가 입력 JSON:\n')[-1]),p)
                    write(Path(cmd[cmd.index('--output-last-message')+1]),response)
                    return type('P',(),dict(returncode=0))()
                with patch('run.subprocess.run',side_effect=cli):
                    self.assertEqual(run.judge(path,t,cfg),'completed')
                    self.assertEqual(run.judge(path,t,cfg),'cached')
                self.assertEqual(task_state(path,t)['result']['packet_id'],t['id'])
            self.assertEqual(area6_report.generate(path),0)
            with (path/'summary.csv').open(encoding='utf-8-sig') as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),18)
            self.assertTrue(all(float(r['strict_provided_win_rate'])==1 for r in rows))
            self.assertIn('solo',(path/'report.md').read_text())
            self.assertEqual(len(list(path.rglob('*.png'))),2)
            self.assertEqual(explorer.catalog(path.parent)[0]['area'],'6')
            self.assertEqual(len(explorer.metadata(path)['metrics']),9)
            pts=explorer.points(path,dict(metric=dims[0]))
            self.assertEqual(sum(r['value'] for r in pts),2)
            detail=explorer.detail(path,pts[0]['document'])
            self.assertEqual((len(detail['events']),len(detail['peer_turns'])),(18,30))
