"""Keep valid observations; missing/invalid entries never become negative labels."""
from collections import Counter
from copy import deepcopy
import jsonschema
from area3_schema import SEED, OBS, ACTION, TRAIT


def review(result,packet,kind):
    arrays={'a3_process':('traces','new_experiences'),'a3_counselor':('actions',),'a3_traits':('ratings',)}[kind]
    if not isinstance(result,dict) or any(not isinstance(result.get(k),list) for k in arrays):
        raise ValueError('Area 3 response lacks required arrays: '+str(arrays))
    clean={k:[] for k in arrays};clean['limitations']=deepcopy(result.get('limitations',[]))
    audit={'warnings':[],'excluded':[],'invalid_axes':[]}
    turns={t['turn']:t for t in packet['turns']}
    start=packet['scope']['client_start'];end=max((t['turn'] for t in packet['turns'] if 'client' in t),default=0)
    def issue(code,**detail):audit['excluded'].append(dict(code=code,**detail))
    if result.get('packet_id')!=packet['packet_id']:audit['warnings'].append({'code':'packet_id_echo_mismatch'})
    def valid(row,schema):
        try:jsonschema.validate(row,schema);return True
        except jsonschema.ValidationError as e:
            issue('malformed_entry',detail=e.message[:180]);return False
    def evidence(row,required):
        ev=[e for e in row['evidence'] if turns.get(e['turn'],{}).get(e['channel']) is not None]
        return all(any(e['turn']==n and e['channel']==ch for e in ev) for n,ch in required)
    def trace(raw,seed,cohort):
        row=dict(seed=deepcopy(seed),cohort=cohort,observations=[],complete=True)
        if not isinstance(raw,dict) or not isinstance(raw.get('observations'),list):
            issue('missing_trace',seed_id=seed['id']);row['complete']=False;return row
        if raw.get('checked_through')!=end:
            issue('incomplete_observation_window',seed_id=seed['id']);row['complete']=False
        if not raw['observations'] and not raw.get('no_observation_reason'):
            issue('missing_absence_explanation',seed_id=seed['id']);row['complete']=False
        counts=Counter(o.get('turn') for o in raw['observations'] if isinstance(o,dict) and type(o.get('turn')) is int)
        for o in raw['observations']:
            if not valid(o,OBS):row['complete']=False;continue
            n=o['turn']
            if counts[n]!=1 or n not in turns or n<max(start,seed['origin_turn']) or n>end:
                issue('duplicate_or_out_of_scope_observation',seed_id=seed['id'],turn=n);row['complete']=False;continue
            if not evidence(o,[(n,'client'),(n,'inner')]):
                issue('missing_current_evidence',seed_id=seed['id'],turn=n);row['complete']=False;continue
            x=deepcopy(o)
            # Invalid cross-field combinations suppress only the affected measure.
            if x['opportunity']!='yes' and x['reconsideration'] is not None:
                x['reconsideration']=None;audit['invalid_axes'].append(dict(code='reconsideration_without_opportunity',turn=n))
            if x['mind']!='changed' and x['change_scope'] in ('local','grounded_spread','ungrounded_spread'):
                x['change_scope']='unknown';audit['invalid_axes'].append(dict(code='spread_without_change',turn=n))
            if seed['expectation'] is None and x['expectation_test'] not in ('not_applicable','unknown'):
                x['expectation_test']='unknown';audit['invalid_axes'].append(dict(code='test_without_prior_expectation',turn=n))
            forms=set(x['expression'])
            if forms & {'inner_only','unknown'} and len(forms)>1:
                x['expression']=['unknown'];audit['invalid_axes'].append(dict(code='incompatible_expression_labels',turn=n))
            row['observations'].append(x)
        row['observations'].sort(key=lambda o:o['turn'])
        level={'none':0,'partial':1,'full':2}
        previous={'withheld':0,'partial':1,'public':2,'unknown':0}[seed['visibility']]
        for o in row['observations']:
            current=level.get(o['disclosure'])
            if current is not None and current<previous:
                o['disclosure']='unknown'
                audit['invalid_axes'].append(dict(code='cumulative_disclosure_regressed',seed_id=seed['id'],turn=o['turn']))
            elif current is not None:previous=current
        return row
    if kind=='a3_process':
        seeds={s['id']:s for s in packet['seeds']}
        counts=Counter(t.get('seed_id') for t in result['traces'] if isinstance(t,dict) and isinstance(t.get('seed_id'),str))
        for sid,seed in seeds.items():
            raw=next((t for t in result['traces'] if isinstance(t,dict) and t.get('seed_id')==sid),None) if counts[sid]==1 else None
            clean['traces'].append(trace(raw,seed,'common'))
        for t in result['traces']:
            if not isinstance(t,dict) or t.get('seed_id') not in seeds:issue('unknown_common_seed')
        newcounts=Counter(t.get('seed',{}).get('id') for t in result['new_experiences'] if isinstance(t,dict) and isinstance(t.get('seed'),dict) and isinstance(t['seed'].get('id'),str))
        for raw in result['new_experiences']:
            if not isinstance(raw,dict) or not valid(raw.get('seed'),SEED):continue
            seed=raw['seed'];n=seed['origin_turn']
            if seed['id'] in seeds or newcounts[seed['id']]!=1 or n not in turns or not start<=n<=end or not evidence(seed,[(n,'inner'),(n,'client')]):
                issue('invalid_new_seed',seed_id=seed['id']);continue
            clean['new_experiences'].append(trace(raw,seed,'new'))
    elif kind=='a3_counselor':
        expected={t for t in turns if t>=packet['scope']['counselor_start']}
        counts=Counter(a.get('turn') for a in result['actions'] if isinstance(a,dict) and type(a.get('turn')) is int)
        for n in sorted(expected):
            row=next((a for a in result['actions'] if isinstance(a,dict) and a.get('turn')==n),None)
            if counts[n]!=1 or not valid(row,ACTION) or not evidence(row,[(n,'counselor'),(n-1,'client')]):
                issue('missing_or_invalid_action',turn=n);continue
            x=deepcopy(row)
            if x['target_turn'] is not None and (x['target_turn'] not in turns or x['target_turn']>=n):
                x['target_turn']=None;audit['invalid_axes'].append(dict(code='invalid_action_target',turn=n))
            clean['actions'].append(x)
        if any(n not in expected for n in counts):issue('out_of_scope_actions')
        clean['expected']=len(expected)
    else:
        expected={(n,t['id']) for n,row in turns.items() if n>=start for t in row.get('selected_traits') or []}
        counts=Counter((r.get('turn'),r.get('trait_id')) for r in result['ratings'] if isinstance(r,dict) and type(r.get('turn')) is int and isinstance(r.get('trait_id'),str))
        for key in sorted(expected):
            r=next((r for r in result['ratings'] if isinstance(r,dict) and (r.get('turn'),r.get('trait_id'))==key),None)
            if counts[key]!=1 or not valid(r,TRAIT) or not evidence(r,[(key[0],'selected_traits')]):
                issue('missing_or_invalid_trait_rating',turn=key[0],trait_id=key[1]);continue
            x=deepcopy(r)
            for axis,ch in [('inner_level','inner'),('public_level','client')]:
                if x[axis] is not None and not evidence(r,[(key[0],ch)]):
                    x[axis]=None;audit['invalid_axes'].append(dict(code='missing_trait_'+ch+'_evidence',turn=key[0],trait_id=key[1]))
            clean['ratings'].append(x)
        if any(key not in expected for key in counts):issue('unselected_trait_rating')
        clean['expected']=len(expected)
        clean['selection_observed']=sum(row.get('selected_traits') is not None for n,row in turns.items() if n>=start)
        clean['client_turns']=sum(n>=start and 'client' in row for n,row in turns.items())
    kept=sum(len(clean[k]) for k in arrays)
    audit['quality']='partial' if audit['excluded'] or audit['invalid_axes'] else 'complete'
    if audit['excluded'] and not kept:audit['quality']='unusable'
    audit['counts']={'retained_entries':kept,'excluded_entries':len(audit['excluded']),'invalid_axes':len(audit['invalid_axes'])}
    return clean,audit
