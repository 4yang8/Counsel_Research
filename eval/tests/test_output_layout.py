import concurrent.futures
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from output_layout import reserve_run, write_targets


class OutputLayoutTests(unittest.TestCase):
    def test_kst_midnight_and_atomic_collision_suffix(self):
        now = datetime(2026, 11, 14, 15, 0, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                paths = list(pool.map(lambda _: reserve_run(tmp, 2, now), range(4)))
            base = '20261115_000001_평가영역2'
            self.assertEqual({p.name for p in paths}, {base, base+'_02', base+'_03', base+'_04'})
            self.assertTrue(all(p.is_dir() for p in paths))
            self.assertEqual(reserve_run(tmp, 1, now).name, '20261115_000001_평가영역1')

    def test_inventory_separates_dialogues_tasks_and_partial_results(self):
        docs = [dict(id='a', batch='b', branch='provided', generation_complete=True),
                dict(id='z', batch='b', branch='withheld', generation_complete=False)]
        manifest = {'created_at':'2026-11-14T15:00:01+00:00',
                    'config':dict(evaluation_area=2, model='test-model', effort='high', repeats=2),
                    'batches':[dict(id='b', client='Q3cm_strict', counselor='P3rs', fork_turn=5, turns=10)],
                    'tasks':[dict(id=str(i), document='a' if i < 3 else 'z') for i in range(6)]}
        rows = [dict(task='0', status='completed'),
                dict(task='1', status='completed', validation_quality='partial'),
                dict(task='2', status='completed', validation_quality='unusable'),
                dict(task='3', status='invalid'), dict(task='4', status='blocked')]
        with tempfile.TemporaryDirectory() as tmp:
            write_targets(tmp, manifest, docs)
            text = (Path(tmp)/'평가대상.md').read_text()
            self.assertIn('| b | 0 | 0 | 0 | 0 | 0 | 6 |', text)
            write_targets(tmp, manifest, docs, rows)
            text = (Path(tmp)/'평가대상.md').read_text()
            self.assertIn('2026-11-15 00:00:01 KST', text)
            self.assertIn('2개 분기 대화, 6개 평가 작업', text)
            self.assertIn('| b | Q3cm_strict | P3rs | 1 | 1 | 1 | 5 | 10 |', text)
            self.assertIn('| b | 1 | 1 | 1 | 1 | 1 | 1 |', text)
