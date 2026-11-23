"""Counselor-side, public scene state for the ledger and dual experiments."""
from runtime.experiment_schema import array, enum, obj

KIND = enum('task_scope', 'ambivalence', 'interpretation', 'goal_priority', 'disclosure_boundary')
NOTE = {'type': 'string', 'maxLength': 220}
ENTRY = obj(kind=KIND, issue=NOTE, counselor_offer=NOTE, client_position=NOTE,
            agreed_scope=NOTE, open_point=NOTE)
STATE = obj(active=array(ENTRY, 1), deferred=array(ENTRY, 2))
PLAN = obj(direction=enum('ordinary', 'open', 'continue', 'switch', 'hold', 'close'),
           focus=enum('none', *KIND['enum']), public_basis=NOTE, next_action=NOTE)

SCOPE_ENTRY = obj(**ENTRY['properties'], agreement_basis=NOTE, pending_result=NOTE)
SCOPE_STATE = obj(active=array(SCOPE_ENTRY, 1), deferred=array(SCOPE_ENTRY, 2))
SCOPE_PLAN = obj(**PLAN['properties'], proposed_action=NOTE,
                 scope_decision=enum('ordinary', 'within_scope', 'offer_choice', 'respect_limit'))
