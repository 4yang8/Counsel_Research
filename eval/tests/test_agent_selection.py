"""Evaluator CLI selection (codex/claude). Mock subprocess only; no network."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import run
from area5 import make_tasks
from area5_schema import RUBRIC_VERSION
from data import read, write, extract
from result_store import initialize, task_state
from test_area5 import independent, anchors


def stream(structured=None,*,tool=None,is_error=False,result='',subtype='success'):
    rows=[{'type':'system','subtype':'init','tools':['StructuredOutput']}]
    if structured is not None:
        rows.append({'type':'assistant','message':{'content':[{'type':'tool_use','name':'StructuredOutput','input':structured}]}})
    if tool:
        rows.append({'type':'assistant','message':{'content':[{'type':'tool_use','name':tool,'input':{}}]}})
    rows.append({'type':'result','subtype':subtype,'is_error':is_error,'result':result,
                 'structured_output':structured,'usage':{'input_tokens':3,'output_tokens':4},'total_cost_usd':0.01})
    return '\n'.join(json.dumps(r) for r in rows)+'\n'


class AgentSelection(unittest.TestCase):
    def test_default_is_codex_and_unknown_rejected(self):
        self.assertEqual(run.agent_of({}),'codex')
        self.assertEqual(run.agent_of({'agent':'claude'}),'claude')
        with self.assertRaises(ValueError):run.agent_of({'agent':'gemini'})

    def test_load_config_flag_overrides_file(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=Path(td)/'c.json';write(cfg,dict(read(run.HERE/'config.json'),agent='codex'))
            ap=run.argument_parser()
            self.assertEqual(run.load_config(ap.parse_args(['--config',str(cfg)]))['agent'],'codex')
            self.assertEqual(run.load_config(ap.parse_args(['--config',str(cfg),'--agent','claude']))['agent'],'claude')
            write(cfg,dict(read(run.HERE/'config.json'),agent='nope'))
            with self.assertRaises(ValueError):run.load_config(ap.parse_args(['--config',str(cfg)]))

    def test_commands(self):
        with tempfile.TemporaryDirectory() as td:
            schema=Path(td)/'s.json';write(schema,{'type':'object'})
            cfg=dict(model='claude-opus-5-5',effort='high')
            c=run.cli_command(dict(cfg,agent='claude'),td,schema,Path(td)/'a.json')
            self.assertEqual(c[:2],['claude','-p'])
            self.assertEqual(c[c.index('--tools')+1],'')
            self.assertEqual(c[c.index('--json-schema')+1],'{"type": "object"}')
            self.assertEqual(c[c.index('--model')+1],'claude-opus-5-5')
            for flag in ('--strict-mcp-config','--no-session-persistence','--disable-slash-commands'):self.assertIn(flag,c)
            x=run.cli_command(dict(cfg,model='gpt-x'),td,schema,Path(td)/'a.json')
            self.assertEqual(x[:2],['codex','exec']);self.assertIn('--output-last-message',x)

    def test_parse_stream(self):
        with tempfile.TemporaryDirectory() as td:
            td=Path(td);ev=td/'e.jsonl';ans=td/'a.json'
            ev.write_text(stream({'x':1}),encoding='utf-8')
            usage=run.read_claude_events(ev,ans)
            self.assertEqual(read(ans),{'x':1});self.assertEqual(usage['output_tokens'],4);self.assertEqual(usage['total_cost_usd'],0.01)
            ev.write_text(stream({'x':1},tool='Bash'),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'used tools'):run.read_claude_events(ev,ans)
            errors=[]
            ev.write_text(stream(None,is_error=True,result='Invalid API key',subtype='error_during_execution'),encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError,'Invalid API key'):run.read_claude_events(ev,ans,errors)
            self.assertEqual(errors,['Invalid API key'])
            ev.write_text(stream(None,result='plain text'),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'structured_output'):run.read_claude_events(ev,ans)

    def test_judge_with_claude_and_fingerprint_differs(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            docs,batches=extract(root,[independent(root)],whole_dialogue=True)
            doc=dict(docs[0],id='d')
            base=dict(read(run.HERE/'config.json'),evaluation_area=5,repeats=1,retries=0,max_input_chars=10**7)
            tasks=make_tasks([doc],1);t=next(x for x in tasks if x['kind']=='area5_public_anchors')
            dest=root/'r'
            initialize(dest,dict(config=base,rubric_version=RUBRIC_VERSION,implementation='test',
                                 prompts=run.rubric_prompts(base),tasks=tasks,batches=batches),[doc])
            from result_store import input_packet
            pid=input_packet(dest,t)['packet_id']
            seen={}
            def fake(command,**kw):
                seen['command']=command;seen['stdin']=kw['input']
                kw['stdout'].write(stream(anchors(pid)));kw['stdout'].flush()
                return type('P',(),dict(returncode=0))()
            claude=dict(base,agent='claude',model='claude-opus-5-5',effort='high')
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(run.judge(dest,t,claude),'completed')
                self.assertEqual(run.judge(dest,t,claude),'cached')
            self.assertEqual(seen['command'][0],'claude')
            state=task_state(dest,t)
            self.assertEqual(state['usage']['output_tokens'],4)
            # same stored result is not reused if the evaluator changes
            def codex_fake(command,**kw):
                write(Path(command[command.index('--output-last-message')+1]),anchors(pid))
                return type('P',(),dict(returncode=0))()
            with patch('run.subprocess.run',side_effect=codex_fake) as m:
                self.assertEqual(run.judge(dest,t,dict(claude,agent='codex')),'completed')
                self.assertEqual(m.call_count,1)

    def test_claude_nonzero_exit_reports_error(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            docs,batches=extract(root,[independent(root)],whole_dialogue=True)
            doc=dict(docs[0],id='d')
            base=dict(read(run.HERE/'config.json'),evaluation_area=5,repeats=1,retries=0,max_input_chars=10**7,agent='claude',model='m',effort='high')
            tasks=make_tasks([doc],1);t=tasks[0];dest=root/'r'
            initialize(dest,dict(config=base,rubric_version=RUBRIC_VERSION,implementation='test',
                                 prompts=run.rubric_prompts(base),tasks=tasks,batches=batches),[doc])
            def fake(command,**kw):
                kw['stderr'].write('boom');kw['stderr'].flush()
                return type('P',(),dict(returncode=1))()
            with patch('run.subprocess.run',side_effect=fake):
                self.assertEqual(run.judge(dest,t,base),'failed')
            self.assertIn('claude exit 1',task_state(dest,t)['error'])


if __name__=='__main__':unittest.main()
