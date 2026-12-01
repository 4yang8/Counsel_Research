"""Controlled access to contemporaneous private client memories."""
from runtime.neon3 import CLIENTS as NEON3_CLIENTS

PAIR_VERSIONS = ('Q3inner_memory', 'inner_memory_no')
# One version, two branches: a shared prefix is generated once, then continued with past inner
# records provided or withheld (see client/Q3compare_memory/README.md).
COMPARE_VERSION = 'Q3compare_memory'
COMPARE_MODES = ('provided', 'withheld')
# Versions sharing the trait router and the private_position inner stage.
# Same fork design; the inner record also holds the client's stance toward the counselor's latest utterance.
COMPARE_STANCE_VERSION = 'Q3compare_memory_private_position'
LEGACY_CM_VERSIONS = ('cm', 'cm_split', 'cm_temporal', 'cm_state', 'cm_tools', 'cm_review', 'cm_full')
STRICT_POSITION = 'Q3cm_strict_position'
ITEMS_CHOICE = 'Q3cm_strict_items_choice'
RELATIONAL_VERSIONS = ('Q4', 'Q4_edit1', 'Q4_edit2', 'Q4_edit3_pace')
CM_VERSIONS = (*('Q3'+v for v in LEGACY_CM_VERSIONS), 'Q3cm_strict', 'Q3cm_strict_compact',
               'Q3cm_strict_items', 'Q3cm_strict_compact_items', STRICT_POSITION, ITEMS_CHOICE, *RELATIONAL_VERSIONS)
ALL_CM_VERSIONS = (*CM_VERSIONS, *LEGACY_CM_VERSIONS, 'Q4_neon', 'Q4_neon2', 'Q4_neon4', 'Q4_neon5', 'Q4_neon6', 'Q4_neon6_harness', 'Q4_neon7', 'Q4_neon6_harness2', 'Q4_neon6_harness3', 'Q4_neon6_harness4', 'Q4_neon6_harness5', *NEON3_CLIENTS)
COMPARE_VERSIONS = (COMPARE_VERSION, COMPARE_STANCE_VERSION, *ALL_CM_VERSIONS)
INNER_VERSIONS = (*PAIR_VERSIONS, *COMPARE_VERSIONS)
VERSIONS = ('Q3public', 'Q3oracle', 'Q3full', 'Q3select', 'Q3ragtool', *INNER_VERSIONS)
