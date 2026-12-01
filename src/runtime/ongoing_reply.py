"""Bound sendoff corrections locally in ongoing-session variants."""
from runtime import generation_recovery as recovery
from runtime.session_farewell import check_early_goodbye

COUNSELOR_FALLBACK = ('그 이야기는 여기서 잠시 멈춰도 괜찮겠어요. '
                      '방금 나눈 이야기에서 조금 더 살펴보고 싶은 부분이나 마음에 남은 게 있으면 '
                      '편한 만큼 말씀해 주시겠어요?')
COUNSELOR_PIVOT_FALLBACK = ('그 이야기는 여기서 내려놓을게요. 다른 얘기로 옮겨 볼까요? '
                            '요 며칠 일이나 사람 관계에서 마음에 남았던 일이 있으면 편한 것부터 들려주세요.')


def repair_sendoff(text, fallback, *, retry=True, include_bare_closing=False):
    try:
        check_early_goodbye(text, include_sendoff=True, include_bare_closing=include_bare_closing)
    except ValueError:
        attempt = recovery.current.get()
        if attempt is None or retry and not attempt.final:
            raise
        attempt.meta['sendoff_soft_fallback'] = True
        return fallback
    return text
