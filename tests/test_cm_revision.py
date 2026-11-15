"""Contracts that prevent the observed reference and event-overwrite failures."""
import copy
import unittest

from client.memory_access import cm_revision as v2
from client.memory_access.runtime import RUNTIMES  # Initialize the existing runtime registry first.
from client.memory_access.cm_runtime import REACTION, EXPRESSION
from runtime.experiment_schema import validate


class RevisionTests(unittest.TestCase):
    def test_compact_expression_removes_only_duplicate_basis(self):
        strict=v2.expression_schema(EXPRESSION)
        compact=v2.expression_schema(EXPRESSION,separate_basis=False)
        self.assertIn('expression_basis',strict['properties'])
        self.assertNotIn('expression_basis',compact['properties'])
        strict['properties'].pop('expression_basis');strict['required'].remove('expression_basis')
        self.assertEqual(compact,strict)

    def test_withheld_schema_rejects_profile_numbers_as_memories(self):
        schema=v2.cognitive_schema(REACTION,[],3)
        validate([],schema['properties']['experience_links'])
        link={'origin_turn':1,'status':'maintained','reason':'profile',
              'influence':'inferred','evidence_turns':[3]}
        with self.assertRaises(ValueError):validate([link],schema['properties']['experience_links'])
        schema=v2.cognitive_schema(REACTION,[2],3)
        with self.assertRaises(ValueError):validate([link],schema['properties']['experience_links'])

    def test_strict_reviews_all_but_details_only_related(self):
        value={'experience_review':[{'origin_turn':1,'relevance':'not_relevant'},
                                    {'origin_turn':2,'relevance':'related'}],
               'experience_links':[{'origin_turn':2,'status':'changed','reason':'new context',
                                    'influence':'less concern','evidence_turns':[3]}]}
        v2.check_links(value,[1,2],3,strict=True)
        missing=copy.deepcopy(value);missing['experience_review'].pop()
        with self.assertRaises(ValueError):v2.check_links(missing,[1,2],3,strict=True)
        extra=copy.deepcopy(value);extra['experience_links'][0]['origin_turn']=1
        with self.assertRaises(ValueError):v2.check_links(extra,[1,2],3,strict=True)

    def test_categories_keep_legacy_reader_and_expression_boundary(self):
        inner={'private_position':{'intended_message':'제안은 부담스럽다','stance_expression':'softened',
                 'withheld_groups':{'personal_content':'어린 시절','personal_reason':'사생활',
                                    'counselor_reaction':'거절이 두렵다','counselor_reason':'평가 걱정'}},
               'response_plan':{'action':'부담만 표현'}}
        v2.restore_compatibility(inner)
        self.assertIn('어린 시절',inner['private_position']['withheld_content'])
        self.assertIn('거절이 두렵다',inner['private_position']['withheld_content'])
        focus=v2.expression_focus(inner)
        self.assertEqual(focus['expression_strength'],'softened')
        focus['withhold']['counselor_reaction']='changed'
        self.assertEqual(inner['private_position']['withheld_groups']['counselor_reaction'],'거절이 두렵다')

    def test_state_delta_preserves_origin_and_distinguishes_new_event(self):
        old=[{'origin_turn':1,'event_focus':'첫 제안의 부담','focus_kind':'counselor_reaction',
              'original_reaction':{'interpretation':'당시 부담'},'original_position':{},
              'current_meaning':'여전히 부담','remaining_concern':'평가','disclosure':'withheld'}]
        known={1:{'inner':{}},3:{'inner':{'appraisal':{'interpretation':'새 제안은 편함'},'private_position':{}}}}
        data={'updates':[{'origin_turn':1,'disclosure':'partial','disclosed_content':'부담',
                          'evidence_turns':[3],'change_reason':'부담만 말함'}],
              'new_events':[{'origin_turn':3,'focus_kind':'counselor_reaction','event_focus':'새 제안',
                             'current_meaning':'편안함','remaining_concern':'없음','disclosure':'voiced',
                             'disclosed_content':'편함','evidence_turns':[3],'change_reason':'현재 반응'}]}
        validate(data,v2.state_schema(old,3,after=True));v2.check_state(data,old,3,after=True)
        got=v2.merge_events(old,data,known,3,after=True)
        self.assertEqual([r['origin_turn'] for r in got],[1,3])
        self.assertEqual(got[0]['current_meaning'],'여전히 부담')
        self.assertEqual(got[0]['original_reaction'],old[0]['original_reaction'])
        self.assertEqual(old[0]['disclosure'],'withheld')
        self.assertEqual(got[1]['original_reaction'],known[3]['inner']['appraisal'])
        data['updates'][0]['current_meaning']='발화 후 억지 해소'
        with self.assertRaises(ValueError):validate(data,v2.state_schema(old,3,after=True))

    def test_refresh_cannot_create_event_and_new_event_needs_current_evidence(self):
        old=[{'origin_turn':1}]
        value={'updates':[{'origin_turn':2,'current_meaning':'new','remaining_concern':'none',
                           'evidence_turns':[3],'change_reason':'new'}]}
        with self.assertRaises(ValueError):validate(value,v2.state_schema(old,3))
        with self.assertRaises(ValueError):v2.check_state(value,old,3)
        value={'updates':[], 'new_events':[{'origin_turn':3,'evidence_turns':[1]}]}
        with self.assertRaises(ValueError):v2.check_state(value,old,3,after=True)


if __name__=='__main__':unittest.main()
