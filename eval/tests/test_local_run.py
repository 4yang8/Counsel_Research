import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import local_run
from data import write
from progress import Progress,read_json_progress
from result_store import manifest_at,document_index,prime_inputs


class LocalRunTests(unittest.TestCase):
    def test_login_node_is_blocked_before_files_or_models(self):
        with patch('local_run.socket.gethostname',return_value='gsai-login-1'),patch('local_run.subprocess.run') as call:
            with self.assertRaisesRegex(ValueError,'로그인 노드'):local_run.check_node('/tmp/unused')
            call.assert_not_called()

    def test_node_must_be_allocated_and_storage_local(self):
        def response(cmd,**kw):
            class Result:stdout=''
            r=Result();r.stdout='n2\n' if cmd[0] in ('squeue','scontrol') else 'nfs4\n';return r
        with patch('local_run.socket.gethostname',return_value='n2'),patch('local_run.subprocess.run',side_effect=response):
            with self.assertRaisesRegex(ValueError,'파일시스템'):local_run.check_node('/tmp')

    def test_atomic_copy_keeps_original_and_blocks_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);a=p/'a';b=p/'b';a.write_bytes(b'input'*100)
            inv=local_run.copy_files([(a,b)],'복사')
            self.assertEqual(a.read_bytes(),b.read_bytes());self.assertEqual(inv[0]['bytes'],500)
            (p/'link').symlink_to(a)
            with self.assertRaises(ValueError):local_run.copy_files([(p/'link',p/'c')],'복사')
            self.assertFalse(list(p.glob('*.copy-*')))

    def test_collect_only_result_artifacts_not_credentials_or_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);result=p/'project/eval/results/r';shared=p/'shared';shared.mkdir()
            write(result/'manifest.json',{'documents':[]});write(result/'combo/a.json',{'score':3})
            write(p/'codex-home/auth.json',{'secret':'must-not-collect'})
            (result/'scratch.tmp').write_text('skip')
            (result/'평가대상.md').write_text('대상 조합')
            for folder in ('figures_평가축별','figures_조합별'):
                (result/folder).mkdir()
                (result/folder/'그림.png').write_bytes(b'png')
                (result/folder/'그림.svg').write_text('<svg/>')
            local_run.collect(result,shared,'interrupted')
            self.assertTrue((shared/'combo/a.json').exists())
            self.assertFalse((shared/'scratch.tmp').exists())
            self.assertEqual((shared/'평가대상.md').read_text(),'대상 조합')
            for folder in ('figures_평가축별','figures_조합별'):
                self.assertEqual((shared/folder/'그림.png').read_bytes(),b'png')
                self.assertTrue((shared/folder/'그림.svg').is_file())
            self.assertNotIn('secret',''.join(f.read_text() for f in shared.rglob('*.json')))
            self.assertEqual(json.loads((shared/'transfer.json').read_text())['status'],'interrupted')

    def test_stage_code_preserves_prompt_area_directories(self):
        with tempfile.TemporaryDirectory() as td:
            target=local_run.stage_code(Path(td),{'evaluation_area':3})
            for name in ('area1/public.md','area2/trajectory.md','area3/process.md','area3/traits.md','core/common.md','core/anchors.md','core/trajectory.md'):
                self.assertEqual((target/'prompts'/name).read_bytes(),(local_run.HERE/'prompts'/name).read_bytes())
            self.assertTrue((target/'area3_schema.py').is_file())
            for name in ('core.py','core_schema.py','core_validation.py','core_metrics.py','core_report.py'):
                self.assertEqual((target/name).read_bytes(),(local_run.HERE/name).read_bytes())
            self.assertFalse((target/'prompts/public.md').exists())

    def test_local_environment_without_cli_keeps_home_and_uses_disk_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);env=local_run.local_environment(p,p/'job',False)
            self.assertEqual(env.get('HOME'),os.environ.get('HOME'))
            for key in ('TMPDIR','MPLCONFIGDIR','XDG_CACHE_HOME','CODEX_HOME'):
                self.assertTrue(Path(env[key]).is_relative_to(p));self.assertTrue(Path(env[key]).is_dir())
            self.assertEqual((p/'codex-home').stat().st_mode & 0o777,0o700)

    def test_failed_child_still_collects_and_preserves_local_results(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);shared_eval=root/'shared/eval';shared_eval.mkdir(parents=True)
            config=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())
            write(shared_eval/'config.json',config)
            (shared_eval/'run.py').write_text('# mock runtime')
            font=root/'shared/frontend/fonts/NanumGothic-Regular.ttf';font.parent.mkdir(parents=True);font.write_bytes(b'font')
            def prepare(conf,args):
                write(args.output_dir/'manifest.json',{'documents':[]})
                write(args.output_dir/'combo/result.json',{'status':'failed','evidence':'kept'})
            class Child:
                pid=123456789;returncode=1
                def poll(self):return 1
                def wait(self,timeout=None):return 1
            target=shared_eval/'results/test'
            with patch.object(local_run,'HERE',shared_eval),patch.object(local_run,'SOURCE_ROOT',root/'shared'), \
                 patch.object(local_run,'check_node',return_value='n2'), \
                 patch.object(local_run.runner,'prepare',side_effect=prepare), \
                 patch.object(local_run,'local_environment',return_value=dict(os.environ)), \
                 patch.object(local_run.subprocess,'Popen',return_value=Child()), \
                 patch.object(local_run.os,'killpg'):
                rc=local_run.main(['--config',str(shared_eval/'config.json'),'--local-root',str(root/'local'),
                                   '--output-dir',str(target)])
            self.assertEqual(rc,1)
            self.assertEqual(json.loads((target/'combo/result.json').read_text())['evidence'],'kept')
            meta=json.loads((target/'local_execution.json').read_text())
            self.assertEqual(meta['status'],'failed')
            self.assertTrue((Path(meta['local_result'])/'combo/result.json').exists())


    def test_resume_chooses_newer_local_progress_or_collected_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);local=root/'local';shared=root/'shared'
            write(local/'manifest.json',{});write(shared/'manifest.json',{})
            write(shared/'transfer.json',{'copied_at':'2099-01-01T00:00:00+00:00'})
            self.assertTrue(local_run.restore_needed(local,shared))
            write(shared/'transfer.json',{'copied_at':'2000-01-01T00:00:00+00:00'})
            self.assertFalse(local_run.restore_needed(local,shared))

    def test_input_loading_is_primed_without_repeated_disk_reads(self):
        with tempfile.TemporaryDirectory() as td:
            manifest={'format_version':2,'documents':[{'id':'a','turns':[]}]}
            prime_inputs(td,manifest)
            with patch('result_store.read',side_effect=AssertionError('unexpected disk read')):
                self.assertIs(manifest_at(str(Path(td).resolve())),manifest)
                self.assertIn('a',document_index(str(Path(td).resolve())))

    def test_progress_and_chunked_input_reader(self):
        stream=io.StringIO();bar=Progress('평가',2,stream=stream);bar.update(1,force=True);bar.close()
        self.assertIn('50.0%',stream.getvalue());self.assertIn('100.0%',stream.getvalue())
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'m.json';write(path,{'한글':'자료'})
            self.assertEqual(read_json_progress(path),{'한글':'자료'})


if __name__=='__main__':unittest.main()
