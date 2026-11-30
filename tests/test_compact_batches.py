"""Compact storage survives scratch loss; eval reads the same committed dialogue."""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import time
import unittest
from urllib.request import urlopen

from test_lab import fixture,close,post
from test_cm_rs_variants import VariantModel
from runtime import profile_batch,paired_lab
from storage import batch_store


class CompactBatchTests(unittest.TestCase):
    def setUp(self):
        VariantModel.fail_review=False
        self.server,self.model,self.temp=fixture(model_handler=VariantModel)
    def tearDown(self):
        for worker in self.server.batch_workers.values():
            worker['flag'].set();worker['thread'].join(10)
        self.server.compact_temp.cleanup()
        close(self.server,self.model,self.temp)
    def get(self,path):return json.load(urlopen('http://127.0.0.1:'+str(self.server.server_port)+path))
    def wait(self,jid):
        for _ in range(500):
            job=self.get('/api/profile_batch/job?id='+jid)
            if job['status'] not in ('running','stopping'):return job
            time.sleep(.03)
        self.fail('batch timeout')
    def test_independent_matrix_has_two_full_sessions_and_evaluates_from_turn_one(self):
        body={'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
              'clients':['Q4'],'counselors':['P4'],'turns':3,'concurrency':2,'retries':0}
        group=json.loads(post(self.server,'/api/batch_matrix/create',body))
        jid=group['batches'][0]
        post(self.server,'/api/batch_matrix/start',{'id':group['id']})
        for _ in range(500):
            if self.get('/api/batch_matrix/job?id='+group['id'])['status'] not in ('running','stopping'):
                break
            time.sleep(.03)
        job=profile_batch.read(self.server,jid)
        self.assertEqual(job['status'],'completed',job['rows'])
        self.assertEqual(job['options']['compare_design'],'independent')
        self.assertEqual([r['branch'] for r in job['rows']],['provided','withheld'])
        folder=profile_batch.directory(self.server,jid)
        for row in job['rows']:
            doc=batch_store.read_document(folder/row['dialogue_file'])
            self.assertNotIn('parent_session',doc['session']['compare'])
            self.assertNotIn('common_prefix',doc)
            self.assertEqual([r['memory_mode'] for r in doc['client_state']['records']],[row['branch']]*3)
        spec=importlib.util.spec_from_file_location('independent_eval_data',Path(__file__).parents[1]/'eval/data.py')
        data=importlib.util.module_from_spec(spec);spec.loader.exec_module(data)
        root=Path(self.server.storage_dir).parent
        selected,_=data.discover(root,storage_roots=[self.server.storage_dir],batches=[jid])
        docs,_=data.extract(root,selected)
        self.assertEqual(len(docs),2)
        self.assertTrue(all(d['total_turns']==3 and d['scope']['client_start']==1 for d in docs))

    def test_one_document_atomic_resume_and_eval(self):
        body={'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
              'mode':'compare','compare_version':'Q3cm_state','counselor_version':'P3rs_followup',
              'turns':3,'fork_turn':2,'concurrency':2,'retries':0}
        job=json.loads(post(self.server,'/api/profile_batch/create',body));jid=job['id']
        post(self.server,'/api/profile_batch/start',{'id':jid});self.assertEqual(self.wait(jid)['status'],'completed')
        job=profile_batch.read(self.server,jid);folder=profile_batch.directory(self.server,jid)
        self.assertEqual(len(list(folder.glob('*__common.json'))),1)
        self.assertEqual(len(list(folder.glob('*__provided.json'))),1)
        self.assertEqual(len(list(folder.glob('*__withheld.json'))),1)
        self.assertFalse((Path(self.server.storage_dir)/'paired').exists())
        snapshots={}
        for row in job['rows']:
            path=folder/row['dialogue_file'];raw=json.loads(path.read_text());doc=batch_store.read_document(path)
            snapshots[row['branch']]=doc
            self.assertIn('request_catalog',raw)
            self.assertTrue(doc['model_attempts'])
            calls=[c for a in doc['model_attempts'] for c in a['model_calls']]
            self.assertTrue(calls);self.assertTrue(any(c['reasoning']=='MOCK_REASON' for c in calls))
            self.assertFalse(any(p.suffix=='.jsonl' and p.name!='model_server_events.jsonl' for p in folder.rglob('*')))
            if row['branch']!='common':
                self.assertIn('common_prefix',raw)
                self.assertEqual(len(doc['client_state']['records']),3)
                self.assertEqual(len(raw['client_state']['records']),2)
            if row['branch']=='withheld':self.assertEqual(doc['client_state']['records'][-1]['memory_input'],[])
        # Lose all node-local files and process registries. Only durable JSON survives.
        self.server.compact_temp.cleanup()
        del self.server.compact_sessions
        self.server.batch_locations={};self.server.paired_locations={}
        batch_store.init(self.server)
        for row in job['rows']:
            restored=paired_lab.read_session(self.server,row['session_id'])
            self.assertEqual(restored['public_dialogue'],snapshots[row['branch']]['session']['public_dialogue'])
        # Continue one additional turn from the restored checkpoint in both branches.
        job['status']='interrupted';job['options']['turns']=4
        for row in job['rows']:
            if row['branch']!='common':row.update(status='interrupted',target_turns=3)
        profile_batch.save(self.server,job)
        post(self.server,'/api/profile_batch/start',{'id':jid});self.assertEqual(self.wait(jid)['status'],'completed')
        spec=importlib.util.spec_from_file_location('compact_eval_data',Path(__file__).parents[1]/'eval/data.py')
        data=importlib.util.module_from_spec(spec);spec.loader.exec_module(data)
        selected,_=data.discover(Path(self.server.storage_dir).parent,storage_roots=[self.server.storage_dir],batches=[jid])
        docs,_=data.extract(Path(self.server.storage_dir).parent,selected)
        self.assertEqual(len(docs),2)
        self.assertEqual([d['total_turns'] for d in docs],[4,4])
        for row in profile_batch.read(self.server,jid)['rows']:
            if row['branch']=='common':continue
            doc=batch_store.read_document(folder/row['dialogue_file'])
            self.assertEqual(doc['session']['public_dialogue'][:6],snapshots[row['branch']]['session']['public_dialogue'])
            self.assertEqual([r['turn'] for r in doc['client_state']['records']],[1,2,3,4])
        sessions=self.get('/api/sessions')['sessions']
        self.assertEqual(len(sessions),3)
        sid=job['rows'][1]['session_id'];session=paired_lab.read_session(self.server,sid)
        events=self.get('/api/paired/events?session_id='+sid+'&attempt='+session['attempts'][0]['turn_id'])['events']
        self.assertTrue(events)

    def test_logger_keeps_tool_arguments_reasoning_and_failure(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'one.json';sid='compact_test'
            batch_store.register(self.server,sid,path)
            batch_store.atomic(path,{'schema':batch_store.SCHEMA,'session':{'session_id':sid},'client_state':None,'model_attempts':[]})
            log=batch_store.CompactTurnLog(self.server,{'session_id':sid,'actor':'client','step':1})
            log.append({'type':'request','payload':{'messages':[{'role':'user','content':'hi'}]}})
            for reasoning,args in [('생각','{"x":'),(' 중','1}')]:
                log.append({'type':'chunk','data':{'choices':[{'delta':{'reasoning_content':reasoning,
                    'tool_calls':[{'index':0,'function':{'arguments':args}}]}}]}})
            log.append({'type':'error','error':'server went away'})
            raw=json.loads(path.read_text());doc=batch_store.read_document(path)
            attempt=doc['model_attempts'][0];call=attempt['model_calls'][0]
            self.assertEqual(attempt['status'],'failed');self.assertEqual(call['reasoning'],'생각 중')
            self.assertEqual(call['tool_calls'][0]['function']['arguments'],'{"x":1}')
            self.assertNotIn('chunk',raw)

    def test_atomic_write_failure_keeps_previous_document(self):
        from unittest.mock import patch
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'one.json';batch_store.atomic(target,{'committed':1})
            before=target.read_bytes()
            with patch('storage.batch_store.os.replace',side_effect=OSError('disk error')):
                with self.assertRaises(OSError):batch_store.atomic(target,{'committed':2})
            self.assertEqual(target.read_bytes(),before)
            self.assertEqual(list(Path(directory).iterdir()),[target])

    def test_matrix_child_ids_do_not_collide_with_single_batch_same_second(self):
        from datetime import datetime,timezone
        from unittest.mock import patch
        body={'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
              'clients':['Q3cm'],'counselors':['P3rs','P3rs_followup'],
              'mode':'compare','compare_version':'Q3cm','counselor_version':'P3rs',
              'turns':3,'fork_turn':2,'concurrency':1,'retries':0}
        with patch('runtime.job_ids.datetime') as clock:
            clock.now.return_value=datetime(2026,11,13,9,0,0,tzinfo=timezone.utc)
            group=json.loads(post(self.server,'/api/batch_matrix/create',body))
            single=json.loads(post(self.server,'/api/profile_batch/create',body))
        self.assertNotIn(single['id'],group['batches'])
        self.assertEqual(len(set(group['batches'])),2)
        for child in group['batches']:
            self.assertEqual(profile_batch.read(self.server,child)['group_id'],group['id'])
        self.assertEqual(profile_batch.read(self.server,single['id'])['id'],single['id'])
