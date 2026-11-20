"""Synthetic real-area checks; no live model, data mutation or network."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_area2 import docs
from real import make_tasks, input_packet as make_packet, AXIS_KEYS
from real_schema import SCHEMAS, RUBRIC_VERSION, validate, review
from real_metrics import measure, AXES
from result_store import initialize, input_packet, save_task, task_state
from run import judge, implementation, rubric_prompts, argument_parser, load_config
from report import generate
from data import read, write
from output_layout import reserve_run


def answer(packet):
    out=dict(packet_id=packet['packet_id'],problems=[],problems_scan_complete=True,limitations=[])
    for axis in AXIS_KEYS:
        out[axis]=[]
        for n in packet['required_turns'][axis]:
            counselor=axis=='counselor_uptake'
            following=any(t['turn']==n+1 and 'counselor' in t for t in packet['turns'])
            row=dict(turn=n,status='scored',score=2,antecedent_turn=n if counselor else n-1,
                     response_turn=n+1 if counselor and following else None if counselor else n,
                     reason='구체적 반응 연결',alternative='다른 해석을 특정하기 어려움',
                     evidence=[dict(turn=n,channel='client',quote='실제 인용과 조금 달라도 허용')])
            if counselor:
                if following:row['evidence'].append(dict(turn=n+1,channel='counselor',quote='응답을 조정함'))
                else:row.update(status='not_observable',score=None)
            else:row['evidence'].append(dict(turn=n-1,channel='client',quote='이전 입장'))
            out[axis].append(row)
    return out


def setup(root,repeats=1):
    ds=docs();ts=make_tasks(ds,repeats)
    config=dict(evaluation_area='real',model='mock',effort='high',retries=1,repeats=repeats,timeout_seconds=10,max_input_chars=90000)
    m=dict(rubric_version=RUBRIC_VERSION,implementation=implementation(),config=config,tasks=ts,
           batches=[dict(id='b',client='Q3x',counselor='P3y',fork_turn=2,turns=3)],prompts=rubric_prompts(config))
    initialize(root,m,ds);return ds,ts,config


class RealTests(unittest.TestCase):
    def packet(self):return make_packet(docs()[0],dict(id='t'))

    def test_strict_public_allowlist_and_task_count(self):
        ds=docs();ds[0]['turns'][0]['new_private_field']='SECRET';ds[0]['turns'][0]['traits']='SECRET'
        p=make_packet(ds[0],dict(id='t'))
        for secret in ('SECRET','Q3x','P3y','provided','withheld','profile','inner','traits','pressure'):
            self.assertNotIn(secret,json.dumps(p))
        self.assertEqual(len(make_tasks(ds,2)),4)
        self.assertFalse(any('depends_on' in t for t in make_tasks(ds,1)))
        self.assertEqual(p['required_turns'],dict.fromkeys(AXIS_KEYS,[2,3]))
        self.assertEqual(len(p['turns']),3) # common context kept

    def test_ordinal_and_no_followup_are_not_zero(self):
        p=self.packet();r=answer(p);validate(r,p)
        clean,a=review(r,p);v=measure(clean,p)
        self.assertEqual(a['quality'],'complete')
        self.assertEqual(v['client_context_score'],(4,2))
        self.assertEqual(v['counselor_uptake_score'],(2,1))
        self.assertEqual(v['counselor_uptake_not_observable'],(1,2))
        self.assertEqual(v['problems_clear'],(0,1))
        self.assertEqual(v['problems_rate'],(0,3)) # 2 clients + 1 counselor
        r['client_change'][0].update(status='no_opportunity',score=None,antecedent_turn=None)
        r['client_change'][1].update(status='undetermined',score=None)
        clean,_=review(r,p);v=measure(clean,p)
        self.assertEqual(v['client_change_score'],(0,0))
        self.assertEqual(v['client_change_no_opportunity'],(1,2))
        self.assertEqual(v['client_change_undetermined'],(1,2))

    def test_no_exact_quote_check_and_partial_exclusion(self):
        p=self.packet();r=answer(p);original=copy.deepcopy(r)
        clean,_=review(r,p);self.assertEqual(r,original)
        r['client_context'][0]['evidence'][0]['turn']=99
        r['client_change']=[]
        clean,a=review(r,p);v=measure(clean,p)
        self.assertEqual(a['quality'],'partial')
        self.assertEqual(v['client_context_score'],(2,1))
        self.assertEqual(v['client_context_coverage'],(1,2))
        self.assertEqual(v['client_change_score'],(0,0))
        self.assertEqual(v['client_change_undetermined'],(0,0)) # missing != model uncertainty
        self.assertEqual(v['client_change_coverage'],(0,2))
        self.assertEqual(v['counselor_uptake_score'],(2,1))

    def test_temporal_boundaries_and_future_evidence(self):
        p=self.packet();r=answer(p)
        r['counselor_uptake'][0]['response_turn']=2 # same turn is before client
        r['client_context'][0]['evidence'].append(dict(turn=3,channel='client',quote='future'))
        clean,a=review(r,p)
        self.assertFalse(clean['counselor_uptake'][0]['_valid'])
        self.assertFalse(clean['client_context'][0]['_valid'])
        d=docs()[0];d['trailing_counselor']=dict(turn=4,counselor='추가 확인',secret='SECRET')
        p=make_packet(d,dict(id='t'));clean,a=review(answer(p),p)
        self.assertEqual(measure(clean,p)['counselor_uptake_score'],(4,2))
        self.assertNotIn('SECRET',json.dumps(p))

    def test_problems_are_separate_deduplicated_and_incomplete_is_na(self):
        p=self.packet();r=answer(p)
        problem=dict(turn=3,channel='counselor',category='boundary_ignored',judgment='clear',antecedent_turn=2,
                     reason='경계를 무시',alternative='불명확',evidence=[dict(turn=2,channel='client',quote='거절'),dict(turn=3,channel='counselor',quote='요구')])
        r['problems']=[problem,copy.deepcopy(problem),{**problem,'category':'stance_distortion'}]
        clean,a=review(r,p);v=measure(clean,p)
        self.assertEqual(v['problems_clear'],(2,1));self.assertEqual(v['problems_rate'],(1,3))
        self.assertEqual(len(a['warnings']),1)
        r['problems'][0]['antecedent_turn']=3 # client3 not before counselor3
        clean,a=review(r,p);v=measure(clean,p)
        self.assertEqual(v['problems_clear'][1],0)
        self.assertEqual(v['problems_coverage'],(0,1))
        self.assertTrue(clean['problems']) # valid events still retained

    def test_mock_judge_retry_cache_and_compact_storage(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,ts,cfg=setup(root);calls=[]
            def fake(command,**kwargs):
                p=json.loads(kwargs['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n직전 응답 검증 실패:',1)[0]);calls.append(p)
                r=answer(p)
                if len(calls)==1:r.pop('problems_scan_complete')
                write(Path(command[command.index('--output-last-message')+1]),r)
                return type('P',(),dict(returncode=0))()
            with patch('run.subprocess.run',side_effect=fake):
                for t in ts:self.assertEqual(judge(root,t,cfg),'completed')
                for t in ts:self.assertEqual(judge(root,t,cfg),'cached')
            self.assertEqual(len(calls),3)
            self.assertEqual(len(list(root.glob('*/*.json'))),2)
            self.assertEqual(task_state(root,ts[0])['attempt'],2)
            for p in calls:self.assertNotIn('inner',json.dumps(p))

    def test_report_real_graphs_and_pair_denominators(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,ts,cfg=setup(root)
            for t in ts:
                p=input_packet(root,t);r=answer(p)
                if t['document']=='withheld':
                    for row in r['client_context']:row['score']=1
                save_task(root,t,dict(status='completed',result=r))
            self.assertEqual(generate(root),0)
            summary=read(root/'summary.json');self.assertEqual(summary['evaluation_area'],'real')
            pair=next(r for r in summary['paired_differences'] if r['metric']=='client_context_score')
            self.assertEqual(pair['provided_minus_withheld'],1)
            self.assertEqual(pair['n_pairs'],1)
            self.assertEqual(len(list((root/'figures_평가축별').glob('*.png'))),len(AXES))
            self.assertEqual(len(list((root/'figures_조합별').glob('*.png'))),1)
            self.assertIn('0~2',(root/'평가해석안내.md').read_text())
            # Different observation length cannot be represented as a paired effect.
            m=read(root/'manifest.json');m['documents'][1]['turns'].pop();write(root/'manifest.json',m)
            from result_store import prime_inputs
            prime_inputs(root,m)
            with patch('report.draw_figures'),patch('combo_figures.draw_combinations',return_value=[]):generate(root)
            summary=read(root/'summary.json')
            self.assertTrue(all(r['n_pairs']==0 for r in summary['paired_differences']))
            self.assertEqual(summary['paired_exclusions'][0]['reason'],'different_observation_scope')

    def test_config_and_folder_selection(self):
        args=argument_parser().parse_args(['--evaluation-area','real'])
        self.assertEqual(load_config(args)['evaluation_area'],'real')
        self.assertEqual(set(rubric_prompts(dict(evaluation_area='real'))),{'common','real'})
        with tempfile.TemporaryDirectory() as td:
            p=reserve_run(td,'real');self.assertTrue(p.name.endswith('_real평가영역'))
            cfg=read(args.config);cfg['evaluation_area']=True;args.config=Path(td)/'config.json';args.evaluation_area=None;write(args.config,cfg)
            with self.assertRaises(ValueError):load_config(args)
