"""Reject invalid evidence only in the affected comparison dimension."""
from jsonschema import Draft202012Validator as Validator, ValidationError
from area6_schema import SCHEMAS, DIMS


def review(result, packet, kind):
    if not isinstance(result,dict) or set(result) != {'packet_id','ratings'} or result['packet_id'] != packet['packet_id']:
        raise ValueError('잘못된 비교 응답 또는 packet_id')
    ratings = result['ratings']
    if not isinstance(ratings,dict):
        raise ValueError('ratings 객체 필요')
    sides = {s:{t['turn']:t for t in packet['dialogue_'+s]['turns']} for s in ('a','b')}
    kept = {}
    dropped = [dict(path='ratings.'+k,reason='알 수 없는 차원') for k in ratings.keys()-DIMS[kind].keys()]
    for dim in DIMS[kind]:
        try:
            v = ratings.get(dim)
            Validator(SCHEMAS[kind]['properties']['ratings']['properties'][dim]).validate(v)
            if (v['winner']=='tie') != (v['margin']=='none'):
                raise ValueError('무승부와 차이 크기를 확인하세요.')
            for s,turns in sides.items():
                for e in v['evidence_'+s]:
                    if not turns.get(e['turn'],{}).get(e['channel']):
                        raise ValueError(f'{s.upper()} 대화에 없는 턴·채널')
            kept[dim] = v
        except (ValueError,ValidationError) as exc:
            dropped.append(dict(path='ratings.'+dim,reason=getattr(exc,'message',str(exc))))
    status = 'complete' if not dropped else 'partial' if kept else 'unusable'
    return dict(packet_id=result['packet_id'],ratings=kept),dict(quality=status,dropped_items=dropped)
