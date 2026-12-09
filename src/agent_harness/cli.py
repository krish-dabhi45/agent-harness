import argparse, asyncio, json, os, shlex, sys
from pathlib import Path
from .state import State
from .tools import Tools, image_data
from .execution import Executor
from .kernel import Kernel
from .providers import OpenAIProvider, AnthropicProvider

def parser():
    p=argparse.ArgumentParser(description='Python-first agent harness (engineering preview)')
    p.add_argument('task',nargs='?'); p.add_argument('--workspace',default='.')
    p.add_argument('--provider',choices=['openai','anthropic']); p.add_argument('--model')
    p.add_argument('--state',default='~/.local/state/agent-harness/runs.sqlite3')
    p.add_argument('--image',action='append',default=[],help='Explicit image attachment path; bytes sent to model')
    p.add_argument('--execution',choices=['disabled','docker','trusted-local'],default='disabled')
    p.add_argument('--docker-image'); p.add_argument('--verify',help='Operator-defined verification argv, parsed with shlex')
    p.add_argument('--max-turns',type=int,default=20); p.add_argument('--max-calls',type=int,default=100); p.add_argument('--max-seconds',type=int,default=600)
    p.add_argument('--resume',metavar='RUN_ID'); p.add_argument('--pause-after-turns',type=int)
    p.add_argument('--inspect',metavar='RUN_ID',help='Inspect saved run summary, without calling a model')
    p.add_argument('--enable-web-search',action='store_true'); return p

async def run(a):
    state=State(a.state)
    try:
        if a.inspect:
            status,data=state.load(a.inspect); print(json.dumps({'status':status,**{k:v for k,v in data.items() if k not in ('history','task')}},indent=2)); return 0
        if (not a.task and not a.resume) or not a.provider or not a.model: raise ValueError('task, --provider and --model are required; model IDs must be selected explicitly')
        if min(a.max_turns,a.max_calls,a.max_seconds)<1: raise ValueError('budgets must be positive')
        if a.pause_after_turns is not None and a.pause_after_turns<1: raise ValueError('pause-after-turns must be positive')
        if a.resume and (a.task or a.image or a.verify): raise ValueError('resume uses saved task, attachments and verification; do not override them')
        if a.execution=='docker' and not a.docker_image: raise ValueError('--docker-image is required')
        if a.verify and a.execution=='disabled': raise ValueError('--verify needs a command execution backend')
        key='OPENAI_API_KEY' if a.provider=='openai' else 'ANTHROPIC_API_KEY'
        if not os.environ.get(key): raise ValueError(f'{key} is not configured; set it locally, never paste credentials into the chat')
        search=os.environ.get('BRAVE_SEARCH_API_KEY') if a.enable_web_search else None
        if a.enable_web_search and not search: raise ValueError('BRAVE_SEARCH_API_KEY is not configured')
        root=Path(a.workspace).resolve(strict=True)
        if Path(a.state).expanduser().resolve().is_relative_to(root): raise ValueError('state database must live outside the workspace')
        if a.execution=='trusted-local': print('WARNING: trusted-local is NOT sandboxed. Commands run with host user permissions.',file=sys.stderr)
        provider=(OpenAIProvider if a.provider=='openai' else AnthropicProvider)(a.model)
        tools=Tools(root,Executor(root,a.execution,a.docker_image),search)
        def emit(kind,payload):
            if kind=='text': print(payload,end='',flush=True)
            elif kind!='tool_delta': print('\n'+json.dumps({'event':kind,'data':payload}),file=sys.stderr,flush=True)
        try:
            k=Kernel(provider,tools,state,max_turns=a.max_turns,max_calls=a.max_calls,max_seconds=a.max_seconds,emit=emit)
            rid=a.resume or k.create(a.task,[image_data(Path(x)) for x in a.image],shlex.split(a.verify) if a.verify else None)
            print(f'run_id={rid}',file=sys.stderr)
            status,_=await k.run(rid,pause_after_turns=a.pause_after_turns); print(); return 0 if status=='checks_passed' else 3 if status=='unverified' else 4 if status=='paused' else 1
        finally: await tools.close(); await provider.close()
    finally: state.close()

def main():
    try: return asyncio.run(run(parser().parse_args()))
    except (ValueError,ImportError,OSError,RuntimeError) as exc: print(f'Configuration error: {exc}',file=sys.stderr); return 2
    except KeyboardInterrupt: return 130

if __name__=='__main__': sys.exit(main())
