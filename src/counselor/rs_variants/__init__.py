"""P3rs experiment family; frozen prompts select the original execution paths."""
VERSIONS = ('P3rs_sub_gate', 'P3rs_observe', 'P3rs_ledger', 'P3rs_tools',
            'P3rs_dual', 'P3rs_hypothesis', 'P3rs_review', 'P3rs_full', 'P3rs_followup')

# Each family retains its original ID as the baseline.
SCENE_VARIANTS = {
    f'{family}_{layer}': (family, layer)
    for family in ('P3rs_ledger', 'P3rs_dual')
    for layer in ('guide', 'scene', 'plan')
}
DUAL_PLAN_SCOPE = 'P3rs_dual_plan_scope'
P4_VERSIONS = ('P4', 'P4_edit1')
SCOPE_VERSIONS = (DUAL_PLAN_SCOPE, *P4_VERSIONS)
for version in SCOPE_VERSIONS:
    SCENE_VARIANTS[version] = ('P3rs_dual', 'plan')
VERSIONS += (*SCENE_VARIANTS, 'P4_edit2', 'P4_edit3', 'P4_edit4', 'P4_edit5', 'P4_edit6', 'P4_edit7', 'P4_edit7_harness', 'P4_edit8', 'P4_edit7_harness2', 'P4_edit7_harness3', 'P4_edit7_harness4')
