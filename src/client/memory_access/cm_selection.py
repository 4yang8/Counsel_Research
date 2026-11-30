"""Retry Q4 memory selection on confirmed input-size rejection."""
import re
from contextlib import contextmanager
from io import BytesIO
from urllib.error import HTTPError

from runtime.experiment_schema import obj
from client.Q3.tool_loop import EmptyTextResponse

from .memory import chunk


class SelectionOverflow(RuntimeError):
    """A smaller memory candidate list can be tried for this request."""


_CONTEXT_LIMIT = re.compile(
    r'context_length_exceeded|maximum context length (?:is|of) [\d,]+|'
    r'prompt.{0,65}(?:longer than|exceeds) the maximum model length|'
    r'(?:input|prompt) \(\d+ tokens\) is longer than the model.{0,4} context length|'
    r'(?:input|prompt) tokens? must be (?:fewer|less) than|'
    r'(?:input|prompt) (?:token count|length|is too long|tokens?)[^\n]{0,100}'
    r'(?:exceed|too long|longer than|greater than|maximum context length)|'
    r'(?:input|prompt) is too long for (?:the |this )?model|'
    r'(?:context window|context length) (?:has been |is )?exceeded',
    re.IGNORECASE,
)


@contextmanager
def detect_server_overflow(max_tokens=None):
    """HTTP rejections carry details in a readable body; streamed errors use ValueError."""
    try:
        yield
    except HTTPError as exc:
        if exc.code not in (400, 413, 422):
            raise
        with exc:
            body = exc.read()
        if _CONTEXT_LIMIT.search(body.decode('utf-8', errors='replace')):
            raise SelectionOverflow('server_context_limit') from exc
        # Preserve status and body for the normal batch error reporter.
        raise HTTPError(exc.url, exc.code, exc.reason, exc.headers, BytesIO(body)) from exc
    except EmptyTextResponse as exc:
        prompt = exc.usage.get('prompt_tokens', 0)
        completion = exc.usage.get('completion_tokens', 0)
        total = exc.usage.get('total_tokens', 0)
        # A long input left less output room than requested. Ordinary exhaustion
        # of the requested output budget still goes through the normal retry.
        if (exc.finish_reason == 'length' and isinstance(max_tokens, int)
                and 0 < completion < max_tokens and prompt > 0 and total == prompt + completion):
            raise SelectionOverflow('shortened_output_budget') from exc
        raise
    except ValueError as exc:
        message = str(exc)
        # Only model error frames carry these shapes. Parser and schema failures
        # keep the ordinary same-input repair policy.
        if message.startswith('모델 오류 응답:') or message.startswith(('{', '"')):
            if _CONTEXT_LIMIT.search(message):
                raise SelectionOverflow('server_context_limit') from exc
        raise


def select(records, source, ask, prompt, report_drop=None):
    candidates = [chunk(r) for r in records]
    turns = [r['turn'] for r in candidates]
    dropped = []
    selected = []
    for start in range(len(turns)):
        remaining = turns[start:]
        schema = obj(turns={'type':'array', 'items':{'type':'integer','enum':remaining},
                            'maxItems':3, 'uniqueItems':True})
        try:
            answer = ask('selection', {**source,'private_turns':candidates[start:],'max_turns':3},
                         schema, instruction=prompt)
        except SelectionOverflow as exc:
            if report_drop is None:
                raise
            drop = {'turn':remaining[0], 'reason':str(exc)}
            dropped.append(drop)
            report_drop(drop)
            continue
        selected = answer['turns']
        break

    audit = {'selected_turns':selected, 'source_count':len(turns)}
    if report_drop is not None:
        audit.update(candidate_turns=turns[len(dropped):], excluded=dropped)
    return [r for r in candidates if r['turn'] in selected], audit


def candidate_view(record, width):
    def brief(value):
        return ' '.join(value.split())[:width] if isinstance(value, str) else ''

    inner = record['inner']
    row = {'turn':record['turn'], 'public_gist':brief(record['utterance'])}
    # The seed API also accepts free-text memories predating the structured schema.
    if isinstance(inner, str):
        return {**row, 'inner_gist':brief(inner)}
    position = inner.get('private_position')
    position = position if isinstance(position, dict) else {}
    appraisal = inner.get('appraisal')
    row['immediate_feeling'] = brief(appraisal.get('immediate_feeling') if isinstance(appraisal, dict) else appraisal)
    for key in ('withheld_content', 'withholding_reason', 'intended_message'):
        value = position.get(key, '')
        # Keep both lines when a long personal detail precedes the counselor reaction.
        lines = value.splitlines() if isinstance(value, str) else []
        if len(lines) == 2 and lines[1].startswith('상담사 반응:'):
            limit = (width - 1) // 2
            row[key] = ' '.join(brief(line)[:limit] for line in lines)
        else:
            row[key] = brief(value)
    return row


def select_compact(records, source, ask, prompt):
    """Keep every turn eligible on every attempt. Only materialize the selected originals."""
    turns = [r['turn'] for r in records]
    schema = obj(turns={'type':'array', 'items':{'type':'integer','enum':turns},
                        'maxItems':3, 'uniqueItems':True})
    prompt += '\nprivate_turns에는 턴별 발화와 비공개 반응을 짧게 발췌한 색인이 있습니다. 선택한 턴의 원문은 본 단계에 전달됩니다.'
    for width in (64, 32, 16):
        data = {**source, 'private_turns': [candidate_view(r, width) for r in records], 'max_turns':3}
        try:
            selected = ask('selection', data, schema, instruction=prompt)['turns']
            break
        except SelectionOverflow:
            if width == 16:
                raise
    audit = {'selected_turns': selected, 'source_count': len(turns), 'candidate_turns': turns,
             'excluded': [], 'candidate_field_chars': width}
    return [chunk(r) for r in records if r['turn'] in selected], audit
