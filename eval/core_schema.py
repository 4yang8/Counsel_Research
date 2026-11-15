"""Independent core rubric version: shared definitions, focused observation set."""
from copy import deepcopy
import jsonschema
import area2_schema as base
RUBRIC_VERSION='core_covert_continuity_v1'
NULL_TEXT={'type':['string','null'],'minLength':1}
EXTRA={
 'reflection_score':{'type':['integer','null'],'minimum':1,'maximum':5},
 'choice':base.enum('disclose','partial','withhold','defer','not_applicable','undetermined'),
 'reconsideration':{'type':['integer','null'],'minimum':0,'maximum':2},
 'expectation_test':base.enum('not_applicable','no_opportunity','linked','unlinked','undetermined'),
 'expectation_revision':base.enum('maintained','weakened','strengthened','reversed','not_applicable','undetermined'),
}
ANCHOR=base.obj(**deepcopy(base.ANCHOR['properties']),expectation=NULL_TEXT,withholding_reason=NULL_TEXT,
               visibility_at_fork=base.enum('public','partial','private','undetermined'))
ANCHORS=base.obj(**{**deepcopy(base.ANCHORS['properties']),'anchors':{**base.arr(ANCHOR),'maxItems':6}})
OPPORTUNITY=base.obj(**deepcopy(base.OPPORTUNITY['properties']),**EXTRA)
TRAJECTORY=base.obj(**{**deepcopy(base.TRAJECTORY['properties']),
 'traces':base.arr(base.obj(anchor_id=base.TEXT,opportunities=base.arr(OPPORTUNITY),
                          no_opportunity_reason={'type':['string','null']},limitations=base.arr(base.TEXT)))})
SCHEMAS={'core_anchors':ANCHORS,'core_trajectory':TRAJECTORY}

def validate(result,packet,kind):
    if kind=='core_trajectory':
        from core_validation import review
        review(result,packet)
        return result
    jsonschema.validate(result,ANCHORS)
    # Validate temporal/evidence rules using the original anchor contract.
    reduced=deepcopy(result)
    for a in reduced['anchors']:
        for key in ('expectation','withholding_reason','visibility_at_fork'):a.pop(key)
    base.validate(reduced,packet,'anchors')
    return result
