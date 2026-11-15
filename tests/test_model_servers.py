import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError

from runtime.model_servers import Manager, normalize
from runtime.cancellation import Cancelled

A='http://127.0.0.1:19101/v1'
B='http://127.0.0.1:19102/v1'
COMPLETE=b'data: {"choices":[]}\n\ndata: [DONE]\n\n'


class ModelServerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager=Manager(cooldown=.05)
        self.path=Path(self.temp.name)/'model_servers.json'
        self.key=self.manager.scope(self.path,[{'url':A,'limit':1}])
        self.cancel=threading.Event()
        self.events=[]

    def call(self,raw):
        with self.manager.request(self.key,{'model':'test','timeout_seconds':1},'/v1/chat/completions',
                                  {'model':'test','stream':True},None,raw,self.cancel.is_set,
                                  lambda kind,**data:self.events.append((kind,data)),{}) as response:
            return response.read()

    def until(self,condition):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            if condition():return
            time.sleep(.01)
        self.fail('condition timed out')

    def background(self,fn):
        result=[]
        def run():
            try:result.append(fn())
            except BaseException as exc:result.append(exc)
        thread=threading.Thread(target=run,daemon=True);thread.start()
        self.addCleanup(self.cancel.set)
        return thread,result

    def test_failed_partial_response_is_discarded_and_retried(self):
        self.manager.configure(self.key,[A,B]);calls=[]
        def raw(config,*args):
            calls.append(config['vllm_url'])
            return io.BytesIO(b'data: {"partial":"must not escape"}\n\n' if config['vllm_url']==A else COMPLETE)
        data=self.call(raw)
        self.assertNotIn(b'partial',data)
        self.assertEqual(calls,[A,B])
        self.assertEqual(self.manager.snapshot(self.key)['servers'][0]['failures'],1)
        self.assertTrue(any(kind=='model_server_retry' for kind,_ in self.events))
        partials=list((self.path.parent/'model_call_failures').glob('*.partial'))
        self.assertEqual(len(partials),1)
        self.assertIn(b'must not escape',partials[0].read_bytes())

    def test_all_down_waits_and_live_add_unblocks_without_restart(self):
        def raw(config,*args):
            if config['vllm_url']==A:raise ConnectionRefusedError('offline')
            return io.BytesIO(COMPLETE)
        thread,result=self.background(lambda:self.call(raw))
        self.until(lambda:self.manager.snapshot(self.key)['waiting']==1)
        self.assertTrue(thread.is_alive())
        self.manager.configure(self.key,[A,B])
        thread.join(3)
        self.assertFalse(thread.is_alive());self.assertIsInstance(result[0],bytes)
        restored=Manager();key=restored.scope(self.path,[A])
        self.assertEqual([r['url'] for r in restored.snapshot(key)['servers']],[A,B])

    def test_recovery_at_same_address_automatically_retries(self):
        online=threading.Event()
        def raw(*args):
            if not online.is_set():raise TimeoutError('offline')
            return io.BytesIO(COMPLETE)
        thread,result=self.background(lambda:self.call(raw))
        self.until(lambda:self.manager.snapshot(self.key)['waiting']==1)
        online.set();thread.join(3)
        self.assertIsInstance(result[0],bytes)
        self.assertEqual(self.manager.snapshot(self.key)['servers'][0]['last_error'],'')

    def test_wait_can_be_cancelled_without_available_server(self):
        def raw(*args):raise ConnectionRefusedError('offline')
        thread,result=self.background(lambda:self.call(raw))
        self.until(lambda:self.manager.snapshot(self.key)['waiting']==1)
        self.cancel.set();thread.join(3)
        self.assertIsInstance(result[0],Cancelled)
        self.assertEqual(self.manager.snapshot(self.key)['waiting'],0)
        self.assertEqual(self.manager.snapshot(self.key)['servers'][0]['active'],0)

    def test_occupancy_limits_are_shared_across_jobs_and_removal_drains(self):
        self.manager.configure(self.key,[{'url':A,'limit':1},{'url':B,'limit':2}])
        other=self.manager.scope(Path(self.temp.name)/'other.json',[{'url':A,'limit':1},{'url':B,'limit':2}])
        emit=lambda *args,**kwargs:None
        first=self.manager.acquire(self.key,self.cancel.is_set,emit)
        second=self.manager.acquire(other,self.cancel.is_set,emit)
        third=self.manager.acquire(self.key,self.cancel.is_set,emit)
        self.assertEqual([first,second,third],[A,B,B])
        thread,result=self.background(lambda:self.manager.acquire(other,self.cancel.is_set,emit))
        self.until(lambda:self.manager.snapshot(other)['waiting']==1)
        self.manager.configure(self.key,[B])
        self.manager.release(A,success=True)
        thread.join(3);self.assertEqual(result,[A])
        self.manager.release(A,success=True);self.manager.release(B,success=True);self.manager.release(B,success=True)
        self.assertEqual(self.manager.acquire(self.key,self.cancel.is_set,emit),B)
        self.manager.release(B,success=True)

    def test_bad_payload_and_model_error_do_not_retry_forever(self):
        calls=[]
        def raw(*args):
            calls.append(True);raise HTTPError(A,400,'invalid schema',{},None)
        with self.assertRaises(HTTPError):self.call(raw)
        self.assertEqual(len(calls),1)
        with self.assertRaises(ValueError):self.call(lambda *args:io.BytesIO(b'data: {"error":"bad model"}\n\n'))
        self.assertEqual(self.manager.snapshot(self.key)['servers'][0]['active'],0)

    def test_validation_and_audit_history(self):
        for rows in [[],[A,A],[{'url':A,'limit':0}],[{'url':A,'limit':True}],['file:///tmp/test']]:
            with self.subTest(rows=rows),self.assertRaises(ValueError):normalize(rows)
        self.manager.configure(self.key,[A,B]);self.manager.configure(self.key,[B])
        events=[json.loads(line) for line in self.path.with_name('model_server_events.jsonl').read_text().splitlines()]
        self.assertEqual(events[-1]['previous'],normalize([A,B]))
        self.assertEqual(events[-1]['servers'],normalize([B]))


if __name__=='__main__':unittest.main()
