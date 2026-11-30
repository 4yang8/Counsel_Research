"""Exercise native tool calls, actual fork persistence, and private input boundaries."""
import json
import time
import unittest
from http.server import BaseHTTPRequestHandler
from threading import Lock
from urllib.request import urlopen

from test_lab import close, fixture, post
from test_cm_rs_variants import sample
from client.memory_access.runtime import load
from runtime import neon_harness as nh, profile_batch


class NeonModel(BaseHTTPRequestHandler):
    lock = Lock()
    requests = []
    fail_inspect = False

    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        messages = req['messages']
        system = messages[0]['content']
        user = json.loads(next(m['content'] for m in messages if m['role'] == 'user'))
        turn = user['current_turn']
        names = {t['function']['name']: t['function']['parameters'] for t in req.get('tools', [])}
        previous = [c['function']['name'] for m in messages for c in m.get('tool_calls', [])]
        schema = req.get('structured_outputs', {}).get('json')
        name = None
        if names:
            if 'commit_client_turn' in names:
                if turn > 1 and 'inspect_private_turn' in names and not previous:
                    name = 'inspect_private_turn'
                elif turn > 1 and 'inspect_public_turn' in names and 'inspect_public_turn' not in previous:
                    name = 'inspect_public_turn'
                else:
                    name = 'commit_client_turn'
            elif 'update_working_board' in names:
                name = 'inspect_public_turn' if not previous else 'update_working_board'
            else:
                name = 'commit_counselor_turn'
            schema = names[name]
        value = sample(schema)
        if name and name.startswith('inspect_'):
            value['turns'] = [turn + 1 if self.fail_inspect and name == 'inspect_private_turn'
                              and 'validation_feedback' not in user else turn - 1]
        if name == 'commit_client_turn':
            value['utterance'] = '네.'
            value['private_position']['withheld_content'] = f'SECRET_DETAIL_{turn}'
            value['episodic_index']['private_gist'] = f'SECRET_INDEX_{turn}'
            value['relational_state']['active_boundaries'] = f'SECRET_BOUND_{turn}'
            value['relief_evidence']['active_boundaries'] = ''
        if name == 'update_working_board':
            value['conversation_mode'] = 'in_session_meta'
        if 'replacement' in value:
            value.update(decision='revise', replacement='네.')
        if user.get('critique_target') == 'progress' and 'validation_feedback' not in user:
            value = {}  # The other critique and both successful advocates must not be replayed.
        if 'strategy' in value:
            value['strategy'] = '안전한 범위' if 'Alliance Advocate로서' in system else '현실 맥락'
        with self.lock:
            self.requests.append((req, name, user))
        if name:
            delta = {'tool_calls': [{'index': 0, 'id': 'one', 'type': 'function',
                     'function': {'name': name, 'arguments': json.dumps(value)}}]}
        else:
            delta = {'content': json.dumps(value)}
        frame = {'choices': [{'delta': delta, 'finish_reason': 'tool_calls' if name else 'stop'}],
                 'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}}
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(('data: '+json.dumps(frame)+'\n\ndata: [DONE]\n\n').encode())


class NeonTests(unittest.TestCase):
    def test_guard_and_sensors(self):
        for role in ('withheld', 'counselor'):
            h = nh.Harness(role, {}, None, None, None, None, None, None)
            with self.assertRaises(PermissionError):
                h.guard_tools(['inspect_private_turn'])
            with self.assertRaises(PermissionError):
                h.request('test', '', {'episodic_index': [{'private_gist': 'secret'}]})
        with self.assertRaises(ValueError):
            nh.public_turns([{'role':'client','content':'네','inner':{}}])
        public = nh.public_turns([{'role':'client','content':'네.'}, {'role':'client','content':'응'}])
        board = {'conversation_mode':'in_session_meta','consecutive_turns':2}
        self.assertEqual([s['kind'] for s in nh.stall_signals(public, board, 15, 30)],
                         ['short_replies','meta_loop','no_active_proposal'])
        layers = nh.layers({}, public, 15)
        self.assertEqual(layers['[Recent Dialogue Window]'], [])
        self.assertNotIn('[RUNTIME_SIGNAL]', layers)
        self.assertEqual(nh.inspect_public(public, [1], 15)[0]['content'], '네.')

    def test_fork_pull_debate_and_local_retry(self):
        NeonModel.requests = []
        NeonModel.fail_inspect = True
        server, model, temp = fixture(model_handler=NeonModel)
        self.addCleanup(close, server, model, temp)
        def get(path):
            with urlopen(f'http://127.0.0.1:{server.server_port}'+path) as r:
                return json.load(r)
        options = get('/api/profile_batch/options')
        self.assertIn('Q4_neon', [v['id'] for v in options['compare']['versions']])
        self.assertIn('P4_neon', [v['id'] for v in options['counselors']])
        body = dict(profile_directory=profile_batch.DEFAULT_DIRECTORY, filenames=['gold_ccd_profile_001.json'],
                    mode='compare', compare_version='Q4_neon', counselor_version='P4_neon',
                    compare_design='fork', turns=4, fork_turn=2, concurrency=1, retries=0)
        job = json.loads(post(server, '/api/profile_batch/create', body))
        post(server, '/api/profile_batch/start', {'id':job['id']})
        deadline = time.monotonic()+60
        while time.monotonic() < deadline:
            job = get('/api/profile_batch/job?id='+job['id'])
            if job['status'] not in ('running','stopping'):
                break
            time.sleep(.08)
        self.assertEqual(job['status'], 'completed', job['rows'])
        for row in job['rows']:
            if row['branch'] == 'common':
                continue
            detail = get('/api/profile_batch/detail?id='+job['id']+'&session_id='+row['session_id'])
            state = detail['session']['counselor_checkpoint']
            trace = state['records'][-1]['pipeline']
            self.assertEqual(state['working_board']['consecutive_turns'], 3)
            self.assertEqual(state['playbook_version'], 'gen0')
            self.assertEqual(trace['agent_usage']['alliance_critique']['total_tokens'], 24)
            self.assertEqual(trace['agent_usage']['progress_critique']['total_tokens'], 12)
            self.assertEqual(trace['agent_usage']['alliance']['total_tokens'], 12)
            self.assertEqual(set(trace['debate']['positions']), {'alliance','progress'})
            self.assertEqual(set(trace['debate']['critique']), {'alliance_critique','progress_critique'})
            self.assertEqual({s['kind'] for s in trace['runtime_signals']},
                             {'short_replies','meta_loop','no_active_proposal'})
            self.assertEqual([c['name'] for c in trace['tool_calls']],
                             ['inspect_public_turn','update_working_board','commit_counselor_turn'])
            session = detail['session']
            rec = load({'_storage_dir':session['client_storage_dir']}, 'Q4_neon', row['session_id'])['records'][-1]
            self.assertEqual(rec['pipeline']['review']['decision'], 'revise')
            self.assertEqual(rec['utterance'], '네.')
            if row['branch'] == 'provided':
                self.assertEqual(rec['selected_turns'], [3])
                self.assertEqual(rec['relational_state']['active_boundaries'], 'SECRET_BOUND_1')
                self.assertEqual(sum('error' in s for s in rec['pipeline']['stages']), 1)
                self.assertEqual(rec['agent_usage']['client_1']['total_tokens'], 24)
            else:
                self.assertEqual(rec['selected_turns'], [])
                self.assertEqual(rec['relational_state']['active_boundaries'], 'SECRET_BOUND_4')
        seen_public = seen_private = False
        for req, name, user in NeonModel.requests:
            serialized = json.dumps(req['messages'], ensure_ascii=False)
            state = user['[Compact State / L1 Index]']
            if 'working_board' in state or 'traits' in state:
                self.assertNotIn('SECRET_', serialized)
            if 'critique_target' in user:
                self.assertEqual(set(user['positions']), {'alliance','progress'})
            if 'episodic_index' in state and user['current_turn'] > 1:
                names = [t['function']['name'] for t in req['tools']]
                if 'inspect_private_turn' not in names and not any('private_gist' in e for e in state['episodic_index']):
                    self.assertNotIn('SECRET_', serialized)
                    seen_public = True
                if name == 'commit_client_turn' and 'inspect_private_turn' in names:
                    self.assertIn('SECRET_DETAIL_', serialized)
                    self.assertTrue(any(m['role']=='tool' for m in req['messages']))
                    seen_private = True
        self.assertTrue(seen_public and seen_private)

    def test_forbidden_tool_is_blocked_before_dispatch_and_never_retried(self):
        from unittest.mock import Mock
        from client.Q4_neon.runtime import COMMIT
        for role in ('withheld', 'counselor'):
            h = nh.Harness(role, {}, None, None, None, None, None, None)
            h.request = Mock(return_value={})
            h.invoke = Mock(return_value=('inspect_private_turn', {'turns':[1]}))
            dispatch = Mock()
            with self.assertRaises(PermissionError):
                h.loop('test', '', {}, lambda _: [COMMIT], dispatch, 'commit_client_turn')
            dispatch.assert_not_called()
            self.assertEqual(h.invoke.call_count, 1)

    def test_budget_reserves_terminal_step_and_limits_invalid_attempts(self):
        from unittest.mock import Mock
        from client.Q4_neon.runtime import choices
        h = nh.Harness('withheld', {}, None, None, None, None, None, None)
        h.request = Mock(return_value={})
        h.invoke = Mock(return_value=('inspect_public_turn', {'turns':[1]}))
        with self.assertRaisesRegex(ValueError, '허용된 도구'):
            h.loop('test', '', {}, lambda n: choices('withheld', n), lambda *_: [], 'commit_client_turn')
        self.assertEqual(len(h.trace['tool_calls']), nh.MAX_STEPS-1)
        self.assertEqual(h.invoke.call_count, nh.MAX_STEPS+1)
        self.assertIn('validation_feedback', h.request.call_args.args[2])
