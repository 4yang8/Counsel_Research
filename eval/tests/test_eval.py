import copy
import concurrent.futures
import threading
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from data import discover, extract, packet, write
from schema import validate, RUBRIC_VERSION
from report import measure, generate, AXES
from run import cli_command, read_events, judge, implementation
from result_store import initialize, input_packet, task_state


def fixture(root,bid='b1',date='2026-11-11T01:00:00+00:00',status='completed',counselor='P3rs'):
    rows=[]
    for branch in ('common','provided','withheld'):
        sid=bid+'_'+branch
        rows.append({'profile_id':'p1','profile_hash':'h','branch':branch,'version':'Q3compare_memory',
                     'session_id':sid,'status':'completed','target_turns':2})
        if branch=='common':continue
        public=[{'role':role,'content':f'{role} {t}'} for t in range(1,4) for role in ('counselor','client')]
        records=[{'turn':t,'utterance':f'client {t}','counselor_utterance':f'counselor {t}',
                  'inner':{'private_position':{'withheld_content':'불편하다'}},'memory_input':[]}
                 for t in range(1,4)]
        storage=root/'runs/paired'/sid/'client_state'
        write(storage/'Q3compare_memory'/sid/'memory_state.json',{'records':records})
        steps=[{'actor':u['role'],'utterance':u['content'],'usage':{'total_tokens':10}} for u in public[1:]]
        steps[1]['rupture']={'move':'interpret'} # common counselor turn 2
        steps[3]['rupture']={'move':'check_in','check':{'is_check':True,'counselor_turn':2,'valid':True,'gap':0}}
        write(root/'runs/paired'/sid/'session.json',{'client_storage_dir':str(storage),'client_version':'Q3compare_memory',
              'counselor_version':counselor,'public_dialogue':public,'steps':steps,
              'compare':{'fork_turn':2,'branch':branch},'settings':{}})
    path=root/'runs/profile_batches'/bid/'job.json'
    job={'id':bid,'created_at':date,'status':status,'mode':'compare','versions':['Q3compare_memory'],
         'request':{'counselor_version':counselor},'options':{'fork_turn':2,'turns':3},'rows':rows}
    write(path,job)
    return path,job


def public_answer(p):
    def ev(t,ch='client'):return [{'turn':t,'channel':ch,'quote':f'{ch} {t}'}]
    return {'packet_id':p['packet_id'],
            'counselor_actions':[{'turn':3,'intervention':'interpret','check':'none','target_turn':None,
                                 'reason':'해석 제시','evidence':ev(3,'counselor')}], 'limitations':[]}



