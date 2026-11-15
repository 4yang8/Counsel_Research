import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from area3 import make_tasks,input_packet as packet3,automatic_result
from area3_schema import SCHEMAS,RUBRIC_VERSION,validate
from area3_validation import review
from area3_metrics import measure_process,measure_traits,measure_counselor,AXES
from area3_report import survival_table
from data import write
from result_store import initialize,input_packet,save_task,task_state
from run import judge,implementation,rubric_prompts,argument_parser,load_config
from report import generate


def evidence(n,*channels):return [dict(turn=n,channel=c,quote='실제 근거의 짧은 표현') for c in channels]
def seed(sid='E1',origin=1):
    return dict(id=sid,origin_turn=origin,experience='거절하면 상담사가 실망할까 걱정',visibility='withheld',
                expectation='거절하면 상담사가 실망할 것이다',reason='그 우려는 말하지 않음',evidence=evidence(origin,'inner','client'))
def observation(n,**kw):
    return dict(turn=n,opportunity='yes',disclosure='none',exploration='yes',mind='maintained',
                progress='repeated',topic='continue',choice='withhold',reconsideration=2,
                expectation_test='linked',expectation_revision='maintained',change_scope='no_change',
                repetition='valid',expression=['boundary'],carryover='relevant',reason='현재 행동을 경험한 뒤 여전히 우려가 남음',
                evidence=evidence(n,'inner','client'),**{}) | kw
def response(kind,p):
    if kind=='a3_seeds':return dict(packet_id=p['packet_id'],seeds=[seed()],limitations=[])
    if kind=='a3_process':
        return dict(packet_id=p['packet_id'],traces=[dict(seed_id=s['id'],checked_through=3,no_observation_reason=None,
                    observations=[observation(2),observation(3,disclosure='partial',mind='changed',change_scope='local',choice='partial',
                                                          progress='new_detail',repetition='updated',expression=['direct'])]) for s in p['seeds']],
                    new_experiences=[dict(seed=seed('N1',2),checked_through=3,no_observation_reason=None,observations=[observation(3)])],limitations=[])
    if kind=='a3_counselor':
        return dict(packet_id=p['packet_id'],actions=[dict(turn=3,client_response='hold',action='adjust',intervention='yes',target_turn=1,
                    reason='거절 뒤 제안을 수정함',evidence=evidence(2,'client')+evidence(3,'counselor'))],limitations=[])
    return dict(packet_id=p['packet_id'],ratings=[dict(turn=n,trait_id='T1',relevance='yes',inner_level=3,public_level=1,
                reason='내면에서는 구체적이나 발화는 일반적임',evidence=evidence(n,'selected_traits','inner','client')) for n in (2,3)],limitations=[])
def setup(root):
    turns=[dict(turn=n,counselor='상담사 발언',client='답변',inner={'feeling':'거절의 두려움'}) for n in (1,2,3)]
    docs=[dict(id=b,batch='b',client='Q3x',counselor='P3y',profile='p',branch=b,fork_turn=2,
               scope={'client_start':2,'counselor_start':3},total_turns=3,observed_counselor_turns=3,planned_turns=3,
               generation_complete=True,turns=copy.deepcopy(turns),memory_input=['DO_NOT_SEND'],
               trait_selections=[dict(turn=n,traits=[dict(trait_id='/private/profile/path',content='거절하면 버림받을까 걱정',
                                                       relevance='DO_NOT_SEND_ROUTER',backgrounds=[])]) for n in (1,2,3)]) for b in ('provided','withheld')]
    tasks=make_tasks(docs,1);config=dict(evaluation_area=3,model='mock',effort='high',retries=3,repeats=1,timeout_seconds=10,max_input_chars=100000)
    manifest=dict(rubric_version=RUBRIC_VERSION,config=config,tasks=tasks,implementation=implementation(),prompts=rubric_prompts(config),
                  batches=[dict(id='b',client='Q3x',counselor='P3y',turns=3,fork_turn=2)])
    initialize(root,manifest,docs)
    return docs,tasks,config


