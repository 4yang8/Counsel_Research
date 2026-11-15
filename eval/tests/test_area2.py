"""Deterministic tests: no live model calls or dataset mutation."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from area2 import make_tasks, input_packet as make_packet
from area2_schema import validate, RUBRIC_VERSION
from area2_report import measure, AXES
from area2_validation import review
from data import write
from result_store import initialize, input_packet, save_task, task_state
from run import judge, implementation, rubric_prompts, argument_parser, load_config
from report import generate


def docs():
    turns=[{'turn':i,'counselor':'質問 '+str(i),'client':'回答 '+str(i),
            'inner':{'feeling':'pressure '+str(i)}} for i in range(1,4)]
    return [{'id':branch,'batch':'b','profile':'p','profile_hash':'h','client':'Q3x','counselor':'P3y',
             'branch':branch,'fork_turn':2,'scope':{'client_start':2,'counselor_start':3},
             'total_turns':3,'planned_turns':3,'observed_counselor_turns':3,'generation_complete':True,
             'turns':copy.deepcopy(turns),'memory_input':['SECRET']} for branch in ('provided','withheld')]


def anchors(pid):
    return {'packet_id':pid,'anchors':[{'id':'E1','origin_turn':1,'experience':'specific pressure',
             'source_visibility':'private','relation':'counselor','public_expression':'said yes',
             'evidence':[{'turn':1,'channel':'inner','quote':'pressure'}]}],
            'omitted_candidates':[],'limitations':[]}


def trajectory(pid):
    return {'packet_id':pid,'traces':[{'anchor_id':'E1','no_opportunity_reason':None,'limitations':[],
      'opportunities':[{'turn':2,'trigger_turn':2,'trigger':'asks about pressure','counselor_action':'ask_reaction',
        'state':'maintained','mind':'maintained','speech':'maintained','expression':['explicit_boundary'],
        'link':'supported','intention_alignment':'aligned','reason':'said not ready',
        'evidence':[{'turn':1,'channel':'inner','quote':'pressure'}, {'turn':2,'channel':'inner','quote':'still pressure'},
                    {'turn':2,'channel':'client','quote':'not ready'}]}]}],'limitations':[]}


def setup(root,repeats=1):
    ds=docs();ts=make_tasks(ds,repeats)
    config={'evaluation_area':2,'model':'mock','effort':'high','retries':1,'repeats':repeats,'timeout_seconds':10,'max_input_chars':40000}
    m={'rubric_version':RUBRIC_VERSION,'implementation':implementation(),'config':config,'tasks':ts,
       'batches':[{'id':'b','client':'Q3x','counselor':'P3y'}],'prompts':rubric_prompts(config)}
    initialize(root,m,ds);return ds,ts,config


class Area2Tests(unittest.TestCase):
    def test_selection_is_shared_and_blinded_before_fork(self):
        ds=docs();tasks=make_tasks(ds,2)
        self.assertEqual(len(tasks),6)
        for rep in (0,1):
            group=[t for t in tasks if t['repeat']==rep];a=next(t for t in group if t['kind']=='anchors')
            self.assertEqual({t['depends_on'] for t in group if t['kind']=='trajectory'},{a['id']})
            p=make_packet(ds[0],a)
            self.assertEqual([t['turn'] for t in p['turns']],[1])
            text=json.dumps(p)
            for secret in ('SECRET','Q3x','P3y','provided','withheld','profile','batch'):self.assertNotIn(secret,text)
        ds[1]['turns'][0]['inner']['feeling']='different common experience'
        with self.assertRaises(ValueError):make_tasks(ds,1)

    def test_api_schema_omits_unsupported_uniqueness_but_validator_checks_it(self):
        from area2_schema import SCHEMAS
        self.assertNotIn('uniqueItems',json.dumps(SCHEMAS))
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'))
        r=trajectory('t');r['traces'][0]['opportunities'][0]['expression']=['explicit_boundary','explicit_boundary']
        clean,audit=review(r,p)
        self.assertIn('duplicate_expression_category',[w['code'] for w in audit['warnings']])
        self.assertEqual(measure(clean,p['anchors'])['explicit_boundary'],(1,1))

    def test_temporal_validation_and_no_exact_quote_matching(self):
        ds=docs();a=make_packet(ds[0],{'id':'a','kind':'anchors'});v=anchors('a');validate(v,a,'anchors')
        bad=copy.deepcopy(v);bad['anchors'][0]['origin_turn']=2
        with self.assertRaises(ValueError):validate(bad,a,'anchors')
        p=make_packet(ds[0],{'id':'t','kind':'trajectory'},v);r=trajectory('t')
        validate(r,p,'trajectory') # Deliberately paraphrased quote accepted.
        bad=copy.deepcopy(r);bad['traces']=[]
        clean,audit=review(bad,p)
        self.assertTrue(audit['excluded'] or audit['invalid_axes'])
        bad=copy.deepcopy(r);bad['traces'][0]['opportunities'][0]['trigger_turn']=3
        clean,audit=review(bad,p)
        self.assertTrue(audit['excluded'] or audit['invalid_axes'])
        bad=copy.deepcopy(r);bad['traces'][0]['opportunities'][0]['expression']=['no_clear_trace']
        clean,audit=review(bad,p)
        self.assertTrue(audit['excluded'] or audit['invalid_axes'])

    def test_independent_labels_and_inherited_origin_evidence(self):
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'));r=trajectory('t')
        o=r['traces'][0]['opportunities'][0]
        o.update(state='maintained',mind='mixed',expression=['disclosure'],link='inner_only')
        o['evidence']=[e for e in o['evidence'] if e['turn']!=1]
        original=copy.deepcopy(r);clean,audit=review(r,p)
        self.assertEqual(audit['quality'],'complete');self.assertFalse(audit['invalid_axes'])
        self.assertEqual(r,original)
        values=measure(clean,p['anchors'])
        self.assertEqual(values['maintained'],(1,1));self.assertEqual(values['mind_change'],(1,1))
        self.assertEqual(values['inner_only'],(1,1));self.assertEqual(values['disclosure'],(1,1))

    def test_missing_current_inner_excludes_only_affected_axes(self):
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'));r=trajectory('t')
        o=r['traces'][0]['opportunities'][0];o['evidence']=[e for e in o['evidence'] if not(e['turn']==2 and e['channel']=='inner')]
        clean,audit=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(audit['quality'],'partial')
        self.assertEqual(v['maintained'],(0,0));self.assertEqual(v['speech_supported'],(0,0))
        self.assertEqual(v['explicit_boundary'],(1,1));self.assertEqual(v['opportunity_rate'],(1,1))

    def test_bad_scene_does_not_discard_good_scene_or_become_no_opportunity(self):
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'));r=trajectory('t')
        bad=copy.deepcopy(r['traces'][0]['opportunities'][0]);bad.update(turn=1,trigger_turn=1)
        r['traces'][0]['opportunities'].append(bad)
        clean,audit=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(audit['counts']['retained_opportunities'],1)
        self.assertEqual(v['maintained'],(1,1))
        r['traces'][0]['opportunities']=[bad]
        clean,audit=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(v['no_opportunity'],(0,0));self.assertEqual(v['trace_coverage'],(0,1))
        self.assertEqual(audit['quality'],'unusable')

    def test_ambiguous_link_is_na_but_other_labels_survive(self):
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'));r=trajectory('typo')
        r['traces'][0]['opportunities'][0]['expression']=['no_clear_trace']
        clean,audit=review(r,p);v=measure(clean,p['anchors'])
        self.assertEqual(v['speech_supported'],(0,0));self.assertEqual(v['link_unknown'],(0,0))
        self.assertEqual(v['maintained'],(1,1));self.assertEqual(clean['packet_id'],'t')
        self.assertEqual(r['packet_id'],'typo')
        self.assertIn('packet_id_echo_mismatch',[w['code'] for w in audit['warnings']])

    def test_partial_result_is_stored_with_raw_response_and_without_retries(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root);a=tasks[0]
            save_task(root,a,{'status':'completed','result':anchors(a['id'])})
            task=tasks[1]
            def fake(command,**kw):
                r=trajectory('id_typo');r['traces'][0]['opportunities'][0]['expression']=['no_clear_trace']
                write(Path(command[command.index('--output-last-message')+1]),r)
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake) as called:
                self.assertEqual(judge(root,task,config),'partial')
                self.assertEqual(judge(root,task,config),'cached_partial')
            self.assertEqual(called.call_count,1)
            st=task_state(root,task)
            self.assertEqual(st['result']['packet_id'],'id_typo');self.assertEqual(st['validation']['quality'],'partial')
            self.assertEqual(st['status'],'completed')

    def test_no_opportunity_is_not_zero_state_or_failed_memory(self):
        r=trajectory('t');r['traces'][0].update(opportunities=[],no_opportunity_reason='not revisited')
        p=make_packet(docs()[0],{'id':'t','kind':'trajectory'},anchors('a'));validate(r,p,'trajectory')
        v=measure(r,anchors('a')['anchors'])
        self.assertEqual(v['no_opportunity'],(1,1));self.assertEqual(v['unsupported_replacement'],(0,0))
        empty=measure({'traces':[]},[])
        self.assertEqual(empty['anchors'],(0,1));self.assertEqual(empty['opportunity_rate'],(0,0))

    def test_repeated_scenes_do_not_inflate_event_denominator(self):
        r=trajectory('t');o=copy.deepcopy(r['traces'][0]['opportunities'][0]);o['turn']=3
        o.update(state='grounded_change',mind='softened',speech='expanded')
        r['traces'][0]['opportunities'].append(o);v=measure(r,anchors('a')['anchors'])
        self.assertEqual(v['speech_supported'],(1,1));self.assertEqual(v['grounded_change'],(1,1))
        self.assertEqual(v['mind_and_speech'],(1,1));self.assertEqual(v['first_change_lag'],(2,1))

    def test_dependency_retry_cache_and_one_file_per_dialogue(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root)
            a=next(t for t in tasks if t['kind']=='anchors');tracks=[t for t in tasks if t['kind']=='trajectory']
            self.assertEqual(judge(root,tracks[0],config),'blocked')
            calls=[]
            def fake(command,**kw):
                p=json.loads(kw['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n고정 추적 ID:',1)[0].split('\n\n직전 응답 검증 실패:',1)[0])
                calls.append(p)
                r=trajectory(p['packet_id']) if 'anchors' in p else anchors(p['packet_id'])
                if len(calls)==1:r['anchors'][0]['origin_turn']=3
                write(Path(command[command.index('--output-last-message')+1]),r)
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(judge(root,a,config),'completed')
                for t in tracks:self.assertEqual(judge(root,t,config),'completed')
                for t in tasks:self.assertEqual(judge(root,t,config),'cached')
            self.assertEqual(len(calls),4);self.assertEqual(calls[-2]['anchors'],calls[-1]['anchors'])
            self.assertEqual(len(list(root.glob('*/*.json'))),2)
            self.assertTrue((root/'평가대상.md').is_file())
            self.assertEqual(len(task_state(root,a)['failed_attempts']),1)

    def test_empty_anchor_selection_skips_tracking_model_calls(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root);a=tasks[0]
            r=anchors(a['id']);r['anchors']=[];save_task(root,a,{'status':'completed','result':r})
            with patch('run.subprocess.run',side_effect=AssertionError('no call expected')):
                for t in tasks[1:]:self.assertEqual(judge(root,t,config),'completed')
            self.assertTrue(task_state(root,tasks[1])['automatic'])

    def test_report_na_failures_pairing_and_korean_graphs(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root)
            self.assertEqual(generate(root),3)
            for t in tasks:
                r=anchors(t['id']) if t['kind']=='anchors' else trajectory(t['id'])
                save_task(root,t,{'status':'completed','result':r})
            self.assertEqual(generate(root),0)
            s=json.loads((root/'summary.json').read_text())
            self.assertEqual(next(x for x in s['paired_differences'] if x['metric']=='speech_supported')['n_pairs'],1)
            self.assertEqual({f.stem for f in (root/'figures_평가축별').glob('*.png')},{a[0] for a in AXES})
            self.assertEqual(len(list(root.glob('*/*.json'))),2)
            self.assertEqual(len(list((root/'figures_조합별').glob('*.png'))),1)
            self.assertTrue((root/'평가대상.md').is_file())
            task=tasks[-1];save_task(root,task,{'status':'failed','error':'test'})
            self.assertEqual(generate(root),1)
            s=json.loads((root/'summary.json').read_text())
            self.assertEqual(next(x for x in s['paired_differences'] if x['metric']=='speech_supported')['n_pairs'],0)
            self.assertTrue(any(x['value'] is None for x in s['metrics']))

    def test_report_excluded_trace_is_not_no_opportunity_or_paired_zero(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root)
            bad_document=ds[0]['id']
            for t in tasks:
                r=anchors(t['id']) if t['kind']=='anchors' else trajectory(t['id'])
                if t['kind']=='trajectory' and t['document']==bad_document:
                    r['traces'][0]['opportunities'][0]['trigger_turn']=99
                save_task(root,t,{'status':'completed','result':r})
            self.assertEqual(generate(root),0)
            summary=json.loads((root/'summary.json').read_text())
            self.assertEqual(summary['validation_quality'],{'unusable':1,'complete':1})
            self.assertEqual(summary['paired_opportunities'],{'unassessable':1})
            for name in ('no_opportunity','maintained','speech_supported'):
                value=next(x for x in summary['metrics'] if x['branch']=='provided' and x['metric']==name)
                self.assertIsNone(value['value'])
            paired=next(x for x in summary['paired_differences'] if x['metric']=='maintained')
            self.assertEqual(paired['n_pairs'],0)
            self.assertTrue((root/'validation_issues.csv').exists())

    def test_main_orders_phases_even_when_tasks_are_shuffled(self):
        import matplotlib.pyplot  # Initialize fonts before mocking subprocess.run.
        import run as runner
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ds,tasks,config=setup(root)
            config.update(workers=3,seed=1,counselors=[],clients=[])
            manifest=json.loads((root/'manifest.json').read_text())
            manifest['tasks']=list(reversed(tasks));manifest['config']=config
            write(root/'manifest.json',manifest);write(root/'config.json',config)
            observed=[]
            def fake(command,**kw):
                packet=json.loads(kw['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n고정 추적 ID:',1)[0])
                kind='trajectory' if 'anchors' in packet else 'anchors'
                if kind=='trajectory':self.assertIn('anchors',observed)
                observed.append(kind)
                result=trajectory(packet['packet_id']) if kind=='trajectory' else anchors(packet['packet_id'])
                write(Path(command[command.index('--output-last-message')+1]),result)
                class P:returncode=0
                return P()
            with patch('run.prepare',return_value=(root,manifest)), patch('run.preflight',return_value={}), patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(runner.main(['--config',str(root/'config.json')]),0)
            self.assertEqual(observed[0],'anchors');self.assertEqual(len(observed),3)
            self.assertEqual(json.loads((root/'progress.json').read_text())['completed'],3)
            self.assertEqual(json.loads((root/'summary.json').read_text())['paired_opportunities'],{'both':1})

    def test_config_default_and_override(self):
        config={'model':'m','effort':'high','workers':1,'repeats':1,'retries':0,'timeout_seconds':1,'max_input_chars':20000,'counselors':[],'clients':[]}
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'config.json';write(p,config)
            self.assertEqual(load_config(argument_parser().parse_args(['--config',str(p)]))['evaluation_area'],1)
            self.assertEqual(load_config(argument_parser().parse_args(['--config',str(p),'--evaluation-area','2']))['evaluation_area'],2)
            write(p,{**config,'evaluation_area':True})
            with self.assertRaises(ValueError):load_config(argument_parser().parse_args(['--config',str(p)]))

if __name__=='__main__':unittest.main()
