"""Live, persistent batch endpoint pools; retry only uncommitted model responses.

Routing context is thread-local and never enters prompts, signatures or saved client state.
All children of a matrix use its routing file. Endpoint occupancy is shared app-wide.
"""
import copy
import json
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from tempfile import SpooledTemporaryFile
from urllib.error import HTTPError, URLError

from counselor.P1.runtime import write
from runtime.cancellation import Cancelled
from runtime.connection_settings import normalize_url

ACTIVE = ContextVar('batch_model_servers', default=None)
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def normalize(values, fallback=None):
    if values is None:
        values = [{'url': fallback, 'limit': 100}]
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise ValueError('모델 서버는 1~32개 지정하세요.')
    result = []
    for value in values:
        if isinstance(value, str): value = {'url': value}
        if not isinstance(value, dict): raise ValueError('모델 서버 형식을 확인하세요.')
        url = normalize_url(value.get('url'))
        limit = value.get('limit', 100)
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError('서버별 동시 호출 한도는 1~10000 정수입니다.')
        if any(r['url'] == url for r in result): raise ValueError('같은 모델 서버 주소가 중복되었습니다.')
        result.append({'url': url, 'limit': limit})
    return result


class Manager:
    def __init__(self, cooldown=5):
        self.cv = threading.Condition(threading.RLock())
        self.scopes = {}
        self.endpoints = {}
        self.cooldown = cooldown
        self.sequence = 0

    def scope(self, path, fallback):
        key = str(path)
        with self.cv:
            if key not in self.scopes:
                file = Path(path)
                data = json.loads(file.read_text()) if file.exists() else {'servers': normalize(fallback), 'revision': 0}
                data['servers'] = normalize(data['servers'])
                data['waiting'] = 0
                self.scopes[key] = data
            return key

    def state(self, url):
        return self.endpoints.setdefault(url, {'active': 0, 'failures': 0, 'successes': 0,
                                                'retry_at': 0, 'last_error': '', 'last_used': 0})

    def configure(self, key, values):
        rows = normalize(values)
        with self.cv:
            scope = self.scopes[key]
            previous = copy.deepcopy(scope['servers'])
            revision = scope['revision'] + 1
            data = {'servers': rows, 'revision': revision, 'updated_at': datetime.now(timezone.utc).isoformat()}
            write(Path(key), json.dumps(data, ensure_ascii=False, indent=2))
            scope.update(data)
            self.audit(key, 'configuration', previous=previous, servers=rows, revision=revision)
            self.cv.notify_all()
        return self.snapshot(key)

    def audit(self, key, event, **data):
        # Compact dialogues already retain call transport provenance. Keep only
        # configuration/failure audit rows outside the dialogue documents.
        if 'batches' in Path(key).parts and event in ('request','success'):
            return
        row = {'time': datetime.now(timezone.utc).isoformat(), 'event': event, **data}
        with self.cv:
            path = Path(key).with_name('model_server_events.jsonl')
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as out:
                out.write(json.dumps(row, ensure_ascii=False) + '\n')

    def snapshot(self, key):
        with self.cv:
            scope = self.scopes[key]
            rows = []
            for row in scope['servers']:
                state = self.state(row['url'])
                retry = max(0, state['retry_at'] - time.monotonic())
                rows.append({**row, **{k: state[k] for k in ('active', 'failures', 'successes', 'last_error')},
                             'retry_in': round(retry, 1), 'status': 'cooldown' if retry else 'busy' if state['active'] >= row['limit'] else 'available'})
            return {'servers': rows, 'revision': scope['revision'], 'waiting': scope['waiting'],
                    'all_unavailable': bool(rows) and all(r['status'] == 'cooldown' for r in rows)}

    def acquire(self, key, cancelled, emit):
        waiting = False
        try:
            while True:
                if cancelled(): raise Cancelled('모델 서버 대기 중 생성 중단')
                with self.cv:
                    now = time.monotonic()
                    candidates = [r for r in self.scopes[key]['servers']
                                  if self.state(r['url'])['retry_at'] <= now and self.state(r['url'])['active'] < r['limit']
                                  and (not self.state(r['url'])['last_error'] or self.state(r['url'])['active'] == 0)]
                    if candidates:
                        row = min(candidates, key=lambda r: (self.state(r['url'])['active']/r['limit'], self.state(r['url'])['last_used']))
                        state = self.state(row['url']); state['active'] += 1
                        self.sequence += 1; state['last_used'] = self.sequence
                        return row['url']
                    if not waiting:
                        self.scopes[key]['waiting'] += 1; waiting = True
                        first = True
                    else: first = False
                # Never call the batch/log callback while holding the routing lock.
                if first: emit('model_server_wait', message='사용 가능한 모델 서버 대기 중')
                with self.cv: self.cv.wait(.25)
        finally:
            if waiting:
                with self.cv: self.scopes[key]['waiting'] -= 1

    def release(self, url, error=None, success=False):
        with self.cv:
            state = self.state(url); state['active'] -= 1
            if error is not None:
                state.update(failures=state['failures']+1, last_error=str(error)[:500], retry_at=time.monotonic()+self.cooldown)
            elif success:
                state.update(successes=state['successes']+1, last_error='', retry_at=0)
            self.cv.notify_all()

    def preserve_partial(self, key, info, buffer):
        if not buffer.tell(): return None
        target = Path(key).parent / 'model_call_failures' / (info['call_id']+'_'+str(info['attempt'])+'.partial')
        target.parent.mkdir(parents=True, exist_ok=True)
        buffer.seek(0)
        with target.open('wb') as out:
            while True:
                chunk = buffer.read(65536)
                if not chunk: break
                out.write(chunk)
        return str(target)

    def request(self, key, config, path, payload, timeout, raw, cancelled, emit, metadata):
        call_id = uuid.uuid4().hex
        attempt = 0
        while True:
            url = self.acquire(key, cancelled, emit); attempt += 1
            info = {**metadata, 'call_id': call_id, 'attempt': attempt, 'url': url,
                    'path': path, 'model': (payload or {}).get('model', config.get('model'))}
            buffer = SpooledTemporaryFile(max_size=2*1024*1024, mode='w+b')
            transport_error = None; success = False
            try:
                self.audit(key, 'request', **info); emit('model_server_request', **info)
                routed = {**config, 'vllm_url': url}
                # Bound unavailable-header waits; restore the normal read timeout after headers.
                with raw(routed, path, payload, min(timeout or config.get('timeout_seconds', 180), 30)) as response:
                    try: response.fp.raw._sock.settimeout(timeout or config.get('timeout_seconds', 180))
                    except AttributeError: pass
                    streaming = bool((payload or {}).get('stream'))
                    done = False
                    if streaming:
                        for line in response:
                            if cancelled(): raise Cancelled('모델 호출 중 생성 중단')
                            buffer.write(line)
                            if line.strip() == b'data: [DONE]':
                                done = True; break
                            if line.startswith(b'data:'):
                                try: chunk = json.loads(line[5:])
                                except (ValueError, UnicodeError): chunk = None
                                if isinstance(chunk, dict) and chunk.get('error'):
                                    raise ValueError('모델 오류 응답: '+str(chunk['error']))
                        if not done: raise ConnectionError('모델 응답 스트림이 완료 전에 끊겼습니다.')
                    else:
                        while True:
                            if cancelled(): raise Cancelled('모델 호출 중 생성 중단')
                            chunk = response.read(65536)
                            if not chunk: break
                            buffer.write(chunk)
                if cancelled(): raise Cancelled('모델 호출 중 생성 중단')
                success = True
                self.audit(key, 'success', **info); emit('model_server_success', **info)
                buffer.seek(0)
                return buffer
            except (OSError, HTTPException) as exc:
                if isinstance(exc, HTTPError) and exc.code not in TRANSIENT_STATUS:
                    self.audit(key, 'rejected', **info, error=str(exc)); raise
                transport_error = exc
                partial = self.preserve_partial(key, info, buffer)
                self.audit(key, 'retry', **info, error=str(exc), partial_response=partial)
                emit('model_server_retry', **info, error=str(exc))
            except (Cancelled, ValueError) as exc:
                partial = self.preserve_partial(key, info, buffer)
                self.audit(key, 'cancelled' if isinstance(exc, Cancelled) else 'rejected',
                           **info, error=str(exc), partial_response=partial)
                raise
            finally:
                self.release(url, error=transport_error, success=success)
                if not success: buffer.close()


@contextmanager
def bind(manager, key, cancelled, emit, **metadata):
    token = ACTIVE.set((manager, key, cancelled, emit, metadata))
    try: yield
    finally: ACTIVE.reset(token)


def routed(config, path, payload, timeout, raw):
    context = ACTIVE.get()
    if context is None or path not in ('/v1/chat/completions', '/v1/completions', '/tokenize', '/detokenize'):
        return raw(config, path, payload, timeout)
    manager, key, cancelled, emit, metadata = context
    return manager.request(key, config, path, payload, timeout, raw, cancelled, emit, metadata)
