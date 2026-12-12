"""CLI: a thin client of the same Service (policy, lock, state) the IDE uses."""
import argparse, asyncio, json, shlex, sys
from pathlib import Path
from .ide import Service, DEFAULT_STATE_DIR, default_provider
from .state import State

EXIT={'checks_passed':0,'unverified':3,'paused':4}

def parser():
    p=argparse.ArgumentParser(description='Python-first agent harness (engineering preview). Without a task on a terminal: interactive conversation.',
                              fromfile_prefix_chars='@',epilog='@FILE reads arguments from FILE, one per line (e.g. a saved endpoint profile).')
    p.add_argument('task',nargs='?'); p.add_argument('-i','--interactive',action='store_true',help='Interactive conversation (default when no task is given on a terminal)'); p.add_argument('--workspace',default='.')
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
    p.add_argument('--strict-tokens',nargs='?',const='reserve',choices=['reserve','guaranteed'],help='With --max-tokens: reserve each request\'s input plus its output allowance before sending. reserve (default): provider count, else a labelled estimate (can overshoot). guaranteed: send only when the provider can count the input; otherwise stop')
    p.add_argument('--quiet',action='store_true',help='Print only the model\'s answer, errors and one final status line (no progress events)')
    p.add_argument('--line-arguments',action='store_true',help='File tools take text only as arrays of lines (for endpoints that cut multi-line string arguments); repeat on resume')
    p.add_argument('--approve-tool',action='append',default=[],metavar='TOOL',help='Each call of TOOL waits for an operator decision (resume with --approve or --deny); repeat on resume')
    p.add_argument('--approve',dest='approval',action='store_const',const='approve',help='With --resume: execute the calls awaiting approval')
    p.add_argument('--deny',dest='approval',action='store_const',const='deny',help='With --resume: refuse the calls awaiting approval (the model is told they were denied)')
    p.add_argument('--max-images',type=int,help='Endpoint limit on image parts per request, history included (openai-chat); older tool images are replaced by references')
    p.add_argument('--reasoning-effort',help='Send reasoning_effort with this value (openai-chat; values are endpoint-specific)')
    p.add_argument('--list-models',action='store_true',help='List models offered by the configured --provider endpoint')
    p.add_argument('--resume',metavar='RUN_ID'); p.add_argument('--pause-after-turns',type=int)
    p.add_argument('--inspect',metavar='RUN_ID',help='Inspect saved run summary and action journal, without calling a model')
    p.add_argument('--recover',metavar='RUN_ID',help='Reconcile a run interrupted while executing tools (no model call)')
    p.add_argument('--undo',metavar='RUN_ID',help='Restore files changed by a run, only where content is unchanged since')
    p.add_argument('--probe',action='store_true',help='Report execution backend capabilities (read-only)')
    p.add_argument('--language-server',metavar='JSON',help='Headless language server for code_intel, e.g. \'{"command": ["dart", "language-server", "--protocol=lsp"], "extensions": [".dart"], "language_id": "dart"}\' (started only with an execution backend)')
    p.add_argument('--enable-web-search',action='store_true',help='Allow web_search/web_fetch via Exa and Parallel hosted MCP (anonymous; needs the [web] extra). Queries leave this machine.')
    p.add_argument('--device',metavar='SERIAL',help='Grant the device_* tools (or --audit) one adb device; needs --device-app and the [web] extra (MCP SDK) plus Maestro 2.11.0')
    p.add_argument('--device-app',metavar='PACKAGE',help='The one Android app the device grant covers')
    p.add_argument('--device-install',action='store_true',help='Also grant device_install: builds of --device-app from the workspace may be installed')
    p.add_argument('--device-allow',action='append',default=[],metavar='REGEX',help='Authorize actions whose label matches, although destructive/paid (e.g. ^Delete$ for test data)')
    p.add_argument('--audit',action='store_true',help='Operator-run reference audit of --device-app: autonomous exploration, then PRD.md (no model unless --provider/--model are given for ambiguous inputs)')
    p.add_argument('--audit-id',help='Resume this interrupted audit'); p.add_argument('--audit-steps',type=int); p.add_argument('--audit-seconds',type=int)
    p.add_argument('--audit-input',action='append',default=[],metavar='FIELD=TEXT',help='Text to type into the field with this hint/label/id')
    p.add_argument('--research',help='Public app name to research through web search (advertised features; untrusted)')
    p.add_argument('--name',help='Name of the redesigned app in the PRD')
    p.add_argument('--protect',action='append',default=[],metavar='PATH',help='Evaluator file, expected outcome or evidence the agent must not change (file tools refuse it; any change blocks the run)')
    p.add_argument('--objective',action='store_true',help='Treat the task as a persistent objective: continue automatically across segments while files change or the check improves, within the cumulative budgets below (ADR-0016)')
    p.add_argument('--objective-tokens',type=int,metavar='N',help='Objective: cumulative token budget over all segments')
    p.add_argument('--objective-seconds',type=int,metavar='N',help='Objective: cumulative wall-time budget over all segments')
    p.add_argument('--objective-segments',type=int,default=10,metavar='N',help='Objective: most execution segments (default 10)')
    p.add_argument('--objective-constraint',action='append',default=[],metavar='TEXT',help='Objective: a constraint restated in every continuation (repeatable)')
    p.add_argument('--verify-tests',action='store_true',help='The --verify command is a test suite: passing needs recognized test results (pytest, unittest, node:test/TAP, Jest, Dart), not only exit status 0')
    p.add_argument('--allow-skips',action='store_true',help='Accept a verifier pass that reports skipped tests (refused by default)')
    p.add_argument('--skill',action='append',metavar='NAME',help='Offer only these approved skills (default: every skill in <state dir>/skills.json)')
    p.add_argument('--no-skills',action='store_true',help='Offer no skills (baseline runs)'); return p

