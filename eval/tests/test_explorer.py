import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import explorer


class ExplorerTest(unittest.TestCase):
    def test_shared_opening_prefers_provided_per_profile_and_repeat(self):
        common = dict(batch='b', window='shared_origin', repeat='0', profile='p', task_scope='0')
        records = [
            dict(common, document='a', branch='withheld', task_scope='2'),
            dict(common, document='b', branch='provided'),
            dict(common, document='c', branch='withheld', repeat='1', task_scope='1'),
        ]
        with patch.object(explorer, 'dialogue_rows', return_value=records):
            points = explorer.scope_points(None, dict(kind='task_scope', window='common_once',
                                                     axis='occurrence', category='yes'))
        self.assertEqual([(r['document'], r['branch'], r['n'], r['d']) for r in points],
                         [('b', 'shared', 0, 1), ('c', 'shared', 1, 1)])

    def test_zero_occurrence_and_undefined_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run/'dialogue_metrics.csv').write_text(
                'document,repeat,window,branch,task_scope\na,0,all,provided,0\n')
            options = dict(kind='task_scope', window='all', category='yes')
            self.assertEqual(explorer.scope_points(run, dict(options, axis='occurrence'))[0]['value'], 0)
            self.assertIsNone(explorer.scope_points(run, dict(options, axis='late'))[0]['value'])

    def test_cross_run_match_requires_same_text_and_condition(self):
        ids = dict(batch='b', profile='p', client='c', counselor='t', branch='provided')
        records = {'source':[dict(ids, document='a')],
                   'target':[dict(ids, document='b'), dict(ids, document='c', branch='withheld')]}
        turns = {'source':{'a':[{'turn':1,'client':'네'}]},
                 'target':{'b':[{'turn':1,'client':'아니요'}], 'c':[{'turn':1,'client':'네'}]}}
        with patch.object(explorer, 'dialogue_rows', side_effect=records.get), \
             patch.object(explorer, 'public_transcripts', side_effect=turns.get):
            self.assertIsNone(explorer.matching_document('target', 'source', 'a'))
            turns['target']['b'] = turns['source']['a']
            self.assertEqual(explorer.matching_document('target', 'source', 'a'), 'b')
