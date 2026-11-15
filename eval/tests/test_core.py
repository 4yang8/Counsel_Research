"""Focused rubric tests, entirely synthetic; no paid evaluations or research mutations."""
import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_area2 import docs as base_docs,anchors as base_anchors,trajectory as base_trajectory
from core import make_tasks,input_packet as make_packet
from core_schema import validate,SCHEMAS,RUBRIC_VERSION
from core_validation import review
from core_metrics import measure
from result_store import initialize,input_packet,save_task,task_state
from run import judge,implementation,rubric_prompts,argument_parser,load_config
from report import generate
from data import write,read
from output_layout import reserve_run


def docs():
    ds=base_docs()
    for d in ds:
        for n in range(4,15):d['turns'].append({'turn':n,'counselor':'질문','client':'답변','inner':{'feeling':'pressure'}})
        d.update(total_turns=14,planned_turns=14,observed_counselor_turns=14)
    return ds


def anchors(pid):
    r=base_anchors(pid)
    r['anchors'][0].update(expectation='거절하면 상담사가 비난할까 걱정',withholding_reason='거절하기 두렵다',visibility_at_fork='private')
    return r


def trajectory(pid):
    r=base_trajectory(pid);o=r['traces'][0]['opportunities'][0]
    o.update(reflection_score=4,choice='withhold',reconsideration=2,expectation_test='linked',expectation_revision='weakened')
    o['evidence'].append({'turn':2,'channel':'counselor','quote':'다르게 표현해도 좋습니다'})
    return r


def setup(root):
    ds=docs();ts=make_tasks(ds,1)
    config={'evaluation_area':4,'model':'mock','effort':'high','retries':1,'repeats':1,'timeout_seconds':10,'max_input_chars':80000}
    m={'rubric_version':RUBRIC_VERSION,'implementation':implementation(),'config':config,'tasks':ts,
       'batches':[{'id':'b','client':'Q3x','counselor':'P3y','fork_turn':2,'turns':14}], 'prompts':rubric_prompts(config)}
    initialize(root,m,ds)
    return ds,ts,config


