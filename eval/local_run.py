#!/usr/bin/env python3
"""Stage frozen evaluation inputs on an allocated node, judge locally, collect once."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid

import run as runner
from data import read, write
from progress import Progress
from output_layout import reserve_run

HERE=Path(__file__).resolve().parent
SOURCE_ROOT=HERE.parent
LOCAL_DEFAULT='/local-data/user-data/sjyang114/counsel-eval'
LOCAL_FS={'xfs','ext4','ext3','ext2','btrfs','tmpfs','zfs'}


def private_dir(path):
    path=Path(path)
    path.mkdir(parents=True,exist_ok=True,mode=0o700)
    if path.stat().st_uid!=os.getuid():
        raise ValueError('로컬 작업 경로의 소유자를 확인하세요: '+str(path))
    path.chmod(0o700)
    return path


def check_node(local_root):
    host=socket.gethostname().split('.')[0]
    if 'login' in host.lower():
        raise ValueError('로그인 노드에서는 실행하지 않습니다. 할당 노드 터미널에서 run.sh를 실행하세요.')
    username=pwd.getpwuid(os.getuid()).pw_name
    rows=subprocess.run(['squeue','-h','-u',username,'-t','RUNNING','-o','%N'],
                        check=True,capture_output=True,text=True,timeout=15).stdout.splitlines()
    allocated=set()
    for row in set(rows):
        allocated.update(subprocess.run(['scontrol','show','hostnames',row.strip()],check=True,
                         capture_output=True,text=True,timeout=15).stdout.splitlines())
    if host not in allocated:
        raise ValueError(f'{host}는 현재 사용자의 실행 중인 Slurm 할당 노드가 아닙니다.')
    probe=Path(local_root).resolve()
    while not probe.exists(): probe=probe.parent
    fs=subprocess.run(['findmnt','-n','-o','FSTYPE','-T',str(probe)],check=True,
                      capture_output=True,text=True,timeout=10).stdout.strip()
    if fs not in LOCAL_FS:
        raise ValueError(f'노드 로컬 파일시스템이 필요합니다: {probe} ({fs})')
    return host


@contextmanager
def lock(path):
    with Path(path).open('a') as stream:
        try: fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError('같은 평가가 이미 실행/회수 중입니다: '+str(path))
        yield


def copy_files(pairs,label):
    """Sequential streaming, per-file atomic replace; never follows result symlinks."""
    pairs=list(pairs)
    sizes=[s.stat().st_size for s,d in pairs]
    bar=Progress(label,sum(sizes),'bytes')
    copied=[]
    try:
        for (source,dest),expected in zip(pairs,sizes):
            if source.is_symlink(): raise ValueError('복사 대상 심볼릭 링크는 허용하지 않습니다: '+str(source))
            dest.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            temporary=dest.with_name(dest.name+'.copy-'+uuid.uuid4().hex[:8])
            digest=hashlib.sha256();size=0
            try:
                with source.open('rb') as inp, temporary.open('xb') as out:
                    while chunk:=inp.read(1024*1024):
                        out.write(chunk);digest.update(chunk);size+=len(chunk)
                        bar.update(bar.done+len(chunk))
                    out.flush();os.fsync(out.fileno())
                if size!=expected: raise RuntimeError('복사 중 파일 크기가 변경됐습니다: '+str(source))
                temporary.chmod(source.stat().st_mode & 0o700 or 0o600)
                temporary.replace(dest)
                copied.append({'file':dest.name,'bytes':size,'sha256':digest.hexdigest()})
            finally:
                temporary.unlink(missing_ok=True)
        bar.close()
        return copied
    except BaseException:
        bar.close('중단 — 원본/로컬 결과 보존',complete=False)
        raise


def stage_code(work, config):
    project=private_dir(work/'project');local_eval=private_dir(project/'eval')
    if not (local_eval/'.code_ready').exists():
        files=[(p,local_eval/p.relative_to(HERE)) for p in sorted(HERE.glob('*.py'))]
        files += [(p,local_eval/p.relative_to(HERE)) for p in sorted((HERE/'prompts').rglob('*.md'))]
        font=SOURCE_ROOT/'frontend/fonts/NanumGothic-Regular.ttf'
        files.append((font,project/'frontend/fonts'/font.name))
        copy_files(files,'평가 코드·프롬프트·폰트 로컬 복사')
        (local_eval/'.code_ready').touch()
    write(local_eval/'config.json',config)
    return local_eval


def local_environment(base,work,need_codex,agent='codex'):
    temp=private_dir(work/'tmp');cache=private_dir(work/'cache')
    env={**os.environ,'TMPDIR':str(temp),'TMP':str(temp),'TEMP':str(temp),
         'XDG_CACHE_HOME':str(cache),'MPLCONFIGDIR':str(private_dir(cache/'matplotlib')),
         'PYTHONDONTWRITEBYTECODE':'1','PYTHONUNBUFFERED':'1','COUNSEL_EVAL_LOCAL':'1'}
    # HOME remains the user's real home. Codex state is explicitly isolated.
    home=private_dir(base/'codex-home')
    env['CODEX_HOME']=str(home)
    if need_codex and agent=='claude':
        # Claude Code keeps its OAuth refresh token in the user's own config dir; copying it could
        # invalidate the shared login on rotation, so the normal config dir is used (sessions are
        # not persisted). Only the executable is checked here.
        if not shutil.which('claude'): raise ValueError('claude 실행파일이 PATH에 없습니다.')
    elif need_codex:
        with lock(base/'.runtime.lock'):
            source=shutil.which('codex')
            if not source: raise ValueError('codex 실행파일이 PATH에 없습니다.')
            source=Path(source).resolve()
            with source.open('rb') as f:
                if f.read(4)!=b'\x7fELF':
                    raise ValueError('로컬 복사는 standalone ELF Codex 설치를 지원합니다: '+str(source))
            key=hashlib.sha256((str(source)+str(source.stat().st_size)+str(source.stat().st_mtime_ns)).encode()).hexdigest()[:16]
            bindir=private_dir(base/'runtime'/key/'bin')
            pairs=[]
            for name in ('codex','codex-code-mode-host','codex-exec-server'):
                src=source.parent/name;dst=bindir/name
                if src.is_file() and (not dst.exists() or dst.stat().st_size!=src.stat().st_size):pairs.append((src.resolve(),dst))
            if pairs:copy_files(pairs,'Codex 실행파일 로컬 복사 (설치 버전별 최초 1회)')
            source_home=Path(os.environ.get('CODEX_HOME',str(Path.home()/'.codex')))
            for name in ('auth.json','models_cache.json'):
                src=source_home/name;dst=home/name
                # Retain newer locally refreshed credentials across runs.
                if src.is_file() and src.resolve()!=dst.resolve() and (not dst.exists() or src.stat().st_mtime>dst.stat().st_mtime):
                    copy_files([(src.resolve(),dst)],'Codex 인증·모델 정보 로컬 준비')
                    dst.chmod(0o600)
            if not (home/'auth.json').is_file() and not os.environ.get('CODEX_API_KEY'):
                raise ValueError('복사할 Codex 인증 파일이 없습니다. 로컬 CODEX_HOME으로 로그인한 뒤 재개하세요: '+str(home))
            env['PATH']=str(bindir)+os.pathsep+env.get('PATH','')
    return env


def collect(local_run,shared_run,status):
    if not (local_run/'manifest.json').exists(): return
    pairs=[]
    for p in sorted(local_run.rglob('*')):
        if p.is_symlink(): raise ValueError('결과 경로에 심볼릭 링크가 있습니다: '+str(p))
        if p.is_file() and p.suffix in ('.json','.csv','.md','.png','.svg'):
            pairs.append((p,shared_run/p.relative_to(local_run)))
    # Publish the manifest after all per-dialogue results.
    pairs.sort(key=lambda pair:pair[0].name=='manifest.json')
    inventory=copy_files(pairs,'평가 결과 공유 경로로 회수')
    write(shared_run/'transfer.json',{'status':status,'copied_at':datetime.now(timezone.utc).isoformat(),
          'files':len(inventory),'bytes':sum(x['bytes'] for x in inventory),
          'node':socket.gethostname(),'local_result':str(local_run)})


def restore_needed(local_run,shared_run):
    if not (shared_run/'manifest.json').exists():return False
    if not (local_run/'manifest.json').exists():return True
    transfer=shared_run/'transfer.json'
    if not transfer.exists():return False
    copied=datetime.fromisoformat(read(transfer)['copied_at']).timestamp()
    latest=max((p.stat().st_mtime for p in local_run.rglob('*.json')),default=0)
    return copied>latest


def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    extras=argparse.ArgumentParser(add_help=False)
    extras.add_argument('--local-root',type=Path,default=Path(os.environ.get('EVAL_LOCAL_ROOT',LOCAL_DEFAULT)))
    extras.add_argument('--collect-only',action='store_true')
    opt,rest=extras.parse_known_args(argv)
    if '-h' in rest or '--help' in rest:
        runner.argument_parser().print_help()
        print('\n노드 로컬 실행: --local-root PATH (또는 EVAL_LOCAL_ROOT), --collect-only --resume 결과폴더')
        return 0
    args=runner.argument_parser().parse_args(rest)
    if opt.collect_only and not args.resume: raise ValueError('--collect-only에는 --resume 결과폴더가 필요합니다.')
    host=check_node(opt.local_root)
    os.umask(0o077)
    base=private_dir(opt.local_root.resolve())
    config=runner.load_config(args)
    previous=args.resume or args.report_only
    automatic=not previous and not args.output_dir
    shared=(previous or args.output_dir or reserve_run(HERE/'results',config.get('evaluation_area',1))).resolve()
    results=(HERE/'results').resolve()
    if results not in shared.parents: raise ValueError('결과 회수 경로는 프로젝트 eval/results 아래여야 합니다.')
    if previous and not (shared/'manifest.json').exists() and not (shared/'local_execution.json').exists():
        raise ValueError('재개할 결과/로컬 실행 안내가 없습니다: '+str(shared))
    if not previous and not automatic and shared.exists(): raise ValueError('새 결과 폴더가 이미 존재합니다. --resume을 사용하세요.')
    private_dir(shared)
    namespace=hashlib.sha256(str(shared.parent).encode()).hexdigest()[:12]
    work=private_dir(base/'jobs'/namespace/shared.name)
    print(f'실행 노드: {host}\n로컬 작업: {work}\n결과 회수: {shared}',flush=True)
    with lock(shared/'.local_dispatch.lock'),lock(work/'.local.lock'):
        if previous and (shared/'manifest.json').exists():
            prior=read(shared/'manifest.json');config=prior['config']
            for key in ('workers','retries','timeout_seconds'):
                if getattr(args,key) is not None:config={**config,key:getattr(args,key)}
            if any(getattr(args,k) is not None for k in ('agent','model','effort','repeats','max_profiles','counselor','client','output_dir','storage_root','evaluation_area','final_mode')) or args.batch:
                raise ValueError('재개는 고정 입력/모델/기준을 사용합니다. 변경 시 새 실행을 시작하세요.')
        local_eval=stage_code(work,config)
        local_run=local_eval/'results'/shared.name
        if previous and not opt.collect_only and restore_needed(local_run,shared):
            copy_files([(p,local_run/p.relative_to(shared)) for p in sorted(shared.rglob('*'))
                        if p.is_file() and p.suffix in ('.json','.csv','.md','.png','.svg')], '기존 평가 스냅샷 로컬 복사')
        if opt.collect_only:
            if not (local_run/'manifest.json').exists():raise ValueError('이 노드에 회수할 로컬 결과가 없습니다.')
            collect(local_run,shared,'collected');print('결과 회수 완료',flush=True);return 0
        # Only metadata is written to shared storage during the evaluation.
        state={'node':host,'local_work':str(work),'local_result':str(local_run),'shared_result':str(shared),
               'status':'preparing','started_at':datetime.now(timezone.utc).isoformat()}
        write(shared/'local_execution.json',state)
        child=None;interrupted=False;code=1
        def stop(signum,frame):
            nonlocal interrupted
            interrupted=True
            if child is None: raise KeyboardInterrupt
            try:os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        old={s:signal.signal(s,stop) for s in (signal.SIGINT,signal.SIGTERM)}
        try:
            if not (local_run/'manifest.json').exists() and not args.smoke_test:
                # Extract the minimum frozen evaluation input directly onto local disk.
                # No model logs, raw attempts or original batch trees are copied.
                previous_here,previous_root=runner.HERE,runner.ROOT
                runner.HERE=local_eval;runner.ROOT=SOURCE_ROOT
                args.output_dir=local_run
                if local_run.exists():
                    saved=private_dir(work/'incomplete_preparations')/uuid.uuid4().hex
                    local_run.rename(saved)
                try:runner.prepare(config,args)
                finally:runner.HERE,runner.ROOT=previous_here,previous_root
            need_codex=not (args.prepare_only or args.report_only)
            env=local_environment(base,work,need_codex,runner.agent_of(config))
            cmd=[sys.executable,str(local_eval/'run.py'),'--config',str(local_eval/'config.json')]
            if args.smoke_test:cmd+=['--smoke-test','--output-dir',str(local_run)]
            else:
                cmd+=['--report-only' if args.prepare_only or args.report_only else '--resume',str(local_run)]
                if not args.prepare_only and not args.report_only:
                    for key in ('workers','retries','timeout_seconds'):
                        cmd+=['--'+key.replace('_','-'),str(config[key])]
            child=subprocess.Popen(cmd,cwd=local_eval,env=env,start_new_session=True)
            deadline=None
            while child.poll() is None:
                if interrupted:
                    deadline=deadline or time.monotonic()+10
                    if time.monotonic()>deadline:
                        try:os.killpg(child.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                time.sleep(.2)
            code=130 if interrupted else child.returncode
        except KeyboardInterrupt:
            interrupted=True;code=130
        finally:
            if child is not None:
                # Clear any descendants before collecting a stable snapshot.
                try:os.killpg(child.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:pass
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                child.wait()
            for s,h in old.items():signal.signal(s,h)
            state.update(finished_at=datetime.now(timezone.utc).isoformat(),status='interrupted' if interrupted else 'failed' if code!=0 else 'prepared' if args.prepare_only else 'reported' if args.report_only else 'finished',exit_code=code)
            if local_run.exists():write(local_run/'local_execution.json',state)
            write(shared/'local_execution.json',state)
            try:collect(local_run,shared,state['status'])
            except Exception as exc:
                print(f'결과 회수 실패: {exc}\n로컬 결과 보존: {local_run}\n동일 노드에서 --collect-only --resume {shared}',file=sys.stderr)
                code=code or 1
            print(f'로컬 결과 보존: {local_run}\n공유 결과: {shared}',flush=True)
        return code


if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print('노드 로컬 평가 중단: '+str(exc),file=sys.stderr);sys.exit(1)