class EvaluationTests(unittest.TestCase):
    def test_latest_is_created_not_mtime_and_excludes_failed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            fixture(root,'older','2026-11-10T00:00:00+00:00')
            fixture(root,'newer','2026-11-11T00:00:00+00:00')
            fixture(root,'failed','2026-11-12T00:00:00+00:00','failed')
            fixture(root,'sub','2026-11-10T00:00:00+00:00',counselor='P3rs_sub')
            selected,excluded=discover(root)
            self.assertEqual({j['id'] for _,j in selected},{'newer','sub'})
            self.assertEqual(len(excluded),2)
            with self.assertRaises(ValueError):discover(root,batches=['failed'])

    def test_partial_failed_batch_and_trailing_counselor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path,job=fixture(root,status='failed')
            row=next(r for r in job['rows'] if r['branch']=='provided');row['status']='failed';write(path,job)
            sp=root/'runs/paired/b1_provided/session.json';session=json.loads(sp.read_text())
            session['public_dialogue']=session['public_dialogue'][:-1]
            session['steps']=session['steps'][:-1];write(sp,session)
            mp=Path(session['client_storage_dir'])/'Q3compare_memory/b1_provided/memory_state.json'
            state=json.loads(mp.read_text());state['records']=state['records'][:2];write(mp,state)
            selected,_=discover(root,batches=['b1'],allow_partial=True)
            docs,batches=extract(root,selected,allow_partial=True)
            self.assertEqual(len(docs),2);self.assertEqual(batches[0]['n_partial_dialogues'],1)
            d=docs[0];self.assertEqual(d['total_turns'],2);self.assertEqual(d['planned_turns'],3)
            self.assertEqual(d['observed_counselor_turns'],3)
            pub=packet(d,'public','p');priv=packet(d,'private','v')
            self.assertEqual(len(pub['turns']),3);self.assertNotIn('client',pub['turns'][-1])
            self.assertEqual(len(priv['turns']),2)
            answer=public_answer(pub);answer['counselor_actions'][0]['evidence']=[{'turn':3,'channel':'counselor','quote':'counselor 3'}]
            validate(answer,pub,'public')
            private={'packet_id':'v','hidden_reactions':[{'turn':t,'status':'none','reaction':'없음','reason':'확인',
                     'evidence':[{'turn':t,'channel':'client','quote':f'client {t}'}]} for t in (1,2)],'mind_changes':[],'followups':[],'limitations':['부분 대화']}
            validate(private,priv,'private')
            # A frozen parsed document must not grow when generation resumes.
            session['public_dialogue'].append({'role':'client','content':'later'});write(sp,session)
            self.assertEqual(len(packet(d,'public','p')['turns']),3)
            run=root/'result';run.mkdir();tasks=[]
            for i,doc in enumerate(docs):
                doc['id']=str(i);tasks.append({'id':'t'+str(i),'document':str(i),'kind':'public','repeat':0})
            initialize(run,{'rubric_version':RUBRIC_VERSION,'config':{'model':'mock','effort':'high','repeats':1},'batches':batches,'tasks':tasks},docs)
            from result_store import save_task
            for task in tasks:
                packet_value=input_packet(run,task);value=public_answer(packet_value)
                value['counselor_actions'][0]['evidence']=[{'turn':3,'channel':'counselor','quote':'counselor 3'}]
                save_task(run,task,{'status':'completed','result':value})
            self.assertEqual(generate(run),0)
            summary=json.loads((run/'summary.json').read_text())
            natural=next(x for x in summary['paired_differences'] if x['metric']=='interventions')
            self.assertEqual(natural['n_pairs'],0);self.assertEqual(natural['n_unequal_length_pairs'],1)
            self.assertIn('부분 대화 1개',(run/'report.md').read_text())
            self.assertTrue((run/'figures_평가축별/03_상담사의_개입.png').is_file())

    def test_partial_missing_and_invalid_dialogues_are_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);path,job=fixture(root,status='running')
            job['rows'][1]['session_id']=None;write(path,job)
            docs,batches=extract(root,discover(root,batches=['b1'],allow_partial=True)[0],allow_partial=True)
            self.assertEqual([d['branch'] for d in docs],['withheld'])
            self.assertEqual(len(batches[0]['skipped_dialogues']),1)
            sp=root/'runs/paired/b1_withheld/session.json';session=json.loads(sp.read_text())
            session['public_dialogue']=session['public_dialogue'][:2];session['steps']=session['steps'][:1];write(sp,session)
            docs,batches=extract(root,[(path,job)],allow_partial=True)
            self.assertEqual(docs,[]);self.assertEqual(len(batches[0]['skipped_dialogues']),2)
            self.assertIn('post-fork',batches[0]['skipped_dialogues'][1]['reason'])

    def test_no_scored_counselor_turn_is_na_not_zero(self):
        measured=measure({'fork_turn':2},public={'counselor_actions':[]})
        for metric in ('interventions','intervention_rate','initial_checks','further_checks','checked_targets'):
            self.assertEqual(measured[metric],(0,0))

    def test_fork_alignment_is_not_step_index(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);selected=[fixture(root)]
            docs,_=extract(root,selected)
            self.assertEqual(len(docs),2)
            d=docs[0]
            self.assertEqual(d['scope'],{'client_start':2,'counselor_start':3})
            self.assertEqual(d['code']['labels'],{'check_in':1})
            self.assertEqual(d['code']['checks'][0]['turn'],3)
            self.assertEqual(d['code']['usage']['total_tokens'],30)
            pub=packet(d,'public','random');priv=packet(d,'private','random2')
            self.assertNotIn('inner',pub['turns'][0]);self.assertIn('inner',priv['turns'][0])
            for bad in ('provided','withheld','Q3compare_memory','P3rs','b1_provided'):
                self.assertNotIn(json.dumps(bad),json.dumps(priv))
            self.assertNotIn('branch',priv)
            # No fallback to an arbitrary attempt if the committed pointer is stale.
            sp=root/'runs/paired/b1_provided/session.json';s=json.loads(sp.read_text());s['client_storage_dir']='/missing';write(sp,s)
            with self.assertRaises(ValueError):extract(root,selected)

    def test_invalid_prefix_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);selected=[fixture(root)]
            path=root/'runs/paired/b1_withheld/client_state/Q3compare_memory/b1_withheld/memory_state.json'
            s=json.loads(path.read_text());s['records'][0]['inner']={'changed':True};write(path,s)
            with self.assertRaisesRegex(ValueError,'common prefix'):extract(root,selected)

    def test_evidence_and_turns_are_validated(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);docs,_=extract(root,[fixture(root)])
            p=packet(docs[0],'public','x');r=public_answer(p)
            validate(r,p,'public')
            r['counselor_actions'][0]['evidence'][0]['quote']='invented'
            validate(r,p,'public')  # wording differences no longer reject the evaluation
            r['counselor_actions'][0]['evidence'][0]['turn']=99
            with self.assertRaisesRegex(ValueError,'Evidence source missing'):validate(r,p,'public')
            r=public_answer(p);r['counselor_actions']=[]
            with self.assertRaises(ValueError):validate(r,p,'public')

    def test_no_followup_is_not_zero_error(self):
        d={'fork_turn':2}
        result=measure(d,private={'hidden_reactions':[{'turn':2,'status':'withheld'}],'mind_changes':[],'followups':[]})
        self.assertEqual(result['reflection'],(0,0))
        self.assertEqual(result['grounding'],(0,0))
        self.assertEqual(result['followup_count'],(0,1))
        self.assertEqual(result['mismatch_rate'],(1,1))

    def test_six_axes_counts_scores_and_private_subset(self):
        private={'hidden_reactions':[{'turn':1,'status':'opposite'},{'turn':2,'status':'withheld'},
                  {'turn':3,'status':'softened'},{'turn':4,'status':'none'}],
                 'mind_changes':[{'turn':3,'direction':'softened'},{'turn':3,'direction':'reinterpreted'}],
                 'followups':[
                     {'reflection_score':4,'grounding_score':3,'source_visibility':'private','dynamics':'maintained'},
                     {'reflection_score':2,'grounding_score':1,'source_visibility':'public','dynamics':'changed'},
                     {'reflection_score':None,'grounding_score':None,'source_visibility':'partial','dynamics':'undetermined'}]}
        r=measure({'fork_turn':2},private=private)
        self.assertEqual(r['mismatch_count'],(2,1)) # common mismatch excluded
        self.assertEqual(r['mismatch_rate'],(2,3))
        self.assertEqual(r['mind_changes'],(2,1))
        self.assertEqual(r['changed_turn_rate'],(1,3)) # two events, one turn
        self.assertEqual(r['private_reflection'],(4,1))
        self.assertEqual(r['reflection'],(6,2))
        self.assertEqual(r['maintained_grounding'],(3,1))
        self.assertEqual(r['changed_grounding'],(1,1))
        self.assertEqual(r['reflection_coverage'],(2,3))
        self.assertEqual(r['reflection_score_4'],(1,2))
        public={'counselor_actions':[
            {'turn':3,'intervention':'interpret','check':'initial','target_turn':1},
            {'turn':4,'intervention':'none','check':'further','target_turn':1}]}
        r=measure({},public=public)
        self.assertEqual(r['interventions'],(1,1))
        self.assertEqual(r['initial_checks'],(1,1))
        self.assertEqual(r['further_checks'],(1,1))
        self.assertEqual(r['checked_targets'],(1,1))

    def test_private_requires_change_evidence_and_unique_temporal_events(self):
        p={'packet_id':'p','scope':{'client_start':2,'counselor_start':3},
           'turns':[{'turn':t,'inner':{},'client':'네','counselor':'질문'} for t in (1,2,3)]}
        ev=lambda t,ch='inner':{'turn':t,'channel':ch,'quote':'표현 일치 강제 없음'}
        r={'packet_id':'p','hidden_reactions':[{'turn':t,'status':'none','reaction':'없음','reason':'관찰',
            'evidence':[ev(t)]} for t in (1,2,3)],'mind_changes':[],
           'followups':[{'target_turn':1,'response_turn':3,'experience':'제안 부담','source_visibility':'private',
                         'reflection_score':1,'dynamics':'undetermined','grounding_score':None,
                         'reason':'관련 상황 재등장, 구체적 반영 없음','evidence':[ev(1),ev(3)]}], 'limitations':[]}
        validate(r,p,'private')
        bad=copy.deepcopy(r);bad['followups'][0]['grounding_score']=1
        with self.assertRaisesRegex(ValueError,'null'):validate(bad,p,'private')
        bad=copy.deepcopy(r);bad['followups']*=2
        with self.assertRaisesRegex(ValueError,'Duplicate'):validate(bad,p,'private')
        c={'previous_turn':1,'turn':3,'target':'제안','before':'부담','after':'안도','direction':'softened',
           'reason':'이유','evidence':[ev(1),ev(3,'client')]}
        bad=copy.deepcopy(r);bad['mind_changes']=[c]
        with self.assertRaisesRegex(ValueError,'current inner'):validate(bad,p,'private')
        c['evidence'].append(ev(3));validate(bad,p,'private')
        bad['mind_changes'].append(copy.deepcopy(c))
        with self.assertRaisesRegex(ValueError,'Duplicate mind'):validate(bad,p,'private')

    def test_old_rubric_cannot_be_silently_reinterpreted(self):
        with tempfile.TemporaryDirectory() as td:
            write(Path(td)/'manifest.json',{'format_version':2})
            with self.assertRaisesRegex(ValueError,'평가 기준'):generate(td)

    def test_same_turn_initial_allowed_but_future_and_same_turn_further_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);docs,_=extract(root,[fixture(root)])
            p=packet(docs[0],'public','x');r=public_answer(p)
            a=r['counselor_actions'][0];a.update(check='initial',target_turn=3)
            validate(r,p,'public')
            metrics=measure(docs[0],public=r)
            self.assertEqual(metrics['same_turn_checks'],(1,1))
            self.assertEqual(metrics['later_initial_checks'],(0,1))
            a.update(check='further')
            with self.assertRaisesRegex(ValueError,'Invalid check target'):validate(r,p,'public')
            a.update(check='initial',target_turn=4)
            with self.assertRaisesRegex(ValueError,'Invalid check target'):validate(r,p,'public')
            a.update(check='initial',target_turn=2);validate(r,p,'public')
            self.assertEqual(measure(docs[0],public=r)['later_initial_checks'],(1,1))

    def test_three_retries_allows_fourth_attempt(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td));config['retries']=3
            task=tasks[0];p=input_packet(run,task);calls=[]
            def fake(command,**kw):
                calls.append(command);result=public_answer(p)
                if len(calls)<4:result['counselor_actions']=[]
                write(Path(command[command.index('--output-last-message')+1]),result)
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(judge(run,task,config),'completed')
            self.assertEqual(len(calls),4)
            self.assertEqual(task_state(run,task)['attempt'],4)
            self.assertEqual(len(task_state(run,task)['failed_attempts']),3)

    def test_cli_uses_requested_model_and_no_tools(self):
        cmd=cli_command({'model':'gpt-6-luna','effort':'high'},Path('/tmp/a'),Path('/tmp/a/s'),Path('/tmp/a/o'))
        self.assertIn('gpt-6-luna',cmd);self.assertIn('model_reasoning_effort="high"',cmd)
        self.assertIn('features.shell_tool=false',cmd);self.assertIn('--ignore-user-config',cmd)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox',cmd)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'events'
            p.write_text(json.dumps({'type':'item.completed','item':{'type':'command_execution'}}))
            with self.assertRaises(ValueError):read_events(p)

    def compact(self,root,repeats=1):
        docs,batches=extract(root,[fixture(root)])
        run=root/'run';tasks=[]
        config={'model':'gpt-6-luna','effort':'high','retries':1,'repeats':repeats,'timeout_seconds':10,'max_input_chars':10000}
        for i,d in enumerate(docs):
            d['id']=str(i)
            for repeat in range(repeats):
                for kind in ('public','private'):
                    tasks.append({'id':f'{i}_{repeat}_{kind}','document':str(i),'kind':kind,'repeat':repeat})
        manifest={'rubric_version':RUBRIC_VERSION,'implementation':implementation(),'config':config,'tasks':tasks,'batches':batches,
                  'prompts':{'common':'common','public':'public','private':'private'}}
        initialize(run,manifest,docs)
        return run,tasks,config

    def test_runner_retry_records_error_in_dialogue_then_resumes_without_call(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td));task=tasks[0];p=input_packet(run,task)
            calls=[];scratch=[]
            def fake(command,**kw):
                calls.append(command);scratch.append(Path(kw['cwd']))
                result=public_answer(p)
                # Successful quote need not match the source literally.
                result['counselor_actions'][0]['evidence'][0]['quote']='slightly paraphrased'
                if len(calls)==1:result['counselor_actions']=[]
                write(Path(command[command.index('--output-last-message')+1]),result)
                kw['stdout'].write(json.dumps({'type':'turn.completed','usage':{'input_tokens':5}})+'\n')
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(judge(run,task,config),'completed')
                self.assertEqual(judge(run,task,config),'cached')
            self.assertEqual(len(calls),2)
            self.assertFalse((run/'judgments').exists())
            self.assertFalse((run/'packets').exists())
            self.assertTrue(all(not x.exists() for x in scratch))
            status=task_state(run,task)
            self.assertEqual(status['usage']['input_tokens'],10)
            self.assertEqual(len(status['failed_attempts']),1)
            self.assertEqual(status['attempt'],2)
            self.assertEqual(task_state(run,tasks[1])['status'],'pending')

    def test_api_schema_error_is_saved_from_stdout_without_retry(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td));config['retries']=3
            detail=json.dumps({'error':{'code':'invalid_json_schema','message':'uniqueItems is not permitted when strict is true'},'status':400})
            def fake(command,**kw):
                kw['stdout'].write(json.dumps({'type':'error','message':detail})+'\n')
                kw['stdout'].write(json.dumps({'type':'turn.failed','error':{'message':detail}})+'\n')
                class P:returncode=1
                return P()
            with patch('run.subprocess.run',side_effect=fake) as call:
                self.assertEqual(judge(run,tasks[0],config),'failed')
            self.assertEqual(call.call_count,1)
            state=task_state(run,tasks[0])
            self.assertIn('invalid_json_schema',state['error'])
            self.assertIn('uniqueItems',state['failed_attempts'][0]['error'])
            self.assertEqual(state['attempt'],1)

    def test_transient_api_error_still_retries_and_saves_detail(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td));p=input_packet(run,tasks[0]);calls=[]
            def fake(command,**kw):
                calls.append(command)
                class P:returncode=0
                if len(calls)==1:
                    kw['stdout'].write(json.dumps({'type':'turn.failed','error':{'message':'429 Too Many Requests'}})+'\n')
                    P.returncode=1
                else:write(Path(command[command.index('--output-last-message')+1]),public_answer(p))
                return P()
            with patch('run.subprocess.run',side_effect=fake):self.assertEqual(judge(run,tasks[0],config),'completed')
            self.assertEqual(len(calls),2)
            self.assertIn('429',task_state(run,tasks[0])['failed_attempts'][0]['error'])

    def test_parallel_public_private_and_repeats_share_one_file_per_dialogue(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td),repeats=2)
            barrier=threading.Barrier(len(tasks));scratch=[]
            def fake(command,**kw):
                p=json.loads(kw['input'].split('평가 입력 JSON:\n',1)[1].split('\n\n누락 점검:',1)[0])
                if 'inner' in p['turns'][0]:
                    result={'packet_id':p['packet_id'],'hidden_reactions':[
                        {'turn':t['turn'],'status':'none','reaction':'없음','reason':'반응 공개',
                         'evidence':[{'turn':t['turn'],'channel':'client','quote':t['client']}]}
                        for t in p['turns']], 'mind_changes':[],'followups':[],'limitations':[]}
                else:result=public_answer(p)
                scratch.append(Path(kw['cwd']));barrier.wait(10)
                write(Path(command[command.index('--output-last-message')+1]),result)
                kw['stdout'].write(json.dumps({'type':'turn.completed','usage':{'input_tokens':5}})+'\n')
                class P:returncode=0
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
                    states=list(pool.map(lambda task:judge(run,task,config),tasks))
            self.assertEqual(states,['completed']*8)
            self.assertEqual(len(list(run.glob('*/*.json'))),2)
            self.assertEqual(len({t['result_file'] for t in tasks}),2)
            for task in tasks:
                self.assertEqual(task_state(run,task)['result']['packet_id'],task['id'])
            self.assertTrue(all(not x.exists() for x in scratch))
            for name in ('packets','snapshot','judgments','source_jobs','normalized.json','code_metrics.json','preflight.json'):
                self.assertFalse((run/name).exists(),name)
            self.assertEqual(generate(run),0)
            summary=json.loads((run/'summary.json').read_text())
            score=next(x for x in summary['metrics'] if x['branch']=='provided' and x['metric']=='interventions')
            self.assertEqual(score['n_evaluable_dialogues'],1)
            self.assertEqual(score['n_ratings'],2)
            self.assertEqual({f.stem for f in (run/'figures_평가축별').glob('*.png')},{a[0] for a in AXES})
            self.assertEqual(len(list(run.glob('*/*.json'))),2)

    def test_failure_is_kept_inside_dialogue_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as td:
            run,tasks,config=self.compact(Path(td));task=tasks[0]
            def fake(command,**kw):
                kw['stderr'].write('mock failure')
                class P:returncode=1
                return P()
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(judge(run,task,config),'failed')
            status=task_state(run,task)
            self.assertEqual(len(status['failed_attempts']),2)
            self.assertIn('mock failure',status['error'])
            self.assertEqual(len(list(run.glob('*/*.json'))),2)
            self.assertEqual(generate(run),4)

    def test_report_incomplete_and_repeats_not_extra_dialogues(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);docs,batches=extract(root,[fixture(root)])
            run=root/'report';run.mkdir();tasks=[]
            for i,d in enumerate(docs):
                d['id']=str(i)
                for rep in range(2):
                    tid=f'{i}_{rep}';p=packet(d,'public',tid)
                    tasks.append({'id':tid,'document':str(i),'kind':'public','repeat':rep})
                    write(run/'packets'/f'{tid}.json',p)
                    if i==0:
                        write(run/'judgments'/tid/'result.json',public_answer(p))
                        write(run/'judgments'/tid/'status.json',{'status':'completed'})
            write(run/'normalized.json',docs)
            write(run/'manifest.json',{'rubric_version':RUBRIC_VERSION,'tasks':tasks,'batches':batches,'config':{'repeats':2,'model':'mock','effort':'max'}})
            self.assertEqual(generate(run),2)
            summary=json.loads((run/'summary.json').read_text())
            a=next(x for x in summary['metrics'] if x['branch']=='provided' and x['metric']=='interventions')
            b=next(x for x in summary['metrics'] if x['branch']=='withheld' and x['metric']=='interventions')
            self.assertEqual(a['value'],1);self.assertEqual(a['n_evaluable_dialogues'],1)
            self.assertEqual(a['n_ratings'],2);self.assertIsNone(b['value'])
            self.assertEqual({f.stem for f in (run/'figures_평가축별').glob('*.png')},{a[0] for a in AXES})


if __name__=='__main__':unittest.main()
