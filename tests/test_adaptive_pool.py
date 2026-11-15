import threading
import time
import unittest

from runtime.adaptive_pool import AdaptivePool
from runtime.cancellation import Cancelled


class AdaptivePoolTests(unittest.TestCase):
    def until(self, fn):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            if fn():return
            time.sleep(.01)
        self.fail('timed out')

    def test_grow_starts_pending_work_and_shrink_waits_for_checkpoint(self):
        pool=AdaptivePool(1);first=[threading.Event() for _ in range(3)];last=threading.Event()
        phases=[];lock=threading.Lock()
        def work(i):
            with pool.slot(lambda:False):
                with lock: phases.append((i,1))
                first[i].wait(5)
            with pool.slot(lambda:False):
                with lock: phases.append((i,2))
                last.wait(5)
            return i
        try:
            futures=[pool.submit(work,i) for i in range(3)]
            self.until(lambda:pool.snapshot()['active']==1)
            self.assertEqual(pool.snapshot()['queued'],2)
            pool.resize(3);self.until(lambda:pool.snapshot()['active']==3)
            pool.resize(1);self.assertTrue(pool.snapshot()['draining'])
            first[0].set();self.until(lambda:pool.snapshot()['active']==2)
            first[1].set();self.until(lambda:pool.snapshot()['active']==1)
            self.assertFalse(any(p==2 for _,p in phases))
            first[2].set();self.until(lambda:any(p==2 for _,p in phases))
            self.assertEqual(sum(p==2 for _,p in phases),1)
            self.assertEqual(pool.snapshot()['active'],1)
            last.set();self.assertEqual([f.result(3) for f in futures],[0,1,2])
        finally:
            for event in first:event.set()
            last.set();pool.__exit__(None,None,None)
        self.assertEqual(pool.snapshot()['workers'],0)

    def test_cancel_waiter_does_not_leak_admission(self):
        with AdaptivePool(2) as pool:
            cancel=threading.Event();entered=threading.Event();release=threading.Event()
            def holder():
                with pool.slot(cancel.is_set):entered.set();release.wait(3)
            a=pool.submit(holder);self.assertTrue(entered.wait(3))
            pool.resize(1)
            result=[]
            def waiter():
                try:
                    with pool.slot(cancel.is_set):pass
                except Cancelled:result.append('cancelled')
            t=threading.Thread(target=waiter);t.start()
            self.until(lambda:pool.snapshot()['waiting']==1)
            cancel.set();t.join(3);self.assertEqual(result,['cancelled'])
            self.assertEqual(pool.snapshot()['waiting'],0)
            release.set();a.result(3)

    def test_invalid_limits_and_future_exceptions(self):
        with AdaptivePool(1) as pool:
            for value in [0,-1,True,1.5,'2']:
                with self.assertRaises(ValueError):pool.resize(value)
            def broken():raise ValueError('test')
            with self.assertRaises(ValueError):pool.submit(broken).result(3)
            self.assertEqual(pool.submit(lambda:42).result(3),42)


if __name__=='__main__':unittest.main()