def message(a):
    """Translate arguments into one service request; the Service validates everything."""
    if a.inspect: return {'op':'inspect','run_id':a.inspect}
    if a.list_models: return {'op':'models','provider':a.provider,'refresh':True}
    if a.undo: return {'op':'undo','run_id':a.undo}
    device=grant(a)
    if a.audit:
        if not device: raise ValueError('--audit needs --device and --device-app')
        m={'op':'audit','device':device,'inputs':dict(x.split('=',1) for x in a.audit_input),'provider':a.provider,'model':a.model}
        for k,v in (('audit_id',a.audit_id),('max_steps',a.audit_steps),('max_seconds',a.audit_seconds),('research',a.research),('name',a.name)):
            if v is not None: m[k]=v
        return m
    if a.probe: return {'op':'probe',**session(a)}
    if a.state: raise ValueError('--state is only supported with --inspect; runs now live in --state-dir')
    msg=session(a)
    if a.pause_after_turns is not None: msg['pause_after_turns']=a.pause_after_turns
    if a.approval and not a.resume: raise ValueError('--approve/--deny are decisions for --resume RUN_ID')
    if a.approval: msg['approval']=a.approval
    if a.resume or a.recover:
        if a.task or a.image or a.verify: raise ValueError('resume uses saved task, attachments and verification; do not override them')
        return {'op':'resume' if a.resume else 'recover','run_id':a.resume or a.recover,**msg}
    if not a.task or not a.provider or not a.model: raise ValueError('task, --provider and --model are required; model IDs must be selected explicitly')
    msg.update(task=a.task,images=a.image,**start_settings(a))
    return {'op':'start',**msg}

def grant(a): return {'serial':a.device,'package':a.device_app,'allow':a.device_allow,'install':a.device_install} if a.device or a.device_app else None

