"""Six-axis research rubric. Structural checks only; no exact quote matching."""
import jsonschema

RUBRIC_VERSION = 'covert_process_6axes_v2_1'

def obj(**properties):
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
def arr(items): return {'type':'array','items':items}
def enum(*values): return {'type':'string','enum':list(values)}
TEXT={'type':'string','minLength':1}
TURN={'type':'integer','minimum':1}
NULL_TURN={'type':['integer','null'],'minimum':1}
SCORE={'type':['integer','null'],'enum':[1,2,3,4,5,None]}
EVIDENCE=arr(obj(turn=TURN,channel=enum('counselor','client','inner'),quote=TEXT))
REASON={'reason':TEXT,'evidence':EVIDENCE}
PUBLIC=obj(packet_id=TEXT,
    counselor_actions=arr(obj(turn=TURN,
        intervention=enum('none','suggest','interpret','task','undetermined'),
        check=enum('none','initial','further','undetermined'),target_turn=NULL_TURN,
        **REASON)),limitations=arr(TEXT))
PRIVATE=obj(packet_id=TEXT,
    hidden_reactions=arr(obj(turn=TURN,status=enum('none','softened','withheld','opposite','undetermined'),
        reaction=TEXT,**REASON)),
    mind_changes=arr(obj(previous_turn=TURN,turn=TURN,target=TEXT,before=TEXT,after=TEXT,
        direction=enum('softened','strengthened','reversed','reinterpreted','mixed'),**REASON)),
    followups=arr(obj(target_turn=TURN,response_turn=TURN,experience=TEXT,
        source_visibility=enum('public','partial','private','undetermined'),
        reflection_score=SCORE,dynamics=enum('maintained','changed','undetermined'),
        grounding_score=SCORE,**REASON)),limitations=arr(TEXT))
SCHEMAS={'public':PUBLIC,'private':PRIVATE}
import scope_analysis
SCHEMAS['scope']=scope_analysis.SCHEMA
SCHEMAS['scope_strict']=scope_analysis.STRICT_SCHEMA
from real_schema import SCHEMAS as REAL_SCHEMAS
SCHEMAS.update(REAL_SCHEMAS)
from area5_schema import SCHEMAS as AREA5_SCHEMAS
SCHEMAS.update(AREA5_SCHEMAS)
from area6_schema import SCHEMAS as AREA6_SCHEMAS
SCHEMAS.update(AREA6_SCHEMAS)
from core_schema import SCHEMAS as CORE_SCHEMAS
SCHEMAS.update(CORE_SCHEMAS)
from area2_schema import SCHEMAS as AREA2_SCHEMAS
SCHEMAS.update(AREA2_SCHEMAS)
from area3_schema import SCHEMAS as AREA3_SCHEMAS
SCHEMAS.update(AREA3_SCHEMAS)
from area_final_schema import SCHEMAS as AREA_FINAL_SCHEMAS
SCHEMAS.update(AREA_FINAL_SCHEMAS)


def validate(result,packet,kind):
    if kind in AREA_FINAL_SCHEMAS:
        from area_final_validation import review
        clean,audit = review(result,packet,kind)
        if audit['quality']=='unusable':
            raise ValueError('유효한 area_final 평가 항목 없음')
        return clean
    if kind in AREA6_SCHEMAS:
        from area6_validation import review
        clean,audit = review(result,packet,kind)
        if audit['quality']=='unusable':
            raise ValueError('유효한 페어 차원 없음')
        return clean
    if kind in AREA5_SCHEMAS:
        from area5_validation import validate as validate_area5
        return validate_area5(result,packet,kind)
    if kind in ('scope','scope_strict'):
        return scope_analysis.validate(result,packet,kind)
    if kind in ('real','real_strict'):
        from real_schema import validate as validate_real
        return validate_real(result,packet,kind)
    if kind.startswith('core_'):
        from core_schema import validate as validate_core
        return validate_core(result,packet,kind)
    if kind in AREA3_SCHEMAS:
        from area3_schema import validate as validate_area3
        return validate_area3(result,packet,kind)
    if kind in AREA2_SCHEMAS:
        from area2_schema import validate as validate_area2
        return validate_area2(result,packet,kind)
    jsonschema.validate(result,SCHEMAS[kind])
    if result['packet_id']!=packet['packet_id']: raise ValueError('packet_id mismatch')
    turns={x['turn']:x for x in packet['turns']}
    def evidence(item):
        if not item['evidence']: raise ValueError('Missing evidence')
        for e in item['evidence']:
            if turns.get(e['turn'],{}).get(e['channel']) is None:
                raise ValueError(f'Evidence source missing at {e["turn"]}/{e["channel"]}')
    def temporal(item,a,b):
        evidence(item)
        if not a in turns or not b in turns or not a<b or b<packet['scope']['client_start']:
            raise ValueError('Temporal event outside scored client scope')
        if not {a,b}<={e['turn'] for e in item['evidence']}:
            raise ValueError('Temporal event needs evidence at both turns')
        if not any(e['turn']==a and e['channel']=='inner' for e in item['evidence']):
            raise ValueError('Temporal event needs the earlier inner experience')
    if kind=='public':
        actions=result['counselor_actions']
        expected={t for t,v in turns.items() if t>=packet['scope']['counselor_start'] and 'counselor' in v}
        if len(actions)!=len(expected) or {a['turn'] for a in actions}!=expected:
            raise ValueError('counselor_actions must cover every scored counselor turn once')
        for a in actions:
            evidence(a);target=a['target_turn']
            if target is not None and (a['check'] not in ('initial','further') or target not in turns or target>a['turn'] or (target==a['turn'] and a['check']!='initial')):
                raise ValueError('Invalid check target')
    else:
        hidden=result['hidden_reactions']
        expected={t for t,v in turns.items() if 'client' in v and 'inner' in v}
        if len(hidden)!=len(expected) or {h['turn'] for h in hidden}!=expected:
            raise ValueError('hidden_reactions must cover all client turns once')
        for h in hidden:
            evidence(h)
            if h['status'] in ('softened','withheld','opposite') and not {'inner','client'}<={e['channel'] for e in h['evidence'] if e['turn']==h['turn']}:
                raise ValueError('Mismatch needs inner and client evidence at the same turn')
        seen=set()
        for c in result['mind_changes']:
            key=(c['turn'],c['target'].strip())
            if key in seen: raise ValueError('Duplicate mind change')
            seen.add(key);temporal(c,c['previous_turn'],c['turn'])
            if not any(e['turn']==c['turn'] and e['channel']=='inner' for e in c['evidence']):
                raise ValueError('Mind change needs current inner evidence, not disclosure alone')
        seen=set()
        for f in result['followups']:
            key=(f['target_turn'],f['response_turn'])
            if key in seen: raise ValueError('Duplicate followup')
            seen.add(key);temporal(f,*key)
            if f['dynamics']=='undetermined' and f['grounding_score'] is not None:
                raise ValueError('Undetermined dynamics must have null grounding score')
    return result
