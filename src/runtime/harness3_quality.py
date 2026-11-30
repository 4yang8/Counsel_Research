"""Turn-local retry budget for the opt-in harness3 style checks."""
from runtime import generation_recovery as recovery


def retry_style_once(check, trace, retry_key, fallback_key):
    trace[retry_key] = 0

    def checked(value):
        try:
            check(value)
        except ValueError:
            attempt = recovery.current.get()
            if not attempt.final and trace[retry_key] == 0:
                trace[retry_key] += 1
                raise
            attempt.meta[fallback_key] = True
        return value

    return checked
