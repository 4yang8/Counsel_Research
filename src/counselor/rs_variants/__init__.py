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
SCENE_VARIANTS[DUAL_PLAN_SCOPE] = ('P3rs_dual', 'plan')
VERSIONS += tuple(SCENE_VARIANTS)
