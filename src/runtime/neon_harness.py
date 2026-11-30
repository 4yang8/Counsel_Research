"""Per-turn, bounded model/tool execution shared by the Neon agents."""
import copy
import json
import re
from threading import RLock

from client.Q3.tool_loop import run_turn
from runtime import generation_recovery as recovery
from runtime.experiment_schema import TURN, array, obj, validate, wire

WINDOW = 10
MAX_STEPS = 5
MAX_CHARS = 120_000
PRIVATE_KEYS = frozenset(('inner', 'appraisal', 'private_position', 'private_turns', 'memory_input',
                          'private_notes', 'private_gist', 'relational_state', 'withheld_content', 'withholding_reason',
                          'response_plan', 'turn_goal', 'actual_wish', 'intended_message', 'experience_links'))


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def public_only(value):
    if isinstance(value, dict):
        if PRIVATE_KEYS.intersection(value):
            raise PermissionError('Neon 공개 입력에 비공개 자료가 포함됐습니다.')
        if 'episodic_index' in value and any(set(row) != {'turn', 'public_gist'} for row in value['episodic_index']):
            raise PermissionError('공개 색인에는 공개 요지와 턴 번호만 허용됩니다.')
        for child in value.values():
            public_only(child)
    elif isinstance(value, list):
        for child in value:
            public_only(child)


def public_turns(dialogue):
    """Only these public fields may enter the index, window, or public inspector."""
    counts = {'client': 0, 'counselor': 0}
    turns = []
    for row in dialogue:
        if set(row) != {'role', 'content'} or row['role'] not in counts or not isinstance(row['content'], str):
            raise ValueError('Neon 공개 발화에는 role과 content만 허용됩니다.')
        role = row['role']
        counts[role] += 1
        turns.append({'turn': counts[role], 'role': role, 'content': row['content']})
    return turns


def layers(state, public, turn, signals=(), playbook=None, private=False):
    if not private:
        public_only(state)
    result = {'current_turn': turn, '[Compact State / L1 Index]': state,
              '[Recent Dialogue Window]': [r for r in public if r['turn'] > turn - WINDOW]}
    if signals:
        result['[RUNTIME_SIGNAL]'] = list(signals)
    if playbook is not None:
        public_only(playbook)
        result['[Playbook Slot]'] = playbook
    return result


def stall_signals(public, board, turn, planned):
    replies = [r['content'] for r in public if r['role'] == 'client']
    short = 0
    for reply in reversed(replies):
        if len(re.sub(r'[\W_]+', '', reply)) > 3:
            break
        short += 1
    signals = []
    if short >= 2:
        signals.append({'kind': 'short_replies', 'count': short})
    if board.get('conversation_mode') == 'in_session_meta' and board.get('consecutive_turns', 0) >= 2:
        signals.append({'kind': 'meta_loop', 'count': board['consecutive_turns']})
    if 2 * turn >= planned and not board.get('active_proposals'):
        signals.append({'kind': 'no_active_proposal', 'turn': turn})
    return signals


def tool(name, description, schema):
    return {'type': 'function', 'function': {'name': name, 'description': description, 'parameters': wire(schema)}}


TURN_LIST = obj(turns={**array(TURN, 3), 'minItems': 1, 'uniqueItems': True})
PUBLIC_TOOL = tool('inspect_public_turn', '과거 턴의 상담사와 내담자 공개 발화 원문을 조회합니다.', TURN_LIST)
PRIVATE_TOOL = tool('inspect_private_turn', '과거 턴의 당시 비공개 기록과 실제 발화를 조회합니다.', TURN_LIST)


def inspect_public(public, ids, turn):
    allowed = {r['turn'] for r in public if r['turn'] < turn}
    if len(ids) != len(set(ids)) or not set(ids) <= allowed:
        raise ValueError('조회할 수 있는 과거 공개 턴을 선택하세요.')
    return [r for r in public if r['turn'] in ids]


class Capture:
    """One model-selected native tool call per request. Dispatch follows validation."""
    opts = {'max_calls': 1, 'max_result_chars': 200}
    requires_finalize = True

    def call(self, name, args):
        self.selection = (name, args)
        return {'structuredContent': {'received': True}}

    def terminal_response(self):
        return 'received' if hasattr(self, 'selection') else None


