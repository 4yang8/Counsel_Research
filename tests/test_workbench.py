"""Matrix scheduling and web evaluation integration, without paid LLM calls."""
import copy
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from test_lab import fixture, close, post, ROOT
from test_cm_rs_variants import VariantModel
from runtime import profile_batch, batch_matrix, evaluation_jobs, job_ids


def workbench_fixture():
    server,model,temp=fixture(model_handler=VariantModel)
    target=Path(temp.name)/'eval'
    shutil.copytree(ROOT/'eval',target,ignore=shutil.ignore_patterns('results','web_jobs','__pycache__'))
    shutil.copytree(ROOT/'frontend/fonts',Path(temp.name)/'frontend/fonts',dirs_exist_ok=True)
    server.eval_patch=patch.object(evaluation_jobs,'EVAL',target)
    server.eval_patch.start()
    return server,model,temp


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        VariantModel.fail_review=False
        self.server,self.model,self.temp=workbench_fixture()
    def tearDown(self):
        for gid,worker in self.server.matrix_workers.items():
            batch_matrix.stop(self.server,gid);worker['thread'].join(15)
        for worker in self.server.batch_workers.values():
            worker['flag'].set();worker['thread'].join(15)
        for p in (evaluation_jobs.EVAL/'web_jobs').glob('*/job.json'):
            status=evaluation_jobs.read(p.parent.name)
            if status['status'] in ('running','starting','stopping'):
                (p.parent/'stop').touch()
        self.server.eval_patch.stop()
        close(self.server,self.model,self.temp)
    def get(self,path): return json.loads(urlopen(f'http://127.0.0.1:{self.server.server_port}'+path).read())
    def send(self,path,body): return json.loads(post(self.server,path,body))
    def body(self,**extra):
        return {'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
                'clients':['Q3cm','Q3cm_split'],'counselors':['P3rs','P3rs_sub_gate'],
                'turns':3,'fork_turn':2,'concurrency':2,'retries':0,**extra}
    def wait(self,path,seconds=60):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            data=self.get(path)
            if data['status'] not in ('starting','running','stopping'): return data
            time.sleep(.1)
        self.fail('timeout: '+str(data))
    def generate(self,**extra):
        group=self.send('/api/batch_matrix/create',self.body(**extra))
        self.send('/api/batch_matrix/start',{'id':group['id']})
        return self.wait('/api/batch_matrix/job?id='+group['id'])

    def test_cartesian_product_shares_global_capacity_and_preserves_settings(self):
        lock=threading.Lock();current=0;peak=0
        original=profile_batch.advance
        def measured(*args,**kwargs):
            nonlocal current,peak
            with lock: current+=1;peak=max(peak,current)
            try:
                time.sleep(.02)
                return original(*args,**kwargs)
            finally:
                with lock: current-=1
        with patch.object(profile_batch,'advance',measured): group=self.generate()
        self.assertEqual(group['status'],'completed',group)
        self.assertEqual(peak,2)
        self.assertEqual(len(group['children']),4)
        self.assertEqual(len(set(c['id'] for c in group['children'])),4)
        self.assertEqual({(c['client'],c['counselor']) for c in group['children']},
                         {(c,s) for c in ['Q3cm','Q3cm_split'] for s in ['P3rs','P3rs_sub_gate']})
        self.assertEqual(group['turn_percent'],100)
        for child in group['children']:
            self.assertRegex(child['id'],r'^\d{4}_\d{6}(?:_\d+)?(?:__\d+)?$')
            job=profile_batch.read(self.server,child['id'])
            self.assertEqual(job['options']['fork_turn'],2)
            self.assertEqual(job['options']['turns'],3)
            self.assertEqual(job['group_id'],group['id'])
            self.assertIn('counselor_system_prompt',job['request'])

    def test_invalid_matrix_is_rejected_before_any_jobs_created(self):
        with self.assertRaises(HTTPError): self.send('/api/batch_matrix/create',self.body(clients=['Q3cm','missing']))
        self.assertEqual(list((self.server.storage_dir/'batches').glob('*/*/job.json')),[])
        with self.assertRaises(HTTPError): self.send('/api/batch_matrix/create',self.body(fork_turn=99))
        self.assertEqual(list((self.server.storage_dir/'batches').glob('*/batch.json')),[])

    def test_matrix_stop_resume_and_no_independent_child_restart(self):
        original=profile_batch.advance
        def slow(*a,**k): time.sleep(.1);return original(*a,**k)
        with patch.object(profile_batch,'advance',slow):
            group=self.send('/api/batch_matrix/create',self.body(turns=4))
            self.send('/api/batch_matrix/start',{'id':group['id']})
            time.sleep(.15)
            self.send('/api/batch_matrix/stop',{'id':group['id']})
            stopped=self.wait('/api/batch_matrix/job?id='+group['id'])
        self.assertEqual(stopped['status'],'cancelled')
        with self.assertRaises(HTTPError): self.send('/api/profile_batch/start',{'id':group['batches'][0]})
        self.send('/api/batch_matrix/start',{'id':group['id']})
        done=self.wait('/api/batch_matrix/job?id='+group['id'])
        self.assertEqual(done['status'],'completed',done)

    def test_stop_all_includes_unselected_groups_and_standalone(self):
        args = self.body(clients=['Q3cm'], counselors=['P3rs'], turns=3)
        groups = [self.send('/api/batch_matrix/create', args)['id'] for _ in range(2)]
        single = self.send('/api/profile_batch/create', dict(args, mode='compare', compare_version='Q3cm'))['id']
        release = threading.Event()
        advance = profile_batch.advance

        def wait_before_advance(*a, **kw):
            release.wait(15)
            return advance(*a, **kw)

        with patch.object(profile_batch, 'advance', wait_before_advance):
            try:
                for gid in groups:
                    self.send('/api/batch_matrix/start', {'id':gid})
                self.send('/api/profile_batch/start', {'id':single})
                expected = {'groups':sorted(groups), 'standalone':[single]}
                self.assertEqual(self.get('/api/batch_matrix/activity'), expected)
                self.assertEqual(self.send('/api/batch_matrix/stop_all', {}), expected)
            finally:
                release.set()
            for gid in groups:
                self.assertEqual(self.wait('/api/batch_matrix/job?id='+gid)['status'], 'cancelled')
            self.assertEqual(self.wait('/api/profile_batch/job?id='+single)['status'], 'cancelled')
        self.assertEqual(self.get('/api/batch_matrix/activity'), {'groups':[], 'standalone':[]})

    def test_eval_prepare_real_cli_graphs_and_target_freezing(self):
        group=self.generate(clients=['Q3cm'],counselors=['P3rs'])
        self.assertEqual(group['status'],'completed')
        bid=group['batches'][0]
        options=self.get('/api/evaluation/options')
        self.assertTrue(next(r for r in options['batches'] if r['id']==bid)['eligible'])
        job=self.send('/api/evaluation/create',{'selection':'latest','clients':['Q3cm'],'counselors':['P3rs'],
                                               'prepare_only':True,'workers':3,'repeats':2,'evaluation_area':1})
        done=self.wait('/api/evaluation/job?id='+job['id'])
        self.assertEqual(done['status'],'completed',done.get('log'))
        self.assertEqual(done['estimated_tasks'],8)
        self.assertRegex(done['result_id'],r'^\d{8}_\d{6}_평가영역1(?:_\d+)?$')
        self.assertTrue(any(a['name']=='평가대상.md' for a in done['artifacts']))
        self.assertEqual(done['config']['workers'],3)
        pictures=[a for a in done['artifacts'] if a['name'].endswith('.png')]
        self.assertEqual(len(pictures),7)
        self.assertTrue(any(a['name'].startswith('figures_조합별/') for a in pictures))
        self.assertTrue(any('내면과_발화의_불일치' in a['name'] for a in pictures))
        for a in pictures:
            with urlopen(f'http://127.0.0.1:{self.server.server_port}'+a['url']) as response:
                self.assertEqual(response.headers['Content-Type'],'image/png')
                self.assertTrue(response.read().startswith(b'\x89PNG'))
        self.assertEqual([b['id'] for b in done['batches']],[bid])
        raw=evaluation_jobs.json_read(evaluation_jobs.path(job['id'])/'job.json')
        self.assertIn('--storage-root',raw['command'])
        manifest=evaluation_jobs.json_read(evaluation_jobs.EVAL/'results'/raw['result_id']/'manifest.json')
        self.assertEqual(len(manifest['tasks']),8)
        self.assertFalse((evaluation_jobs.EVAL/'results'/raw['result_id']/'judgments').exists())
        with self.assertRaises(HTTPError): self.get('/api/evaluation/artifact?id='+job['id']+'&file=../config.json')
        with patch.object(evaluation_jobs,'launch',side_effect=lambda j:j):
            resumed=evaluation_jobs.resume(job['id'],{'workers':4})
        self.assertIn('--resume',resumed['command']);self.assertEqual(resumed['command'][-1],'4')

    def test_area2_prepare_freezes_shared_anchor_dependencies(self):
        group=self.generate(clients=['Q3cm'],counselors=['P3rs'])
        job=self.send('/api/evaluation/create',{'selection':'explicit','batches':group['batches'],
                        'evaluation_area':2,'prepare_only':True,'workers':2,'repeats':1})
        done=self.wait('/api/evaluation/job?id='+job['id'])
        self.assertEqual(done['status'],'completed',done.get('log'))
        self.assertEqual(done['estimated_tasks'],3)
        pictures=[a for a in done['artifacts'] if a['name'].endswith('.png')]
        self.assertEqual(len(pictures),5)
        manifest=evaluation_jobs.json_read(evaluation_jobs.EVAL/'results'/done['result_id']/'manifest.json')
        anchors=[t for t in manifest['tasks'] if t['kind']=='anchors']
        tracks=[t for t in manifest['tasks'] if t['kind']=='trajectory']
        self.assertEqual(len(anchors),1);self.assertEqual(len(tracks),2)
        self.assertEqual({t['depends_on'] for t in tracks},{anchors[0]['id']})

    def test_area3_prepare_exposes_all_axes_and_guides(self):
        group=self.generate(clients=['Q3cm'],counselors=['P3rs'])
        job=self.send('/api/evaluation/create',{'selection':'explicit','batches':group['batches'],
                        'evaluation_area':3,'prepare_only':True,'workers':2,'repeats':1})
        done=self.wait('/api/evaluation/job?id='+job['id'],seconds=100)
        self.assertEqual(done['status'],'completed',done.get('log'))
        self.assertEqual(done['estimated_tasks'],7)
        self.assertIn('평가영역3',done['result_id'])
        self.assertEqual(len([a for a in done['artifacts'] if a['name'].endswith('.png')]),20)
        guide=next(a for a in done['artifacts'] if a['name']=='평가해석안내.md')
        with urlopen(f'http://127.0.0.1:{self.server.server_port}'+guide['url']) as response:
            self.assertIn('가설과의 관계',response.read().decode())
        manifest=evaluation_jobs.json_read(evaluation_jobs.EVAL/'results'/done['result_id']/'manifest.json')
        from collections import Counter
        self.assertEqual(Counter(t['kind'] for t in manifest['tasks']),
                         {'a3_seeds':1,'a3_process':2,'a3_counselor':2,'a3_traits':2})

    def test_core_prepare_exposes_six_axes_and_shared_tasks(self):
        group=self.generate(clients=['Q3cm'],counselors=['P3rs'])
        job=self.send('/api/evaluation/create',{'selection':'explicit','batches':group['batches'],
                        'evaluation_area':4,'prepare_only':True,'workers':2,'repeats':1})
        done=self.wait('/api/evaluation/job?id='+job['id'],seconds=100)
        self.assertEqual(done['status'],'completed',done.get('log'))
        self.assertEqual(done['estimated_tasks'],3)
        self.assertIn('핵심평가영역',done['result_id'])
        self.assertEqual(len([a for a in done['artifacts'] if a['name'].endswith('.png')]),7)
        manifest=evaluation_jobs.json_read(evaluation_jobs.EVAL/'results'/done['result_id']/'manifest.json')
        from collections import Counter
        self.assertEqual(Counter(t['kind'] for t in manifest['tasks']),{'core_anchors':1,'core_trajectory':2})
        guide=next(a for a in done['artifacts'] if a['name']=='평가해석안내.md')
        with urlopen(f'http://127.0.0.1:{self.server.server_port}'+guide['url']) as response:
            self.assertIn('가설과의 관계',response.read().decode())

    def test_real_prepare_is_public_only_and_has_no_dependencies(self):
        group=self.generate(clients=['Q3cm'],counselors=['P3rs'])
        job=self.send('/api/evaluation/create',{'selection':'explicit','batches':group['batches'],
                        'evaluation_area':'real','prepare_only':True,'workers':2,'repeats':1})
        done=self.wait('/api/evaluation/job?id='+job['id'],seconds=100)
        self.assertEqual(done['status'],'completed',done.get('log'))
        self.assertEqual(done['estimated_tasks'],2)
        self.assertIn('real평가영역',done['result_id'])
        self.assertEqual(len([a for a in done['artifacts'] if a['name'].endswith('.png')]),8)
        manifest=evaluation_jobs.json_read(evaluation_jobs.EVAL/'results'/done['result_id']/'manifest.json')
        self.assertEqual(len(manifest['tasks']),2)
        self.assertTrue(all(t['kind']=='real' and 'depends_on' not in t for t in manifest['tasks']))
        self.assertEqual(set(manifest['prompts']),{'common','real'})

    def test_new_whole_dialogue_areas_prepare_through_web(self):
        group = self.generate(clients=['Q3cm'],counselors=['P3rs'])
        for area,total in [('area5',14),('area6',12)]:
            with self.subTest(area=area):
                job = self.send('/api/evaluation/create',dict(selection='explicit',batches=group['batches'],
                    evaluation_area=area,repeats=3,prepare_only=True))
                done = self.wait('/api/evaluation/job?id='+job['id'],seconds=100)
                self.assertEqual(done['status'],'completed',done.get('log'))
                self.assertEqual(done['estimated_tasks'],total)
                self.assertEqual(done['progress']['total'],total)
                if area=='area6':
                    files = {a['name'] for a in done['artifacts']}
                    self.assertTrue({'summary.csv','pair_details.csv','report.md'} <= files)

    def test_latest_is_per_pair_and_explicit_rejects_incomplete(self):
        rows=[{'id':'new','eligible':True,'client':'Q3cm','counselor':'P3rs'},
              {'id':'old','eligible':True,'client':'Q3cm','counselor':'P3rs'},
              {'id':'failed','eligible':False,'client':'Q3cm_split','counselor':'P3rs'}]
        self.assertEqual([r['id'] for r in evaluation_jobs.choose(rows,{'clients':['Q3cm'],'counselors':['P3rs']})],['new'])
        self.assertEqual(len(evaluation_jobs.choose(rows,{'selection':'explicit','batches':['new','old']})),2)
        with self.assertRaises(ValueError): evaluation_jobs.choose(rows,{'selection':'explicit','batches':['failed']})
        with self.assertRaises(ValueError): evaluation_jobs.choose(rows,{'clients':['Q3cm_split'],'counselors':['P3rs']})


