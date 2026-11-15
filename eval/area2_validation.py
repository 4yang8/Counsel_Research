"""Audit area-2 entries without discarding unrelated observations.

The model response is never edited. Internal annotations identify which observations
can be aggregated; a missing/invalid entry is not a no-opportunity judgment.
"""
from collections import Counter
from copy import deepcopy
import jsonschema
from area2_schema import OPPORTUNITY

AXES=('state','mind','speech','expression','link','intention_alignment')
VISIBLE={'disclosure','stance_adjustment','explicit_boundary','indirect_limit'}


def review(result,packet):
    if not isinstance(result,dict) or not isinstance(result.get('traces'),list):
        raise ValueError('Trajectory response must contain a traces array')
    turns={t['turn']:t for t in packet['turns']};anchors={a['id']:a for a in packet['anchors']}
    clean={'packet_id':packet['packet_id'],'traces':[],'limitations':result.get('limitations',[])}
    audit={'warnings':[],'excluded':[],'invalid_axes':[], 'counts':{}}
    def note(bucket,code,anchor=None,turn=None,detail=None):
        audit[bucket].append({'code':code,'anchor_id':anchor,'turn':turn,'detail':detail})
    if result.get('packet_id')!=packet['packet_id']:
        note('warnings','packet_id_echo_mismatch',detail={'returned':result.get('packet_id'),'assigned':packet['packet_id']})
    raw=result['traces'];counts=Counter(t.get('anchor_id') for t in raw if isinstance(t,dict) and isinstance(t.get('anchor_id'),str))
    for i,t in enumerate(raw):
        if not isinstance(t,dict) or not isinstance(t.get('anchor_id'),str) or t['anchor_id'] not in anchors:
            note('excluded','unknown_or_malformed_trace',detail={'index':i})
    for aid,a in anchors.items():
        trace={'anchor_id':aid,'opportunities':[],'no_opportunity_reason':None,'limitations':[],
               '_coverage':'unassessable','_incomplete':False}
        clean['traces'].append(trace)
        if counts[aid]!=1:
            note('excluded','missing_trace' if not counts[aid] else 'duplicate_trace',aid)
            trace['_incomplete']=True;continue
        t=next(t for t in raw if isinstance(t,dict) and t.get('anchor_id')==aid)
        trace['limitations']=deepcopy(t.get('limitations',[]))
        ops=t.get('opportunities')
        if not isinstance(ops,list):
            note('excluded','malformed_opportunities',aid);trace['_incomplete']=True;continue
        if not ops:
            reason=t.get('no_opportunity_reason')
            if isinstance(reason,str) and reason.strip():
                trace.update(_coverage='no_opportunity',no_opportunity_reason=reason)
            else:note('excluded','missing_no_opportunity_reason',aid)
            continue
        if t.get('no_opportunity_reason') is not None:
            note('warnings','no_opportunity_reason_with_observations',aid)
        turns_count=Counter(o.get('turn') for o in ops if isinstance(o,dict) and type(o.get('turn')) is int)
        for index,o in enumerate(ops):
            try:jsonschema.validate(o,OPPORTUNITY)
            except jsonschema.ValidationError as exc:
                note('excluded','malformed_opportunity',aid,detail={'index':index,'error':exc.message})
                trace['_incomplete']=True;continue
            n=o['turn'];trigger=o['trigger_turn']
            if turns_count[n]>1:
                note('excluded','duplicate_response_turn',aid,n);trace['_incomplete']=True;continue
            if n<packet['scope']['client_start']:
                # Common-context observations are irrelevant to post-fork metrics.
                note('excluded','pre_fork_response',aid,n);continue
            if n not in turns or not a['origin_turn']<=trigger<=n or trigger not in turns:
                note('excluded','invalid_temporal_reference',aid,n);trace['_incomplete']=True;continue
            if not o['evidence']:
                note('excluded','missing_all_evidence',aid,n);trace['_incomplete']=True;continue
            valid_ev=[]
            for ev in o['evidence']:
                if ev['turn'] not in turns or turns[ev['turn']].get(ev['channel']) is None:
                    note('warnings','unavailable_evidence_reference',aid,n,ev)
                else:valid_ev.append(ev)
            if not valid_ev:
                note('excluded','no_available_evidence',aid,n);trace['_incomplete']=True;continue
            item=deepcopy(o);item['_valid_axes']={k:True for k in AXES}
            def invalid(axis,code):
                item['_valid_axes'][axis]=False
                note('invalid_axes',code,aid,n,axis)
            has=lambda ch:any(e['turn']==n and e['channel']==ch for e in valid_ev)
            if not has('client'):
                for axis in ('speech','expression','link','intention_alignment'):invalid(axis,'missing_current_public_evidence')
            if not has('inner'):
                for axis in ('state','mind'):
                    if item[axis]!='undetermined':invalid(axis,'missing_current_inner_evidence')
                if item['link']!='undetermined':invalid('link','missing_current_inner_evidence')
                if item['intention_alignment']!='undetermined':invalid('intention_alignment','missing_current_inner_evidence')
            if not any(e['turn']==a['origin_turn'] and e['channel']=='inner' for e in valid_ev):
                note('warnings','origin_evidence_inherited_from_anchor',aid,n)
            forms=set(item['expression'])
            if len(forms)!=len(item['expression']):note('warnings','duplicate_expression_category',aid,n)
            if forms & VISIBLE and forms & {'no_clear_trace','undetermined'} or {'no_clear_trace','undetermined'}<=forms:
                invalid('expression','ambiguous_expression_categories')
            if item['link']=='supported' and (not forms & VISIBLE or not item['_valid_axes']['expression']):
                invalid('link','unsupported_public_link_label')
            # Observed speech content need not demonstrate continuity with the origin.
            if item['link']=='inner_only' and forms & VISIBLE:
                note('warnings','public_form_without_demonstrated_historical_link',aid,n)
            if item['state']=='maintained' and item['mind']!='maintained' or item['state']=='undetermined' and item['mind']!='undetermined':
                note('warnings','state_and_mind_have_different_scope',aid,n)
            trace['opportunities'].append(item)
        if trace['opportunities']:trace['_coverage']='related'
    audit['counts']={'selected_anchors':len(anchors),
                     'assessable_traces':sum(t['_coverage']!='unassessable' for t in clean['traces']),
                     'retained_opportunities':sum(len(t['opportunities']) for t in clean['traces']),
                     'excluded_entries':len(audit['excluded']), 'invalid_axis_entries':len(audit['invalid_axes']),
                     'warnings':len(audit['warnings'])}
    audit['quality']=('unusable' if anchors and not audit['counts']['assessable_traces'] else
                      'partial' if audit['excluded'] or audit['invalid_axes'] else 'complete')
    return clean,audit
