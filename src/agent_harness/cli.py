"""CLI: a thin client of the same Service (policy, lock, state) the IDE uses."""
import argparse, asyncio, json, shlex, sys
from pathlib import Path
from .ide import Service, DEFAULT_STATE_DIR, default_provider
from .state import State

EXIT={'checks_passed':0,'unverified':3,'paused':4}

def parser():
    p=argparse.ArgumentParser(description='Python-first agent harness (engineering preview)')
    p.add_argument('task',nargs='?'); p.add_argument('--workspace',default='.')
    p.add_argument('--provider',choices=['openai','anthropic','fixture']); p.add_argument('--model')
    p.add_argument('--state-dir',default=DEFAULT_STATE_DIR,help='Service state directory, shared with the IDE')
    p.add_argument('--state',help='v0.2 runs database; only valid with --inspect')
    p.add_argument('--mode',choices=['inspect','edit','execute'],help='Permission mode (default: inspect, or execute when --execution is set)')
    p.add_argument('--image',action='append',default=[],help='Workspace-relative image attachment; bytes sent to model')
    p.add_argument('--execution',choices=['disabled','sandbox','docker','trusted-local'],default='disabled',help='sandbox = bubblewrap+seccomp+cgroup, no network (recommended)')
    p.add_argument('--sandbox-read',action='append',default=[],metavar='DIR',help='Extra read-only directory visible in the sandbox (e.g. a toolchain under $HOME)')
    p.add_argument('--docker-image'); p.add_argument('--verify',help='Operator-defined verification argv, parsed with shlex')
    p.add_argument('--max-turns',type=int); p.add_argument('--max-calls',type=int); p.add_argument('--max-seconds',type=int)
    p.add_argument('--max-tokens',type=int,help='Run token budget (input+output from provider usage); runs stop if usage is not reported')
    p.add_argument('--context-window',type=int,help='Override the model context window (tokens) when the endpoint does not publish it')
    p.add_argument('--max-output',type=int,help='Override the model max output tokens')
    p.add_argument('--list-models',action='store_true',help='List models offered by the configured --provider endpoint')
    p.add_argument('--resume',metavar='RUN_ID'); p.add_argument('--pause-after-turns',type=int)
    p.add_argument('--inspect',metavar='RUN_ID',help='Inspect saved run summary and action journal, without calling a model')
    p.add_argument('--recover',metavar='RUN_ID',help='Reconcile a run interrupted while executing tools (no model call)')
    p.add_argument('--undo',metavar='RUN_ID',help='Restore files changed by a run, only where content is unchanged since')
    p.add_argument('--probe',action='store_true',help='Report execution backend capabilities (read-only)')
    p.add_argument('--language-server',metavar='JSON',help='Headless language server for code_intel, e.g. \'{"command": ["dart", "language-server", "--protocol=lsp"], "extensions": [".dart"], "language_id": "dart"}\' (started only with an execution backend)')
    p.add_argument('--enable-web-search',action='store_true'); return p

def message(a):
    """Translate arguments into one service request; the Service validates everything."""
    if a.inspect: return {'op':'inspect','run_id':a.inspect}
    if a.list_models: return {'op':'models','provider':a.provider,'refresh':True}
    if a.undo: return {'op':'undo','run_id':a.undo}
    msg={'execution':a.execution,'docker_image':a.docker_image,'sandbox_read':[str(Path(x).expanduser()) for x in a.sandbox_read]}
    if a.probe: return {'op':'probe',**msg}
    if a.state: raise ValueError('--state is only supported with --inspect; runs now live in --state-dir')
    if a.execution!='disabled':
        if a.execution!='sandbox': print('WARNING: trusted-local is NOT sandboxed. Commands run with host user permissions.' if a.execution=='trusted-local' else 'WARNING: Docker backend isolation is not verified.',file=sys.stderr)
        # The operator typed the backend on the command line: that is the execution grant.
        msg['confirm_execution']=True
    msg.update(provider=a.provider,model=a.model,mode=a.mode or ('execute' if a.execution!='disabled' else 'inspect'),web_search=a.enable_web_search)
    if a.pause_after_turns is not None: msg['pause_after_turns']=a.pause_after_turns
    if a.language_server: msg['language_server']=json.loads(a.language_server)
    if a.resume or a.recover:
        if a.task or a.image or a.verify: raise ValueError('resume uses saved task, attachments and verification; do not override them')
        return {'op':'resume' if a.resume else 'recover','run_id':a.resume or a.recover,**msg}
    if not a.task or not a.provider or not a.model: raise ValueError('task, --provider and --model are required; model IDs must be selected explicitly')
    msg.update(task=a.task,images=a.image)
    if a.verify: msg['verify']=shlex.split(a.verify)
    for k in ('max_turns','max_calls','max_seconds','max_tokens','context_window','max_output'):
        if getattr(a,k) is not None: msg[k]=getattr(a,k)
    return {'op':'start',**msg}

async def run(a,provider_factory=default_provider):
    msg=message(a)
    if a.state:
        state=State(a.state)
        try:
            status,data=state.load(a.inspect); print(json.dumps({'status':status,**{k:v for k,v in data.items() if k not in ('history','task')}},indent=2)); return 0
        finally: state.close()
    replies=[]
    def send(m):
        if m.get('event')=='run_event':
            if m['kind']=='text': print(m['data'],end='',flush=True)
            else: print('\n'+json.dumps({'event':m['kind'],'data':m['data']}),file=sys.stderr,flush=True)
        else: replies.append(m)
    svc=Service(Path(a.workspace),a.state_dir,send,provider_factory)
    try:
        await svc.handle({'id':1,**msg})
        reply=next(m for m in replies if m.get('id')==1)
        if not reply['ok']: raise ValueError(reply['error'])
        if msg['op'] not in ('start','resume'):
            print(json.dumps({k:v for k,v in reply.items() if k not in ('event','id')},indent=2))
            return 0 if reply.get('undo_ok',True) else 1
        print(f'run_id={reply["run_id"]}',file=sys.stderr)
        await asyncio.gather(svc.active,return_exceptions=True)
        status=next(m for m in reversed(replies) if m.get('event')=='finished')['status']
        print(); return EXIT.get(status,1)
    finally: await svc.close()

def main():
    try: return asyncio.run(run(parser().parse_args()))
    except (ValueError,ImportError,OSError,RuntimeError) as exc: print(f'Configuration error: {exc}',file=sys.stderr); return 2
    except KeyboardInterrupt: return 130

if __name__=='__main__': sys.exit(main())