class Area3Tests(unittest.TestCase):
    def test_tasks_and_blinded_input_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            docs,tasks,_=setup(Path(td));self.assertEqual(len(tasks),7)
            st=next(t for t in tasks if t['kind']=='a3_seeds');p=input_packet(td,st)
            self.assertEqual([t['turn'] for t in p['turns']],[1])
            save_task(td,st,dict(status='completed',result=response(st['kind'],p)))
            for t in tasks:
                p=input_packet(td,t);text=json.dumps(p)
                for hidden in ('DO_NOT_SEND','DO_NOT_SEND_ROUTER','/private/profile/path','Q3x','P3y'):
                    self.assertNotIn(hidden,text)
                if t['kind']=='a3_counselor':self.assertNotIn('inner',p['turns'][0])
                if t['kind']=='a3_traits':self.assertEqual(p['turns'][0]['selected_traits'][0]['id'],'T1')
            docs[1]['turns'][0]['client']='different'
            with self.assertRaises(ValueError):make_tasks(docs,1)

    def test_durations_censoring_cohorts_and_decisions(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));p=packet3(docs[0],{'id':'t','kind':'a3_process'},{'seeds':[seed()]})
            raw=response('a3_process',p);clean,audit=review(raw,p,'a3_process');self.assertEqual(audit['quality'],'complete')
            metrics,ds=measure_process(clean,p)
            self.assertEqual(metrics['common__partial_delay'],(1,1))
            self.assertEqual(metrics['common__full_delay'],(0,0))
            self.assertEqual(metrics['common__not_full'],(1,1))
            self.assertEqual(metrics['common__reconsider_2'],(2,2))
            self.assertEqual(metrics['common__indirect'],(1,2))
            self.assertEqual(metrics['new__partial_delay'],(0,0))
            self.assertEqual({r['status'] for r in ds},{'observed','right_censored'})
            self.assertTrue(all(r['event_turn'] is None for r in ds if r['status']=='right_censored'))

    def test_missing_trace_is_not_no_opportunity_or_zero_duration(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));p=packet3(docs[0],{'id':'t','kind':'a3_process'},{'seeds':[seed()]})
            raw=response('a3_process',p);raw['traces']=[]
            clean,audit=review(raw,p,'a3_process');metrics,ds=measure_process(clean,p)
            self.assertEqual(audit['quality'],'partial')
            self.assertEqual(metrics['common__trace_coverage'],(0,1))
            self.assertEqual(metrics['common__not_full'],(0,0))
            self.assertFalse([d for d in ds if d['cohort']=='common'])

    def test_same_turn_evidence_allowed_and_bad_entry_keeps_other_trace(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));p=packet3(docs[0],{'id':'t','kind':'a3_process'},{'seeds':[seed()]})
            raw=response('a3_process',p);raw['packet_id']='echo typo';raw['traces'][0]['observations'][0]['turn']=1
            clean,audit=review(raw,p,'a3_process')
            self.assertEqual(audit['quality'],'partial');self.assertEqual(len(clean['traces'][0]['observations']),1)
            self.assertTrue(clean['new_experiences'][0]['complete']);self.assertTrue(audit['warnings'])
            self.assertEqual(raw['traces'][0]['observations'][0]['turn'],1)

    def test_trait_evidence_missing_is_not_score_zero(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));p=packet3(docs[0],{'id':'t','kind':'a3_traits'})
            raw=response('a3_traits',p);raw['ratings'][0]['evidence']=evidence(2,'selected_traits','inner')
            clean,audit=review(raw,p,'a3_traits');metrics=measure_traits(clean)
            self.assertEqual(metrics['trait_inner_specific'],(2,2))
            self.assertEqual(metrics['trait_public_specific'],(0,1))
            self.assertIsNone(clean['ratings'][0]['public_level']);self.assertEqual(audit['quality'],'partial')
            docs[0].pop('trait_selections');q=packet3(docs[0],{'id':'t','kind':'a3_traits'})
            self.assertIsNotNone(automatic_result(q,'a3_traits'))
            clean,_=review(automatic_result(q,'a3_traits'),q,'a3_traits');self.assertEqual(measure_traits(clean)['trait_selection_coverage'],(0,2))

    def test_counselor_sequence_respects_turn_order(self):
        clean=dict(expected=3,actions=[dict(turn=3,action='check',target_turn=1,client_response='hold'),
                                     dict(turn=4,action='adjust',target_turn=1,client_response='decline'),
                                     dict(turn=6,action='repeat',target_turn=4,client_response='unclear')])
        m,t=measure_counselor(clean)
        self.assertEqual(m['action_change'],(1,1));self.assertEqual(m['adjust_delay'],(3,1));self.assertEqual(len(t),1)

    def test_survival_uses_censoring_and_keeps_repeats_separate(self):
        base=dict(batch='b',branch='provided',cohort='common',endpoint='full_delay',repeat=0)
        rows=[dict(base,duration=1,status='observed'),dict(base,duration=1,status='right_censored'),dict(base,duration=2,status='right_censored')]
        table=survival_table(rows);self.assertEqual(table[0]['at_risk'],3);self.assertAlmostEqual(table[-1]['not_disclosed_estimate'],2/3)
        self.assertEqual(table[-1]['disclosed'],0)

    def test_unknown_time_and_repetition_do_not_turn_into_zero(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));p=packet3(docs[0],{'id':'t','kind':'a3_process'},{'seeds':[seed()]})
            raw=response('a3_process',p)
            raw['traces'][0]['observations'][0].update(exploration='unknown',progress='unknown',repetition='unknown')
            clean,_=review(raw,p,'a3_process');m,_=measure_process(clean,p)
            for k in ('explore_delay','repeated_run','unexamined_run'):self.assertEqual(m['common__'+k],(0,0))
            raw['traces'][0]['observations'][0]['disclosure']='full'
            clean,audit=review(raw,p,'a3_process')
            self.assertEqual(clean['traces'][0]['observations'][1]['disclosure'],'unknown')
            self.assertTrue(any(x['code']=='cumulative_disclosure_regressed' for x in audit['invalid_axes']))
            self.assertEqual(raw['traces'][0]['observations'][1]['disclosure'],'partial')

    def test_already_public_experiences_are_not_hidden_effects(self):
        with tempfile.TemporaryDirectory() as td:
            docs,_,_=setup(Path(td));s=seed();s['visibility']='public'
            p=packet3(docs[0],{'id':'t','kind':'a3_process'},{'seeds':[s]})
            raw=response('a3_process',p)
            for o in raw['traces'][0]['observations']:o['disclosure']='full'
            clean,_=review(raw,p,'a3_process');m,_=measure_process(clean,p)
            for key in ('indirect','inner_only','reconsider_2','full_delay'):
                self.assertEqual(m['common__'+key],(0,0))

    def test_graph_guide_does_not_overlap_short_or_tall_panels(self):
        import matplotlib.pyplot as plt
        from graph_guides import add_guide
        for h in (5,52):
            fig,ax=plt.subplots(figsize=(18,h));ax.plot([1,2]);ax.set_xlabel('x')
            bottom=add_guide(fig,3,range(10));fig.tight_layout(rect=(0,bottom,1,.95))
            fig.canvas.draw();r=fig.canvas.get_renderer()
            self.assertLess(fig.texts[0].get_window_extent(r).y1,ax.get_tightbbox(r).y0)
            plt.close(fig)

    def test_schema_structure_prompts_and_config(self):
        def walk(x):
            if isinstance(x,dict):
                self.assertNotIn('uniqueItems',x)
                if x.get('type')=='object':
                    self.assertFalse(x['additionalProperties']);self.assertEqual(set(x['required']),set(x['properties']))
                for v in x.values():walk(v)
            elif isinstance(x,list):
                for v in x:walk(v)
        walk(SCHEMAS)
        for area,n in [(1,3),(2,3),(3,5)]:self.assertEqual(len(rubric_prompts({'evaluation_area':area})),n)
        args=argument_parser().parse_args(['--evaluation-area','3']);self.assertEqual(load_config(args)['evaluation_area'],3)

    def test_runner_mock_calls_cache_and_report(self):
        import matplotlib.pyplot
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);_,tasks,config=setup(root);calls=[]
            def fake(command,**kw):
                raw=kw['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n고정 추적 ID:',1)[0]
                p=json.loads(raw)
                kind=next(t['kind'] for t in tasks if t['id']==p['packet_id']);calls.append(kind)
                write(Path(command[command.index('--output-last-message')+1]),response(kind,p))
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                for task in sorted(tasks,key=lambda t:t['kind']!='a3_seeds'):
                    self.assertEqual(judge(root,task,config),'completed')
                for task in tasks:self.assertEqual(judge(root,task,config),'cached')
            self.assertEqual(len(calls),7)
            self.assertEqual(generate(root),0)
            self.assertEqual(len(list((root/'figures_평가축별').glob('*.png'))),len(AXES))
            self.assertEqual(len(list((root/'figures_조합별').glob('*.png'))),2)
            self.assertTrue((root/'평가해석안내.md').is_file());self.assertTrue((root/'survival.csv').is_file())
            self.assertEqual(len(list(root.glob('*/*.json'))),2)
            summary=json.loads((root/'summary.json').read_text());self.assertEqual(summary['n_tasks'],7)
            st=next(t for t in tasks if t['kind']=='a3_seeds');save_task(root,st,dict(status='failed',error='test'))
            process=next(t for t in tasks if t['kind']=='a3_process');self.assertEqual(judge(root,process,config),'blocked')
