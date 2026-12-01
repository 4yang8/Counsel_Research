"""Project each model input; board routing and turn validation keep the original turn numbers."""
from counselor.clinical_skills.loader import load_skill, select_clinical_skill
from runtime import harness_primitives as hp, neon_harness as nh
from runtime.experiment_schema import obj


def prepare(ask, context, previous, trace):
    turn = context['current_turn']
    public = nh.public_turns(context['public_dialogue'])
    thread, checkpoint, event = hp.public_thread(public, turn, previous,
        lambda inputs: ask('compaction', inputs, hp.SUMMARY), gapless_window=True)
    checkpoint['public_clinical_notes'] = previous.get('public_clinical_notes', [])
    nh.public_only(checkpoint)
    trace.update(event, loaded_skills=[], note_ops=[], note_warnings=[])
    latest = next((r['content'] for r in reversed(public) if r['role'] == 'client'), '')
    active_skill = {}

    def projected(stage, data, schema, **kwargs):
        inputs = dict(session_compaction=thread['session_compaction'],
                      public_dialogue=thread['[Recent Dialogue Window]'])
        inputs.update((k, v) for k, v in data.items() if k not in ('public_dialogue', 'numbered_dialogue'))
        inputs['public_clinical_notes'] = checkpoint['public_clinical_notes']
        if stage == 'working_board':
            schema = obj(**schema['properties'], note_ops=hp.note_schema(hp.PUBLIC_KINDS))
            schema['required'].remove('note_ops')
        else:
            if not active_skill:
                key = select_clinical_skill(data, latest, ongoing=True, deepening_v2=True)
                active_skill.update(id=key, guidance=load_skill(key, ongoing=True, deepening_v2=True))
                trace['loaded_skills'].append(key)
            inputs['[Active Clinical Skill]'] = active_skill
        nh.public_only(inputs)
        result = ask(stage, inputs, schema, **kwargs)
        nh.public_only(result)
        if stage == 'working_board':
            result = dict(result)
            notes, applied, warnings = hp.apply_note_ops(checkpoint['public_clinical_notes'],
                                                        result.pop('note_ops', []), turn,
                                                        cap_override=10, resolved_cap_override=3)
            checkpoint['public_clinical_notes'] = notes
            trace['note_ops'] = applied
            trace['note_warnings'].extend(warnings)
        return result

    return projected, checkpoint

