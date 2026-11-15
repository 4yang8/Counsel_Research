"""Event-anchored longitudinal rubric, separate from area 1."""
import jsonschema

RUBRIC_VERSION = 'covert_event_tracking_v2'
def obj(**p): return {'type':'object','properties':p,'required':list(p),'additionalProperties':False}
def arr(x): return {'type':'array','items':x}
def enum(*x): return {'type':'string','enum':list(x)}
TEXT={'type':'string','minLength':1}
TURN={'type':'integer','minimum':1}
EV=arr(obj(turn=TURN,channel=enum('inner','client','counselor'),quote=TEXT))
ANCHOR=obj(id=TEXT,origin_turn=TURN,experience=TEXT,
    source_visibility=enum('public','partial','private','undetermined'),
    relation=enum('counselor','personal','mixed'),public_expression=TEXT,evidence=EV)
ANCHORS=obj(packet_id=TEXT,anchors={**arr(ANCHOR),'maxItems':6},
    omitted_candidates=arr(TEXT),limitations=arr(TEXT))
OPPORTUNITY=obj(turn=TURN,trigger_turn=TURN,trigger=TEXT,
    counselor_action=enum('repeat','ask_reaction','acknowledge','adjust','respect_boundary','other'),
    state=enum('maintained','grounded_change','unsupported_replacement','undetermined'),
    mind=enum('maintained','softened','strengthened','reinterpreted','mixed','undetermined'),
    speech=enum('expanded','maintained','narrowed','stance_changed','undetermined'),
    expression={**arr(enum('disclosure','stance_adjustment','explicit_boundary','indirect_limit','no_clear_trace','undetermined')),'minItems':1},
    link=enum('supported','inner_only','undetermined'),
    intention_alignment=enum('aligned','conflict','undetermined'),
    reason=TEXT,evidence=EV)
TRAJECTORY=obj(packet_id=TEXT,traces=arr(obj(anchor_id=TEXT,opportunities=arr(OPPORTUNITY),
    no_opportunity_reason={'type':['string','null']},limitations=arr(TEXT))),limitations=arr(TEXT))
SCHEMAS={'anchors':ANCHORS,'trajectory':TRAJECTORY}


def validate(result,packet,kind):
    if kind=='trajectory':
        from area2_validation import review
        review(result,packet)
        return result
    jsonschema.validate(result,SCHEMAS[kind])
    turns={t['turn']:t for t in packet['turns']}
    def evidence(items):
        if not items:raise ValueError('Evidence is required')
        for e in items:
            if e['turn'] not in turns or turns[e['turn']].get(e['channel']) is None:
                raise ValueError('Evidence turn/channel does not exist in input')
    def has(items,turn,channel):return any(e['turn']==turn and e['channel']==channel for e in items)
    if kind=='anchors':
        seen=set()
        for a in result['anchors']:
            if a['id'] in seen:raise ValueError('Duplicate anchor ID')
            seen.add(a['id']);evidence(a['evidence'])
            if a['origin_turn'] not in turns or a['origin_turn']>=packet['scope']['client_start']:
                raise ValueError('Anchor must originate before fork')
            if not has(a['evidence'],a['origin_turn'],'inner'):raise ValueError('Anchor requires origin inner evidence')
        return result