class DurableWorkerTests(unittest.TestCase):
    def test_time_ids_are_reserved_and_keep_legacy_batch_access(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            with patch('runtime.job_ids.datetime') as clock:
                clock.now.return_value=datetime(2026,11,12,9,11,23)
                self.assertEqual(job_ids.reserve(p),'1112_091123')
                self.assertEqual(job_ids.reserve(p),'1112_091123_02')
            self.assertFalse(job_ids.valid('../1112_091123'))

    def test_stop_terminates_cli_and_descendant_and_records_cancelled(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);pidfile=p/'child.pid'
            script="import subprocess,sys,time; from pathlib import Path; c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); Path(sys.argv[1]).write_text(str(c.pid)); time.sleep(120)"
            (p/'job.json').write_text(json.dumps({'command':[sys.executable,'-c',script,str(pidfile)],'cwd':td}))
            proc=subprocess.Popen([sys.executable,str(ROOT/'eval/web_worker.py'),td])
            try:
                deadline=time.monotonic()+10
                while not pidfile.exists() and time.monotonic()<deadline: time.sleep(.05)
                self.assertTrue(pidfile.exists())
                child=int(pidfile.read_text());(p/'stop').touch();proc.wait(timeout=10)
                self.assertEqual(json.loads((p/'execution.json').read_text())['status'],'cancelled')
                deadline=time.monotonic()+2
                while evaluation_jobs.process_token(child) and time.monotonic()<deadline: time.sleep(.05)
                self.assertIsNone(evaluation_jobs.process_token(child))
            finally:
                if proc.poll() is None: (p/'stop').touch();proc.wait(timeout=10)


if __name__=='__main__': unittest.main()
