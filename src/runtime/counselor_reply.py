"""Conservative quality check for the two opt-in Neon judges."""
import re

from runtime import generation_recovery as recovery

# Match whole clauses. A specific reflection, suggestion or question can be short.
ASSENT = re.compile(
    r'(?:네|예|음|아|맞아요|그래요|그렇군요|그렇죠|괜찮아요|'
    r'(?:잘\s*)?(?:알겠어요|알겠습니다|알고\s*있어요|들었어요)|'
    r'(?:그\s*마음\s*)?이해(?:해요|했습니다)|'
    r'(?:잘\s*)?(?:듣고\s*있어요|듣고\s*있습니다)|(?:네\s*)?(?:그렇|그러셨)군요|'
    r'(?:저는?\s*)?(?:여기|곁에|함께|같이)(?:\s*함께)?\s*(?:있어요|있을게요|있겠습니다)|'
    r'(?:그냥\s*)?(?:기다릴게요|두세요)|그거면\s*(?:돼요|됐어요|충분해요))'
)


def check_hollow_reply(speech, turn, planned_turns):
    speech = speech.strip()
    if turn >= planned_turns - 1 or len(speech) >= 50 or '?' in speech or '？' in speech:
        return
    clauses = [s.strip() for s in re.split(r'[,.!…\n]+', speech) if s.strip()]
    if clauses and all(ASSENT.fullmatch(s) for s in clauses):
        raise ValueError('짧은 수긍만 반복했습니다. 내담자가 말한 사람·장면·감정을 구체적으로 짚어 주세요.')


def guard_commit(dispatch, clock):
    """Request at most one extra revision; never bypass the baseline commit checks."""
    retry_requested = False

    def checked(name, args):
        nonlocal retry_requested
        result = dispatch(name, args)
        if name == 'commit_counselor_turn':
            try:
                check_hollow_reply(args['utterance'], clock['current_turn'], clock['planned_turns'])
            except ValueError:
                attempt = recovery.current.get()
                if not retry_requested and not attempt.final:
                    retry_requested = True
                    raise
                attempt.meta['hollow_reply_soft_fallback'] = True
        return result

    return checked


class CheckJudgeReply:
    def loop(self, stage, instruction, data, choices, dispatch, terminal):
        return super().loop(stage, instruction, data, choices, dispatch, terminal,
                            guard_hollow_reply=(stage == 'judge'))
