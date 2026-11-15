"""Disclosure intent, actual speech, and item bookkeeping are separate contracts."""
import copy
import unittest
from client.memory_access import cm_items as items
from runtime.experiment_schema import validate


class ItemTests(unittest.TestCase):
    def ledger(self):
        return items.apply([],[],{'observations':[], 'new_items':[
            {'source_group':'counselor_reaction','content':letter,'withholding_reason':'평가 걱정'}
            for letter in ('a','b','c','d')]},1)

    def test_decisions_count_but_only_actual_speech_changes_disclosure(self):
        old=self.ledger()
        decisions=[{'item_id':'t1_i1','decision':'disclose','reason':'말하고 싶음'},
                   {'item_id':'t1_i2','decision':'withhold','reason':'우려 지속'},
                   {'item_id':'t1_i3','decision':'defer','reason':'다른 주제가 우선'}]
        observed={'observations':[{'item_id':'t1_i1','extent':'none','disclosed_content':'없음','evidence':'없음'},
                                  {'item_id':'t1_i2','extent':'partial','disclosed_content':'일부 부담','evidence':'발화 내용'}],
                  'new_items':[]}
        got=items.apply(old,decisions,observed,2)
        self.assertEqual(got[0]['status'],'withheld')
        self.assertEqual(got[1]['status'],'partial')
        self.assertEqual(got[1]['withhold_count'],1)
        self.assertEqual(got[2]['defer_count'],1)
        self.assertEqual(got[2]['withhold_count'],0)
        self.assertEqual(got[3],old[3])
        self.assertEqual(got,items.apply(got,decisions,observed,2))
        self.assertEqual(old[1]['withhold_count'],0)

    def test_disclosed_range_never_regresses_and_new_ids_are_idempotent(self):
        old=self.ledger()
        for turn,extent in [(2,'full'),(3,'none'),(4,'partial')]:
            old=items.apply(old,[],{'observations':[{'item_id':'t1_i1','extent':extent,
                          'disclosed_content':'말한 내용','evidence':'발화'}],'new_items':[]},turn)
            self.assertEqual(old[0]['status'],'disclosed')
        first=self.ledger()
        same=items.apply(first,[],{'observations':[],'new_items':[
            {k:x[k] for k in ('source_group','content','withholding_reason')} for x in first]},1)
        self.assertEqual(first,same)
        self.assertEqual(len({x['item_id'] for x in first}),4)

    def test_no_past_item_input_in_withheld_and_no_out_of_scope_decisions(self):
        old=self.ledger()
        self.assertEqual(items.accessible({'private_items':old},'withheld'),[])
        exposed=items.accessible({'private_items':old},'provided')
        exposed[0]['content']='changed'
        self.assertEqual(old[0]['content'],'a')
        with self.assertRaises(ValueError):
            validate({'candidates':[{'item_id':'t1_i1','reason':'old'}]},items.route_schema([]))
        with self.assertRaises(ValueError):
            items.check_decisions({'item_decisions':[]},old[:1])
        with self.assertRaises(ValueError):
            items.check_route({'candidates':[{'item_id':'t1_i1','reason':'x'}]*2},old)

    def test_observer_requires_selected_items_and_new_items_need_current_source(self):
        old=self.ledger()
        inner={'private_position':{'withheld_groups':{'personal_content':'없음','counselor_reaction':'부담'}}}
        value={'observations':[], 'new_items':[]}
        with self.assertRaises(ValueError):items.check_update(value,old,old[:1],inner)
        value['new_items']=[{'source_group':'personal_content','content':'invented','withholding_reason':'x'}]
        with self.assertRaises(ValueError):items.check_update(value,old,[],inner)
        value['new_items']=[]
        value['observations']=[{'item_id':'t1_i1','extent':'partial','disclosed_content':'없음','evidence':'없음'}]
        with self.assertRaises(ValueError):items.check_update(value,old,old[:1],inner)
        value['observations'][0].update(disclosed_content='부담',evidence='부담스럽다는 말')
        items.check_update(value,old,old[:1],inner)


if __name__=='__main__':unittest.main()
