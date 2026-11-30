"""Local recovery metadata. Concurrent stages never share an attempt's flags."""
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from runtime.experiment_schema import validate

STALL_KINDS = {'short_replies', 'repeated_reflection', 'meta_loop', 'no_active_proposal'}
STALL_HINT = '내담자의 경계를 존중하며 현재 합의 확인·허용된 작은 선택·안내 중 한 문장을 보태 20자 이상으로 작성하세요.'
LENGTH_HINT = '이전 응답이 잘렸습니다. reasoning과 메모 항목을 간결하게 줄여 응답과 도구 호출을 끝까지 완료하세요.'


class IncompleteOutput(ValueError):
    """The output budget may have cut a JSON object or tool call short."""


def length_object(content, schema):
    try:
        value = json.loads(content.strip())
    except json.JSONDecodeError as exc:
        raise IncompleteOutput('길이 제한에서 JSON 객체가 완성되지 않았습니다.') from exc
    if not isinstance(value, dict):
        raise ValueError('길이 제한 복구에는 완전한 JSON 객체 하나가 필요합니다.')
    validate(value, schema)
    return value


@dataclass
class Attempt:
    final: bool
    length_retry: bool
    meta: dict = field(default_factory=dict)


current = ContextVar('local_generation_attempt', default=None)


@contextmanager
def attempt(final, length_retry=False):
    state = Attempt(final, length_retry)
    token = current.set(state)
    try:
        yield state
    finally:
        current.reset(token)


def has_stall(signals):
    return any(s['kind'] in STALL_KINDS for s in signals)


def check_spoken(text):
    meta = r'(?:무발화(?:\s*유지)?|발화하지\s*않음|침묵(?:을?\s*유지(?:한다|함)?)?|(?:세션|회기)\s*종료)'
    if (not re.search('[가-힣]', text) or re.search(r'</?[\w:.-]+(?:\s[^<>]*)?/?>', text)
            or re.search(r'(?:^|[.!?…\n(\[])\s*' + meta + r'\s*(?:$|[)\].!?…\n])', text)):
        raise ValueError('무발화·침묵 지문·XML 없이 한국어 공개 발화를 작성하세요.')


def stagnation(reason, speech):
    state = current.get()
    if not state or not state.final:
        raise ValueError(reason + ' ' + STALL_HINT)
    check_spoken(speech)
    state.meta.update(stagnation_soft_fallback=True, stagnation_reason=reason)