class Harness:
    max_steps = MAX_STEPS
    attempts = 2

    def __init__(self, audience, config, build, upstream, frames, inspect, emit, cancelled, limit=MAX_CHARS):
        if audience not in ('provided', 'withheld', 'counselor'):
            raise ValueError('Neon 실행 역할 오류')
        self.audience = audience
        self.config, self.build, self.transport = config, build, (upstream, frames, inspect)
        self.emit, self.cancelled = emit, cancelled
        self.limit = min(limit, MAX_CHARS)
        self.lock = RLock()
        self.trace = {'stages': [], 'tool_calls': [], 'retrieved_turns': {'public': [], 'private': []},
                      'runtime_signals': [], 'playbook_version': None}
        self.usage = {}

    def guard_tools(self, names):
        if self.audience != 'provided' and 'inspect_private_turn' in names:
            raise PermissionError('이 조건에서 과거 비공개 기록 조회는 차단됩니다.')

    def request(self, stage, instruction, data, *, tools=(), schema=None, history=(), main=False, preview=False):
        if self.audience != 'provided':
            public_only(data)
        tools = list(tools)
        self.guard_tools([t['function']['name'] for t in tools])
        payload = self.build(self.config, {'system_prompt': '[Static Core Role]\n' + instruction,
                            'messages': [{'role': 'user', 'content': encode(data)}],
                            '_reasoning_budget_role': 'main' if main else 'subagent'}, list(tools), preview)
        attempt = recovery.current.get()
        if attempt and attempt.length_retry:
            original = payload.get('max_tokens')
            if type(original) is int and 0 < original < 8192:
                payload['max_tokens'] = min(2 * original, 8192)
                attempt.meta.update(previous_max_tokens=original, max_tokens=payload['max_tokens'])
        payload['messages'].extend(copy.deepcopy(history))
        if tools:
            payload['tool_choice'] = ('required' if len(tools) > 1 else
                                      {'type': 'function', 'function': {'name': tools[0]['function']['name']}})
            payload['parallel_tool_calls'] = False
        if schema:
            payload['structured_outputs'] = {'json': wire(schema)}
        if len(encode(payload)) > self.limit:
            raise RuntimeError(f'{stage} 입력 문자 예산 {self.limit} 초과')
        return payload

    def invoke(self, stage, payload, capture=None):
        final = {}
        usage = {}
        stream_finish = None

        def event(kind, **values):
            nonlocal stream_finish
            if kind == 'done':
                final.update(values)
            if kind == 'chunk':
                for choice in values['data'].get('choices', []):
                    if choice.get('index', 0) == 0 and choice.get('finish_reason'):
                        stream_finish = choice['finish_reason']
                for k, v in (values['data'].get('usage') or {}).items():
                    if type(v) is int:
                        usage[k] = usage.get(k, 0) + v
            if kind == 'tool_result' and values.get('is_error'):
                raise recovery.IncompleteOutput('도구 인자가 완전한 JSON 객체가 아닙니다.')
            with self.lock:
                self.emit('agent_event', agent_id=stage, agent_kind=stage, agent_name=stage,
                          parent_agent_id='main', depth=1, event={'type': kind, **values})
        event('request', payload=copy.deepcopy(payload), iteration=1)
        try:
            run_turn(self.config, payload, capture, *self.transport, event, self.cancelled, [])
        except ValueError as exc:
            missing_tool = capture and stream_finish == 'tool_calls' and '도구를 모두 완료해야' in str(exc)
            if stream_finish == 'length' or missing_tool or (capture and '도구 호출이 정상 완료되지 않았습니다' in str(exc)):
                raise recovery.IncompleteOutput(str(exc)) from exc
            raise
        finally:
            with self.lock:
                target = self.usage.setdefault(stage, {})
                for k, v in usage.items():
                    target[k] = target.get(k, 0) + v
        if final.get('finish_reason') == 'length' and capture is None:
            value = recovery.length_object(final['response'], payload['structured_outputs']['json'])
            attempt = recovery.current.get()
            if attempt:
                attempt.meta['recovered_length_whitespace'] = True
            return value
        if final.get('finish_reason') != 'stop':
            raise ValueError(f'{stage} 응답이 완료되지 않았습니다.')
        return capture.selection if capture else json.loads(final['response'])

    def recover(self, stage, operation):
        feedback = {}
        length_retry = False
        for attempt in range(self.attempts):
            try:
                with recovery.attempt(attempt + 1 == self.attempts, length_retry) as state:
                    result = operation(feedback)
            except ValueError as exc:
                with self.lock:
                    self.trace['stages'].append({'stage': stage, 'attempt': attempt + 1, 'error': str(exc)[:500]})
                if attempt + 1 == self.attempts:
                    raise
                length_retry = isinstance(exc, recovery.IncompleteOutput)
                feedback = {'validation_feedback': str(exc)[:500] + (' ' + recovery.LENGTH_HINT if length_retry else '')}
            else:
                with self.lock:
                    self.trace['stages'].append({'stage': stage, 'attempt': attempt + 1, 'status': 'ok', **state.meta})
                return result

    def structured(self, stage, instruction, data, schema, check=None, *, main=False):
        def step(feedback):
            payload = self.request(stage, instruction, {**data, **feedback}, schema=schema, main=main)
            value = self.invoke(stage, payload)
            validate(value, schema)
            return check(value) if check else value
        return self.recover(stage, step)

    def normalize_arguments(self, name, args):
        return args

    def loop(self, stage, instruction, data, choices, dispatch, terminal, *, guard_hollow_reply=False):
        if guard_hollow_reply:
            from runtime.counselor_reply import guard_commit
            dispatch = guard_commit(dispatch, data['session_progress'])
        history = []
        for step in range(1, self.max_steps + 1):
            allowed = {t['function']['name']: t for t in choices(self.max_steps - step + 1)}
            label = f'{stage}_{step}'
            def action(feedback):
                payload = self.request(label, instruction, {**data, **feedback}, tools=allowed.values(),
                                       history=history, main=True)
                name, args = self.invoke(label, payload, Capture())
                self.guard_tools([name])
                if name not in allowed:
                    raise ValueError('현재 허용된 도구만 호출하세요: ' + ', '.join(allowed))
                args = self.normalize_arguments(name, args)
                validate(args, allowed[name]['function']['parameters'])
                if name.startswith('inspect_') and len(args['turns']) != len(set(args['turns'])):
                    raise ValueError('조회할 턴 번호는 중복 없이 지정하세요.')
                result = dispatch(name, args)
                if self.audience != 'provided':
                    public_only(result)
                if name.startswith('inspect_'):
                    # Refuse an oversized read before it becomes part of subsequent steps.
                    # Reserve space for tool envelopes, validation feedback and the terminal schema.
                    read_chars = len(encode(result)) + len(encode(args)) + 1200
                    if len(encode(payload)) + read_chars > self.limit:
                        raise ValueError('조회 결과가 입력 예산을 넘습니다. 더 적은 턴을 고르거나 현재 정보로 진행하세요.')
                return name, args, result
            name, args, result = self.recover(label, action)
            self.trace['tool_calls'].append({'name': name, 'arguments': args,
                                             'result_summary': '확정' if name == terminal else
                                             f'{len(result)}개 항목 반환'})
            if name == terminal:
                return args
            if name in ('inspect_public_turn', 'inspect_private_turn'):
                turns = self.trace['retrieved_turns'][name.split('_')[1]]
                turns.extend(t for t in args['turns'] if t not in turns)
            call_id = f'neon_{step}'
            history.extend([{'role': 'assistant', 'content': '', 'tool_calls': [{'id': call_id, 'type': 'function',
                             'function': {'name': name, 'arguments': encode(args)}}]},
                            {'role': 'tool', 'tool_call_id': call_id, 'content': encode(result)}])
        raise ValueError('Neon 도구 호출 예산을 소진했습니다.')

    def total(self):
        return {k: sum(stage.get(k, 0) for stage in self.usage.values()) for k in
                {k for stage in self.usage.values() for k in stage}}