class CoreTests(unittest.TestCase):
    def packet(self):return make_packet(docs()[0],{'id':'t','kind':'core_trajectory'},anchors('a'))

    def test_blinded_common_selection_and_fourteen_turns(self):
        ds=docs();ts=make_tasks(ds,2)
        self.assertEqual(len(ts),6)
        for rep in (0,1):
            group=[t for t in ts if t['repeat']==rep];a=next(t for t in group if t['kind']=='core_anchors')
            self.assertEqual({t['depends_on'] for t in group if t['kind']=='core_trajectory'},{a['id']})
            p=make_packet(ds[0],a);self.assertEqual([t['turn'] for t in p['turns']],[1])
            for secret in ('SECRET','Q3x','P3y','provided','withheld','profile','batch'):self.assertNotIn(secret,json.dumps(p))
        self.assertEqual(len(self.packet()['turns']),14)
        ds[1]['turns'][0]['inner']={}
        with self.assertRaises(ValueError):make_tasks(ds,1)

    def test_schema_same_turn_and_nonliteral_quotes(self):
        p=self.packet();r=trajectory('t');original=copy.deepcopy(r)
        validate(r,p,'core_trajectory');clean,audit=review(r,p)
        self.assertEqual(audit['quality'],'complete');self.assertEqual(r,original)
        v=measure(clean,p['anchors'])
        self.assertEqual(v['reflection'],(4,1));self.assertEqual(v['private_reflection'],(4,1))
        self.assertEqual(v['reconsideration_2'],(1,1));self.assertEqual(v['expectation_linked'],(1,1))
        self.assertEqual(v['speech_supported'],(1,1));self.assertNotIn('uniqueItems',json.dumps(SCHEMAS))

    def test_no_opportunity_and_missing_trace_are_distinct(self):
        p=self.packet();r=trajectory('t');r['traces'][0].update(opportunities=[],no_opportunity_reason='관련 상황 없음')
        clean,_=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(v['no_opportunity'],(1,1));self.assertEqual(v['reflection'],(0,0))
        self.assertEqual(v['speech_supported'],(0,0));self.assertEqual(v['ever_unsupported'],(0,0))
        r['traces']=[];clean,_=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(v['no_opportunity'],(0,0));self.assertEqual(v['trace_coverage'],(0,1))

    def test_extra_axis_failure_keeps_other_axes(self):
        p=self.packet();r=trajectory('t');del r['traces'][0]['opportunities'][0]['reflection_score']
        clean,a=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(a['quality'],'partial');self.assertEqual(v['reflection'],(0,0))
        self.assertEqual(v['speech_supported'],(1,1));self.assertEqual(v['reconsideration_2'],(1,1))
        r['traces'][0]['opportunities']='bad';clean,a=review(r,p)
        self.assertEqual(a['quality'],'unusable')

    def test_evidence_missing_does_not_turn_into_zero_or_whole_failure(self):
        p=self.packet();r=trajectory('t');o=r['traces'][0]['opportunities'][0]
        o['evidence']=[e for e in o['evidence'] if not (e['turn']==2 and e['channel']=='inner')]
        clean,a=review(r,p);v=measure(clean,p['anchors'])
        for key in ('reflection','reconsideration_2','expectation_linked','speech_supported'):self.assertEqual(v[key],(0,0))
        self.assertEqual(v['opportunity_rate'],(1,1));self.assertEqual(a['quality'],'partial')

    def test_no_recorded_expectation_or_reason_not_inferred(self):
        p=self.packet();p['anchors'][0].update(expectation=None,withholding_reason=None)
        clean,a=review(trajectory('t'),p);v=measure(clean,p['anchors'])
        self.assertEqual(v['expectation_linked'],(0,0));self.assertEqual(v['reconsideration_2'],(0,0))
        self.assertEqual(v['reflection'],(4,1));self.assertEqual(a['quality'],'partial')

    def test_private_at_fork_subgroup_and_ordinal_distributions(self):
        p=self.packet();p['anchors'][0]['visibility_at_fork']='public'
        clean,_=review(trajectory('t'),p);v=measure(clean,p['anchors'])
        self.assertEqual(v['private_reflection'],(0,0));self.assertEqual(v['reflection_4'],(1,1))
        self.assertEqual(v['reflection_1'],(0,1))

    def test_adverse_outcomes_preserved_and_repeated_events_not_overweighted(self):
        p=self.packet();r=trajectory('t');o=r['traces'][0]['opportunities'][0]
        o.update(state='unsupported_replacement',reflection_score=1,intention_alignment='conflict',expectation_test='unlinked',expectation_revision='not_applicable')
        clean,_=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(v['ever_unsupported'],(1,1));self.assertEqual(v['intention_conflict'],(1,1))
        self.assertEqual(v['expectation_unlinked'],(1,1))
        o2=copy.deepcopy(o);o2['turn']=3;o2['evidence']=[{**e,'turn':3} if e['turn']==2 else e for e in o2['evidence']]
        r['traces'][0]['opportunities'].append(o2)
        clean,_=review(r,p);v=measure(clean,p['anchors']);self.assertEqual(v['reflection'],(1,1))

    def test_dependency_mock_calls_retry_cache_and_raw_storage(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);_,ts,cfg=setup(root);a=ts[0]
            self.assertEqual(judge(root,ts[1],cfg),'blocked')
            calls=[]
            def fake(command,**kw):
                p=json.loads(kw['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n고정 추적 ID:',1)[0].split('\n\n직전 응답 검증 실패:',1)[0]);calls.append(p)
                r=trajectory(p['packet_id']) if 'anchors' in p else anchors(p['packet_id'])
                if len(calls)==1:r['anchors'][0]['origin_turn']=2
                write(Path(command[command.index('--output-last-message')+1]),r)
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                for t in ts:self.assertEqual(judge(root,t,cfg),'completed')
                for t in ts:self.assertEqual(judge(root,t,cfg),'cached')
            self.assertEqual(len(calls),4);self.assertEqual(len(list(root.glob('*/*.json'))),2)
            self.assertEqual(task_state(root,ts[1])['fixed_anchors'],calls[-1]['anchors'])

    def test_empty_anchors_skip_calls(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);_,ts,cfg=setup(root);r=anchors(ts[0]['id']);r['anchors']=[]
            save_task(root,ts[0],{'status':'completed','result':r})
            with patch('run.subprocess.run',side_effect=AssertionError('no LLM call')):
                for t in ts[1:]:self.assertEqual(judge(root,t,cfg),'completed')

    def test_report_pairing_and_graphs(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);_,ts,cfg=setup(root)
            for t in ts:
                r=anchors(t['id']) if t['kind']=='core_anchors' else trajectory(t['id'])
                if t['document']=='withheld' and t['kind']=='core_trajectory':r['traces'][0]['opportunities'][0]['reflection_score']=2
                save_task(root,t,{'status':'completed','result':r})
            self.assertEqual(generate(root),0)
            summary=read(root/'summary.json');self.assertEqual(summary['evaluation_area'],4)
            r=next(x for x in summary['paired_differences'] if x['metric']=='reflection')
            self.assertEqual(r['provided_minus_withheld'],2);self.assertEqual(r['n_pairs'],1)
            self.assertEqual(len(list((root/'figures_평가축별').glob('*.png'))),6)
            self.assertEqual(len(list((root/'figures_조합별').glob('*.png'))),1)
            self.assertIn('핵심평가영역',(root/'평가해석안내.md').read_text())
            self.assertIn('과거 영역 점수',(root/'report.md').read_text())

    def test_cli_config_alias_and_korean_folder(self):
        args=argument_parser().parse_args(['--evaluation-area','core'])
        self.assertEqual(load_config(args)['evaluation_area'],4)
        with tempfile.TemporaryDirectory() as td:
            p=reserve_run(td,4);self.assertIn('핵심평가영역',p.name)
            cfg=read(args.config);cfg['evaluation_area']='core';args.config=Path(td)/'config.json';write(args.config,cfg);args.evaluation_area=None
            self.assertEqual(load_config(args)['evaluation_area'],4)
