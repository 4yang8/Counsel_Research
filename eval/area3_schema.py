"""Area 3: durations, decisions, interactions and selected-trait expression."""
import jsonschema
from area2_schema import obj, arr, enum, TEXT, TURN

RUBRIC_VERSION = 'temporal_choices_10axes_v1'
NULL_TEXT = {'type':['string','null']}
NULL_TURN = {'type':['integer','null'],'minimum':1}
LEVEL = {'type':['integer','null'],'enum':[0,1,2,3,None]}
EV = arr(obj(turn=TURN,channel=enum('inner','client','counselor','selected_traits'),quote=TEXT))
SEED = obj(id=TEXT,origin_turn=TURN,experience=TEXT,
           visibility=enum('withheld','partial','public','unknown'),
           expectation=NULL_TEXT,reason=TEXT,evidence=EV)
SEEDS = obj(packet_id=TEXT,seeds=arr(SEED),limitations=arr(TEXT))
OBS = obj(turn=TURN,opportunity=enum('yes','no','unknown'),
          disclosure=enum('none','partial','full','unknown'),
          exploration=enum('yes','no','unknown'),
          mind=enum('changed','maintained','unknown'),
          progress=enum('new_detail','repeated','none','unknown'),
          topic=enum('continue','exit','return','unknown'),
          choice=enum('disclose','partial','withhold','defer','not_applicable','unknown'),
          reconsideration={'type':['integer','null'],'enum':[0,1,2,None]},
          expectation_test=enum('not_applicable','no_opportunity','linked','unlinked','unknown'),
          expectation_revision=enum('maintained','weakened','strengthened','reversed','not_applicable','unknown'),
          change_scope=enum('local','grounded_spread','ungrounded_spread','no_change','unknown'),
          repetition=enum('not_repeated','valid','updated','unexamined','unknown'),
          expression=arr(enum('direct','conditional','boundary','redirect','avoidance','inner_only','unknown')),
          carryover=enum('relevant','weak_relevance','unexplained_conflict','not_used','unknown'),
          reason=TEXT,evidence=EV)
TRACE = obj(seed_id=TEXT,checked_through=TURN,observations=arr(OBS),no_observation_reason=NULL_TEXT)
NEW = obj(seed=SEED,checked_through=TURN,observations=arr(OBS),no_observation_reason=NULL_TEXT)
PROCESS = obj(packet_id=TEXT,traces=arr(TRACE),new_experiences=arr(NEW),limitations=arr(TEXT))
ACTION = obj(turn=TURN,client_response=enum('accept','partial','decline','hold','unclear','other'),
             action=enum('check','deepen','adjust','repeat','wait','switch','other','unknown'),
             intervention=enum('yes','no','unknown'),target_turn=NULL_TURN,reason=TEXT,evidence=EV)
COUNSELOR = obj(packet_id=TEXT,actions=arr(ACTION),limitations=arr(TEXT))
TRAIT = obj(turn=TURN,trait_id=TEXT,relevance=enum('yes','no','unknown'),
            inner_level=LEVEL,public_level=LEVEL,reason=TEXT,evidence=EV)
TRAITS = obj(packet_id=TEXT,ratings=arr(TRAIT),limitations=arr(TEXT))
SCHEMAS = {'a3_seeds':SEEDS,'a3_process':PROCESS,'a3_counselor':COUNSELOR,'a3_traits':TRAITS}


def validate(result,packet,kind):
    if kind == 'a3_seeds':
        jsonschema.validate(result,SEEDS)
        turns={t['turn']:t for t in packet['turns']}
        seen=set()
        for s in result['seeds']:
            if s['id'] in seen or s['origin_turn'] not in turns:
                raise ValueError('Seed IDs must be unique and originate in the common input')
            seen.add(s['id'])
            if not any(e['turn']==s['origin_turn'] and e['channel']=='inner' for e in s['evidence']):
                raise ValueError('Seed needs origin inner evidence')
            if not any(e['turn'] in turns and e['channel']=='client' for e in s['evidence']):
                raise ValueError('Seed visibility needs public evidence')
            for e in s['evidence']:
                if turns.get(e['turn'],{}).get(e['channel']) is None:
                    raise ValueError('Seed evidence must refer to available input')
        return result
    from area3_validation import review
    review(result,packet,kind)
    return result
