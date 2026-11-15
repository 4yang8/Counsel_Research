"""Small throttled terminal progress bars; no shared-filesystem polling."""
import sys
import time


class Progress:
    def __init__(self, label, total, unit='개', stream=None):
        self.label, self.total, self.unit = label, max(0, total), unit
        self.stream = stream or sys.stdout
        self.started = time.monotonic()
        self.last = 0
        self.done = 0
        self.closed = False
        self.update(0, force=True)

    def update(self, done, detail='', force=False):
        self.done = done
        now = time.monotonic()
        if not force and now-self.last < (0.25 if self.stream.isatty() else 5):
            return
        self.last = now
        ratio = min(1, done/self.total) if self.total else 1
        filled = int(ratio*24)
        bar = '#' * filled + '-' * (24-filled)
        if self.unit=='bytes':
            divisor,label=(1048576,'MiB') if self.total>=1048576 else (1024,'KiB')
            amount=f'{done/divisor:.1f}/{self.total/divisor:.1f} {label}'
        else:amount=f'{done}/{self.total}{self.unit}'
        line = f'{self.label} [{bar}] {ratio*100:5.1f}% {amount} | {int(now-self.started)}초 {detail}'
        self.stream.write(('\r\033[K' if self.stream.isatty() else '')+line+('' if self.stream.isatty() else '\n'))
        self.stream.flush()

    def close(self, detail='', complete=True):
        if self.closed:
            return
        self.update(self.total if complete else self.done, detail, force=True)
        if self.stream.isatty():
            self.stream.write('\n'); self.stream.flush()
        self.closed = True


def read_json_progress(path, label='평가 직전 입력 읽기'):
    import json
    path = __import__('pathlib').Path(path)
    bar = Progress(label, path.stat().st_size, 'bytes')
    parts = []
    try:
        with path.open('rb') as stream:
            while data := stream.read(1024*1024):
                parts.append(data); bar.update(bar.done+len(data))
        value = json.loads(b''.join(parts))
        bar.close('JSON 해석 완료')
        return value
    except BaseException:
        bar.close('중단', complete=False)
        raise