def session(a):
    """Settings every request of a run repeats (start, resume, continue); the Service checks them against the saved policy."""
    msg={'execution':a.execution,'docker_image':a.docker_image,'sandbox_read':[str(Path(x).expanduser()) for x in a.sandbox_read]}
    if (device:=grant(a)): msg['device']=device
    if a.execution!='disabled':
        if a.execution!='sandbox': print('WARNING: trusted-local is NOT sandboxed. Commands run with host user permissions.' if a.execution=='trusted-local' else 'WARNING: Docker backend isolation is not verified.',file=sys.stderr)
        # The operator typed the backend on the command line: that is the execution grant.
        msg['confirm_execution']=True
    msg.update(provider=a.provider,model=a.model,mode=a.mode or ('execute' if a.execution!='disabled' else 'inspect'),web_search=a.enable_web_search)
    if a.language_server: msg['language_server']=json.loads(a.language_server)
    if a.approve_tool: msg['approve_tools']=a.approve_tool
    if a.line_arguments: msg['line_arguments']=True
    if a.no_skills or a.skill: msg['skills']=[] if a.no_skills else a.skill
    return msg

def start_settings(a):
    """Settings fixed when a run is created (budgets, limits, verifier, protected paths)."""
    msg={'protect':a.protect,'allow_skips':a.allow_skips,**({'verify_tests':True} if a.verify_tests else {})}
    if a.verify: msg['verify']=shlex.split(a.verify)
    if a.objective: msg['objective']={'budget_tokens':a.objective_tokens,'budget_seconds':a.objective_seconds,'max_segments':a.objective_segments,'constraints':a.objective_constraint}
    if a.strict_tokens: msg['strict_tokens']=True if a.strict_tokens=='reserve' else 'guaranteed'
    for k in ('max_turns','max_calls','max_seconds','max_tokens','context_window','max_output','max_images','reasoning_effort'):
        if getattr(a,k) is not None: msg[k]=getattr(a,k)
    return msg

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
            elif not getattr(a,'quiet',False): print('\n'+json.dumps({'event':m['kind'],'data':m['data']}),file=sys.stderr,flush=True)
            elif m['kind']=='status': print(f"\n[{m['data']['status']}: {m['data']['reason']}]",file=sys.stderr,flush=True)
            elif m['kind']=='tool': print(f"[tool {m['data']['name']} {'ok' if m['data']['ok'] else 'failed'}]",file=sys.stderr,flush=True)
        else: replies.append(m)
    svc=Service(Path(a.workspace),a.state_dir,send,provider_factory)
    try:
        await svc.handle({'id':1,**msg})
        reply=next(m for m in replies if m.get('id')==1)
        if not reply['ok']: raise ValueError(reply['error'])
        if msg['op']=='audit':
            print(f'audit_id={reply["run_id"]}',file=sys.stderr)
            await asyncio.gather(svc.active,return_exceptions=True)
            done=next(m for m in reversed(replies) if m.get('event')=='finished')
            print(json.dumps(done.get('audit') or {'status':done['status'],'reason':done['reason']},indent=2,ensure_ascii=False))
            return 0 if done['status']=='completed' and done.get('audit',{}).get('prd_valid') else 1
        if msg['op'] not in ('start','resume'):
            print(json.dumps({k:v for k,v in reply.items() if k not in ('event','id')},indent=2))
            return 0 if reply.get('undo_ok',True) else 1
        print(f'run_id={reply["run_id"]}'+(' (waiting for the model; reasoning is not shown and can take a minute)' if getattr(a,'quiet',False) else ''),file=sys.stderr,flush=True)
        await asyncio.gather(svc.active,return_exceptions=True)
        status=next(m for m in reversed(replies) if m.get('event')=='finished')['status']
        print(); return EXIT.get(status,1)
    finally: await svc.close()

def main():
    a=parser().parse_args()
    if a.interactive or (a.task is None and sys.stdin.isatty() and not any((a.inspect,a.list_models,a.undo,a.audit,a.probe,a.resume,a.recover,a.state))):
        from .chat import main as chat
        return chat(a)
    try: return asyncio.run(run(a))
    except (ValueError,ImportError,OSError,RuntimeError) as exc: print(f'Configuration error: {exc}',file=sys.stderr); return 2
    except KeyboardInterrupt: return 130

if __name__=='__main__': sys.exit(main())
