"""Resizable session workers with fair admission at durable utterance boundaries."""
from collections import deque
from concurrent.futures import Future
from contextlib import contextmanager
import threading

from runtime.cancellation import Cancelled


class AdaptivePool:
    def __init__(self, limit):
        self.cv = threading.Condition()
        self.limit = limit
        self.workers = set()
        self.queue = deque()
        self.running = 0
        self.active = 0
        self.waiters = deque()
        self.closing = False

    def _grow(self):
        target = min(self.limit, self.running + len(self.queue))
        while len(self.workers) < target:
            thread = threading.Thread(target=self._worker, daemon=True)
            self.workers.add(thread)
            try: thread.start()
            except BaseException:
                self.workers.remove(thread)
                raise

    def resize(self, limit):
        if type(limit) is not int or limit < 1:
            raise ValueError('동시생성 수는 1 이상의 정수입니다.')
        with self.cv:
            self.limit = limit
            if not self.closing: self._grow()
            self.cv.notify_all()

    def submit(self, fn, *args, **kwargs):
        with self.cv:
            if self.closing: raise RuntimeError('이미 종료된 실행 풀입니다.')
            future = Future()
            self.queue.append((future, fn, args, kwargs))
            self._grow()
            self.cv.notify_all()
            return future

    def _worker(self):
        me = threading.current_thread()
        while True:
            with self.cv:
                while True:
                    if len(self.workers) > self.limit or (self.closing and not self.queue):
                        self.workers.remove(me)
                        self.cv.notify_all()
                        return
                    if self.queue:
                        future, fn, args, kwargs = self.queue.popleft()
                        self.running += 1
                        break
                    self.cv.wait()
            try:
                if future.set_running_or_notify_cancel():
                    try: future.set_result(fn(*args, **kwargs))
                    except BaseException as exc: future.set_exception(exc)
            finally:
                with self.cv:
                    self.running -= 1
                    self.cv.notify_all()

    @contextmanager
    def slot(self, cancelled, on_wait=lambda: None):
        ticket = object()
        admitted = False
        announced = False
        with self.cv: self.waiters.append(ticket)
        try:
            while True:
                if cancelled(): raise Cancelled('동시생성 한도 대기 중 중단')
                with self.cv:
                    if self.waiters[0] is ticket and self.active < self.limit:
                        self.waiters.popleft()
                        self.active += 1
                        admitted = True
                        self.cv.notify_all()
                        break
                # Callbacks may take the batch lock: never hold the pool lock here.
                if not announced:
                    on_wait(); announced = True
                with self.cv: self.cv.wait(.1)
            yield
        finally:
            with self.cv:
                if admitted: self.active -= 1
                else: self.waiters.remove(ticket)
                self.cv.notify_all()

    def snapshot(self):
        with self.cv:
            return {'limit': self.limit, 'active': self.active, 'waiting': len(self.waiters),
                    'queued': len(self.queue), 'workers': len(self.workers),
                    'draining': self.active > self.limit}

    def __enter__(self): return self

    def __exit__(self, *args):
        with self.cv:
            self.closing = True
            self.cv.notify_all()
            while self.workers: self.cv.wait()
