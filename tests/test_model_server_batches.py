"""Real HTTP mock generation: live routing changes and legacy checkpoint resume."""
import copy
import json
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from test_lab import fixture, close, post
from test_cm_rs_variants import VariantModel
from runtime import batch_matrix, profile_batch, model_servers


class SwitchModel(VariantModel):
    online=True
    calls=0
    def do_POST(self):
        type(self).calls+=1
        if not self.online:
            self.send_response(503);self.end_headers();return
        time.sleep(.02)
        super().do_POST()


class OtherModel(SwitchModel):
    online=True
    calls=0


class ModelServerBatchTests(unittest.TestCase):
    def setUp(self):
        SwitchModel.online=True;SwitchModel.calls=0;OtherModel.online=True;OtherModel.calls=0
        VariantModel.fail_review=False
        self.server,self.model,self.temp=fixture(model_handler=SwitchModel)
        self.other=ThreadingHTTPServer(('127.0.0.1',0),OtherModel)
        threading.Thread(target=self.other.serve_forever,daemon=True).start()
        self.a=f'http://127.0.0.1:{self.model.server_port}/v1'
        self.b=f'http://127.0.0.1:{self.other.server_port}/v1'
        self.server.model_servers.cooldown=.1

    def tearDown(self):
        for gid,worker in self.server.matrix_workers.items():
            batch_matrix.stop(self.server,gid);worker['thread'].join(10)
        for worker in self.server.batch_workers.values():
            worker['flag'].set();worker['thread'].join(10)
        self.other.shutdown();self.other.server_close()
        close(self.server,self.model,self.temp)

    def send(self,path,body):return json.loads(post(self.server,path,body))
    def get(self,path):return json.loads(urlopen(f'http://127.0.0.1:{self.server.server_port}'+path).read())
    def wait(self,path,condition):
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            row=self.get(path)
            if condition(row):return row
            time.sleep(.04)
        self.fail(str(row))
    def body(self,**values):
        return {'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
                'clients':['Q3cm_split'],'counselors':['P3rs_dual'],'turns':4,'fork_turn':2,'concurrency':1,
                'retries':0,'model_servers':[{'url':self.a,'limit':2}],**values}

    def test_live_add_to_all_down_matrix_unblocks_subagents_and_both_branches(self):
        SwitchModel.online=False
        group=self.send('/api/batch_matrix/create',self.body())
        gid=group['id'];path='/api/batch_matrix/job?id='+gid
        self.send('/api/batch_matrix/start',{'id':gid})
        waiting=self.wait(path,lambda j:j['routing']['waiting']>0)
        self.assertEqual(waiting['failed'],0);self.assertEqual(waiting['status'],'running')
        self.send('/api/batch_matrix/servers',{'id':gid,'model_servers':[{'url':self.a,'limit':2},{'url':self.b,'limit':2}]})
        result=self.wait(path,lambda j:j['status']=='completed')
        self.assertEqual(result['failed'],0);self.assertEqual(result['succeeded'],3)
        self.assertGreater(OtherModel.calls,0)
        events=[json.loads(line) for line in (batch_matrix.directory(self.server,gid)/'model_server_events.jsonl').read_text().splitlines()]
        # Compact batches retain call provenance once, inside each dialogue.
        self.assertTrue(any(e['event']=='configuration' for e in events))
        from storage.batch_store import read_document
        routed=[]
        for child in result['children']:
            job=profile_batch.read(self.server,child['id']);folder=profile_batch.directory(self.server,child['id'])
            for row in job['rows']:
                doc=read_document(folder/row['dialogue_file'])
                routed.extend(e for attempt in doc['model_attempts'] for e in attempt.get('transport',[])
                              if e['type']=='model_server_success')
        self.assertEqual({r['actor'] for r in routed},{'client','counselor'})
        self.assertTrue(all(r['url']==self.b for r in routed))
        # Each model request, including concurrent dual candidates, must be routed.
        self.assertEqual(len(routed),OtherModel.calls)

    def test_stop_replace_resume_preserves_checkpoints_and_frozen_generation(self):
        group=self.send('/api/batch_matrix/create',self.body(counselors=['P3rs'],turns=7,fork_turn=3))
        gid=group['id'];path='/api/batch_matrix/job?id='+gid
        self.send('/api/batch_matrix/start',{'id':gid})
        self.wait(path,lambda j:j['completed_turns']>=1)
        SwitchModel.online=False
        self.wait(path,lambda j:j['routing']['waiting']>0)
        self.send('/api/batch_matrix/stop',{'id':gid})
        stopped=self.wait(path,lambda j:j['status']=='cancelled')
        jid=stopped['children'][0]['id'];child=profile_batch.read(self.server,jid)
        sessions={r['session_id']:self.get('/api/paired/session?session_id='+r['session_id']) for r in child['rows'] if r['session_id']}
        frozen=copy.deepcopy(child['request'])
        # Emulate a batch created before endpoint pools existed.
        child.pop('model_servers',None);profile_batch.save(self.server,child)
        group=batch_matrix.read(self.server,gid);group.pop('model_servers',None);batch_matrix.save(self.server,group)
        (batch_matrix.directory(self.server,gid)/'model_servers.json').unlink()
        self.server.model_servers=model_servers.Manager(cooldown=.1)
        self.send('/api/batch_matrix/start',{'id':gid,'model_servers':[self.b]})
        result=self.wait(path,lambda j:j['status']=='completed')
        self.assertEqual(profile_batch.read(self.server,jid)['request'],frozen)
        self.assertEqual(result['routing']['servers'][0]['url'],self.b)
        for sid,before in sessions.items():
            after=self.get('/api/paired/session?session_id='+sid)
            self.assertEqual(after['public_dialogue'][:len(before['public_dialogue'])],before['public_dialogue'])
            self.assertEqual(after['settings'],before['settings'])
        self.assertGreater(OtherModel.calls,0)

    def test_matrix_live_capacity_and_stopped_resume_are_persistent(self):
        group=self.send('/api/batch_matrix/create',self.body(
            clients=['Q3cm'],counselors=['P3rs','P3rs_sub_gate'],turns=6,
            filenames=[f'gold_ccd_profile_{i:03}.json' for i in (1,2,3)],
            model_servers=[{'url':self.a,'limit':100}]))
        gid=group['id'];path='/api/batch_matrix/job?id='+gid
        self.send('/api/batch_matrix/start',{'id':gid})
        self.wait(path,lambda j:j['execution']['active']==1 and j['execution']['queued']>0)
        self.send('/api/batch_matrix/concurrency',{'id':gid,'concurrency':3})
        grown=self.wait(path,lambda j:j['execution']['active']==3)
        self.assertTrue(all(c['options']['concurrency']==3 for c in grown['children']))
        self.send('/api/batch_matrix/concurrency',{'id':gid,'concurrency':1})
        self.wait(path,lambda j:j['execution']['active']<=1)
        for _ in range(8):
            self.assertLessEqual(self.get(path)['execution']['active'],1);time.sleep(.03)
        self.send('/api/batch_matrix/stop',{'id':gid})
        stopped=self.wait(path,lambda j:j['status']=='cancelled')
        before=stopped['completed_turns']
        self.assertEqual(batch_matrix.read(self.server,gid)['concurrency'],1)
        self.send('/api/batch_matrix/start',{'id':gid,'concurrency':2})
        result=self.wait(path,lambda j:j['status']=='completed')
        self.assertEqual(result['concurrency'],2);self.assertGreater(result['completed_turns'],before)
        self.assertEqual([e['value'] for e in batch_matrix.read(self.server,gid)['execution_changes']],[3,1,2])
        for child in result['children']:
            self.assertEqual(profile_batch.read(self.server,child['id'])['options']['concurrency'],2)
            with self.assertRaises(HTTPError):
                self.send('/api/profile_batch/concurrency',{'id':child['id'],'concurrency':5})

    def test_matrix_resume_skips_complete_rows_and_preserves_previous_error(self):
        group=self.send('/api/batch_matrix/create',self.body(
            clients=['Q3cm'],counselors=['P3rs','P3rs_sub_gate'],turns=3))
        gid=group['id'];path='/api/batch_matrix/job?id='+gid
        first,second=[c['id'] for c in group['children']]
        original=profile_batch.start
        def interrupt(server,jid,*args,**kwargs):
            if jid==second: raise RuntimeError('이미 모든 대화가 완료되었습니다.')
            return original(server,jid,*args,**kwargs)
        with patch.object(profile_batch,'start',side_effect=interrupt):
            self.send('/api/batch_matrix/start',{'id':gid})
            self.server.matrix_workers[gid]['thread'].join(30)
            self.server.batch_workers[first]['thread'].join(30)
        first_job=profile_batch.read(self.server,first)
        self.assertTrue(batch_matrix.complete(first_job))
        first_job['status']='interrupted'
        profile_batch.save(self.server,first_job)
        # The opposite stale header must not cause incomplete rows to be skipped.
        second_job=profile_batch.read(self.server,second)
        second_job['status']='completed'
        profile_batch.save(self.server,second_job)
        before=copy.deepcopy(first_job)
        failed=self.get(path)
        self.assertEqual(failed['status'],'failed')
        self.assertTrue(failed['can_resume'])
        self.assertEqual(failed['error'],'이미 모든 대화가 완료되었습니다.')
        with patch.object(profile_batch,'start',wraps=original) as launches:
            self.send('/api/batch_matrix/start',{'id':gid})
            result=self.wait(path,lambda j:j['status']=='completed')
            self.assertEqual([c.args[1] for c in launches.call_args_list],[second])
        self.assertEqual(profile_batch.read(self.server,first),before)
        self.assertEqual(result['succeeded'],result['total'])
        self.assertFalse(result['can_resume'])
        self.assertEqual(result['error'],'')
        self.assertEqual(result['previous_errors'][-1]['error'],failed['error'])
        with self.assertRaises(HTTPError):self.send('/api/batch_matrix/start',{'id':gid})

    def test_incomplete_matrix_creation_stays_blocked_without_error_message(self):
        group=self.send('/api/batch_matrix/create',self.body(
            clients=['Q3cm'],counselors=['P3rs','P3rs_sub_gate']))
        gid=group['id'];saved=batch_matrix.read(self.server,gid)
        saved['batches']=saved['batches'][:1]
        saved.update(status='failed',error='')
        batch_matrix.save(self.server,saved)
        self.assertFalse(self.get('/api/batch_matrix/job?id='+gid)['can_resume'])
        with self.assertRaises(HTTPError):self.send('/api/batch_matrix/start',{'id':gid})
        self.assertNotIn(gid,self.server.matrix_workers)

    def test_branch_sessions_overlap_but_obey_global_limit(self):
        for limit in (1,2):
            with self.subTest(limit=limit):
                group=self.send('/api/batch_matrix/create',self.body(
                    clients=['Q3cm'],counselors=['P3rs'],turns=3,concurrency=limit))
                gid=group['id'];path='/api/batch_matrix/job?id='+gid
                lock=threading.Lock();seen=set();active=0;peak=0
                together=threading.Event();original=profile_batch.advance
                def measured(server,cfg,session,*args,**kwargs):
                    nonlocal active,peak
                    branch=session['compare']['branch']
                    with lock:
                        active+=1;peak=max(peak,active)
                        first=branch!='common' and branch not in seen
                        if branch!='common':seen.add(branch)
                        if len(seen)==2:together.set()
                    try:
                        if first and limit==2:
                            self.assertTrue(together.wait(10),'Branches did not run concurrently')
                        return original(server,cfg,session,*args,**kwargs)
                    finally:
                        with lock:active-=1
                with patch.object(profile_batch,'advance',side_effect=measured):
                    self.send('/api/batch_matrix/start',{'id':gid})
                    result=self.wait(path,lambda j:j['status'] not in ('running','stopping'))
                self.assertEqual(result['status'],'completed',result)
                self.assertEqual(seen,{'provided','withheld'})
                self.assertEqual(peak,limit)
                rows=profile_batch.read(self.server,result['children'][0]['id'])['rows']
                sessions={r['branch']:self.get('/api/paired/session?session_id='+r['session_id']) for r in rows}
                prefix=sessions['common']['public_dialogue']
                for name in ('provided','withheld'):
                    self.assertEqual(sessions[name]['public_dialogue'][:len(prefix)],prefix)
                    self.assertEqual(sessions[name]['settings']['compare_memory_mode'],name)
                self.assertEqual(len({s['session_id'] for s in sessions.values()}),3)

    def test_failed_branch_does_not_block_sibling_and_only_failed_branch_resumes(self):
        group=self.send('/api/batch_matrix/create',self.body(
            clients=['Q3cm'],counselors=['P3rs'],turns=3,concurrency=2))
        gid=group['id'];path='/api/batch_matrix/job?id='+gid
        original=profile_batch.advance
        def failing(server,cfg,session,*args,**kwargs):
            if session['compare']['branch']=='provided':raise RuntimeError('branch test failure')
            return original(server,cfg,session,*args,**kwargs)
        with patch.object(profile_batch,'advance',side_effect=failing):
            self.send('/api/batch_matrix/start',{'id':gid})
            result=self.wait(path,lambda j:j['status']=='failed')
        jid=result['children'][0]['id']
        rows={r['branch']:r for r in profile_batch.read(self.server,jid)['rows']}
        self.assertEqual(rows['provided']['status'],'failed')
        self.assertEqual(rows['withheld']['status'],'completed')
        before={k:self.get('/api/paired/session?session_id='+r['session_id']) for k,r in rows.items()}
        resumed=[]
        def tracked(server,cfg,session,*args,**kwargs):
            resumed.append(session['compare']['branch'])
            return original(server,cfg,session,*args,**kwargs)
        with patch.object(profile_batch,'advance',side_effect=tracked):
            self.send('/api/batch_matrix/start',{'id':gid,'concurrency':1})
            self.wait(path,lambda j:j['status']=='completed')
        self.assertEqual(set(resumed),{'provided'})
        for name in ('common','withheld'):
            self.assertEqual(self.get('/api/paired/session?session_id='+rows[name]['session_id']),before[name])

    def test_stop_and_resume_two_active_branches_preserves_both_prefixes(self):
        group=self.send('/api/batch_matrix/create',self.body(
            clients=['Q3cm'],counselors=['P3rs'],turns=8,fork_turn=2,concurrency=2))
        gid=group['id'];path='/api/batch_matrix/job?id='+gid;jid=group['children'][0]['id']
        self.send('/api/batch_matrix/start',{'id':gid})
        def both_have_progress(_):
            rows=profile_batch.read(self.server,jid)['rows']
            return all(r['completed_turns']>=1 for r in rows if r['branch']!='common')
        self.wait(path,both_have_progress)
        SwitchModel.online=False
        self.wait(path,lambda j:j['routing']['waiting']>=2)
        self.send('/api/batch_matrix/stop',{'id':gid})
        self.wait(path,lambda j:j['status']=='cancelled')
        rows=profile_batch.read(self.server,jid)['rows']
        before={r['session_id']:self.get('/api/paired/session?session_id='+r['session_id']) for r in rows}
        self.send('/api/batch_matrix/start',{'id':gid,'model_servers':[self.b],'concurrency':2})
        self.wait(path,lambda j:j['status']=='completed')
        after_rows=profile_batch.read(self.server,jid)['rows']
        self.assertEqual({r['session_id'] for r in after_rows},set(before))
        for sid,old in before.items():
            new=self.get('/api/paired/session?session_id='+sid)
            self.assertEqual(new['public_dialogue'][:len(old['public_dialogue'])],old['public_dialogue'])

    def test_standalone_capacity_validation_and_resume(self):
        job=self.send('/api/profile_batch/create',self.body(mode='compare',compare_version='Q3cm',counselor_version='P3rs',
            filenames=[f'gold_ccd_profile_{i:03}.json' for i in (1,2,3)],turns=4,
            model_servers=[{'url':self.a,'limit':100}]))
        jid=job['id'];path='/api/profile_batch/job?id='+jid
        for value in [0,-1,True,1.5]:
            with self.assertRaises(HTTPError):self.send('/api/profile_batch/concurrency',{'id':jid,'concurrency':value})
        self.send('/api/profile_batch/start',{'id':jid,'concurrency':2})
        self.wait(path,lambda j:j['execution']['active']==2)
        self.send('/api/profile_batch/concurrency',{'id':jid,'concurrency':1})
        self.wait(path,lambda j:j['execution']['active']<=1)
        self.send('/api/profile_batch/stop',{'id':jid})
        self.wait(path,lambda j:j['status']=='cancelled')
        self.send('/api/profile_batch/concurrency',{'id':jid,'concurrency':3})
        self.send('/api/profile_batch/start',{'id':jid})
        result=self.wait(path,lambda j:j['status']=='completed')
        self.assertEqual(result['options']['concurrency'],3)
        self.assertEqual(result['failed'],0)


if __name__=='__main__':unittest.main()
