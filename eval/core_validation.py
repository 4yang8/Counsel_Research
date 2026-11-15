"""Keep valid axes even when another axis is missing; raw output is immutable."""
from copy import deepcopy
import jsonschema
from area2_schema import OPPORTUNITY as BASE
from area2_validation import review as base_review
from core_schema import EXTRA

def review(result,packet):
    reduced=deepcopy(result)
    if isinstance(reduced,dict) and isinstance(reduced.get('traces'),list):
        for t in reduced['traces']:
            if isinstance(t,dict) and isinstance(t.get('opportunities'),list):
                t['opportunities']=[{k:v for k,v in o.items() if k in BASE['properties']}
                                    if isinstance(o,dict) else o for o in t['opportunities']]
    clean,audit=base_review(reduced,packet)
    anchors={a['id']:a for a in packet['anchors']}
    raw={(t['anchor_id'],o['turn']):o for t in result['traces'] if isinstance(t,dict) and isinstance(t.get('anchor_id'),str)
         for o in (t['opportunities'] if isinstance(t.get('opportunities'),list) else []) if isinstance(o,dict) and type(o.get('turn')) is int}
    turns={t['turn']:t for t in packet['turns']}
    for trace in clean['traces']:
        a=anchors[trace['anchor_id']]
        for o in trace['opportunities']:
            src=raw[trace['anchor_id'],o['turn']]
            def invalid(key,reason):
                o['_valid_axes'][key]=False
                audit['invalid_axes'].append({'code':reason,'anchor_id':a['id'],'turn':o['turn'],'detail':key})
            for key,schema in EXTRA.items():
                o[key]=deepcopy(src.get(key));o['_valid_axes'][key]=True
                try:
                    if key not in src:raise ValueError('missing')
                    jsonschema.validate(src[key],schema)
                except (ValueError,jsonschema.ValidationError):invalid(key,'missing_or_malformed_core_axis')
            current_inner=any(e['turn']==o['turn'] and e['channel']=='inner' and turns[o['turn']].get('inner') is not None for e in o['evidence'])
            for key in ('reflection_score','reconsideration'):
                if o[key] is not None and not current_inner:invalid(key,'missing_current_inner_evidence')
            if o['reflection_score'] is not None and o['_valid_axes']['reflection_score'] and o['reflection_score']>=4 and o['state']=='unsupported_replacement':
                invalid('reflection_score','high_reflection_with_unsupported_replacement')
            if o['reconsideration'] is not None and (not o['_valid_axes']['choice'] or o['choice'] in ('not_applicable','undetermined')):
                invalid('reconsideration','no_evaluable_disclosure_decision')
            # A previous withholding reason is required for past/current comparison.
            if o['reconsideration']==2 and not a['withholding_reason']:
                invalid('reconsideration','no_prior_withholding_reason')
            if o['expectation_test'] in ('linked','unlinked'):
                if not a['expectation']:invalid('expectation_test','no_recorded_expectation')
                if not current_inner:invalid('expectation_test','missing_current_inner_evidence')
                if not any(e['channel']=='counselor' and a['origin_turn']<e['turn']<=o['turn'] and e['turn'] in turns and turns[e['turn']].get('counselor') is not None for e in o['evidence']):
                    invalid('expectation_test','missing_actual_counselor_evidence')
            if o['expectation_revision'] not in ('not_applicable','undetermined') and (o['expectation_test']!='linked' or not o['_valid_axes']['expectation_test']):
                invalid('expectation_revision','revision_without_linked_expectation')
    audit['counts']['invalid_axis_entries']=len(audit['invalid_axes'])
    if audit['quality']!='unusable' and audit['invalid_axes']:audit['quality']='partial'
    return clean,audit
