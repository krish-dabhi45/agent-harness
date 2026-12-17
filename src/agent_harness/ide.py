"""Local newline-delimited JSON protocol. No socket or listening port."""
import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from .execution import Executor, lock_exclusive
from .kernel import Kernel
from . import objective
from . import providers
from .providers import FixtureProvider
from .state import State
from .tools import Tools, image_data, workspace_path
from .index import CodeIndex, Documents, Unavailable

MAX_LINE=256_000
def state_home():
    """Per-user state root: %LOCALAPPDATA% on Windows, ~/Library/Application Support on macOS, XDG state on Linux."""
    if os.name=='nt': return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'agent-harness'
    if sys.platform=='darwin': return Path.home()/'Library'/'Application Support'/'agent-harness'
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local'/'state')/'agent-harness'
DEFAULT_STATE_DIR=str(state_home()/'ide')

OPS=('hello','start','resume','continue','steer','cancel','inspect','runs','diff','recover','undo','probe','models','audit')
MAX_IMAGES=8  # attachments per message; an endpoint limit (max_images) may be lower
# Notifications from the extension host (never the webview); no reply is sent.
HOST_OPS=('documents','fs_changed','ide_response')
MODES=('inspect','edit','execute')
# Budget caps an untrusted client can request: (min, max).
BUDGETS={'max_turns':(1,200),'max_calls':(1,2000),'max_seconds':(1,86400),'max_tokens':(1,100_000_000)}

def language_server(cfg):
    """Operator setting for the one headless language server: {command: [argv], extensions: ['.ext'], language_id}."""
    if cfg is None: return None
    ok=isinstance(cfg,dict) and isinstance(cfg.get('command'),list) and 1<=len(cfg['command'])<=32 and all(isinstance(x,str) and x and len(x)<4096 for x in cfg['command']) \
        and isinstance(cfg.get('extensions'),list) and 1<=len(cfg['extensions'])<=16 and all(isinstance(e,str) and re.fullmatch(r'\.[A-Za-z0-9]{1,10}',e) for e in cfg['extensions']) \
        and isinstance(cfg.get('language_id'),str) and re.fullmatch(r'[a-z0-9_.-]{1,40}',cfg['language_id'])
    if not ok: raise ValueError('language_server must be {"command": [argv], "extensions": [".ext"], "language_id": "id"}')
    return cfg

def default_provider(provider,model):
    if provider=='fixture':
        # Operator-only switch (environment), never selectable by webview input alone.
        if os.environ.get('AGENT_HARNESS_FIXTURE_PROVIDER')!='1': raise ValueError('fixture provider is disabled; set AGENT_HARNESS_FIXTURE_PROVIDER=1 for offline tests')
        return FixtureProvider(model)
    return providers.provider(provider,model)

class Service:
    def __init__(self,root,state_dir,send,provider_factory=default_provider,catalog=None):
        self.root=Path(root).resolve(strict=True)
        self.state_dir=Path(state_dir).expanduser().resolve()
        if not self.root.is_dir() or self.state_dir.is_relative_to(self.root): raise ValueError('state directory must be outside workspace')
        self.state_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.workspace_id=hashlib.sha256(str(self.root).encode()).hexdigest()[:24]
        # Lock lives in one per-user directory (not the state dir) so CLI and IDE exclude each other even with different state dirs.
        lock_dir=Path(os.environ.get('AGENT_HARNESS_LOCK_DIR') or state_home()/'locks').expanduser()
        lock_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock_fd=os.open(lock_dir/(self.workspace_id+'.lock'),os.O_CREAT|os.O_RDWR,0o600)
        try:
            try: lock_exclusive(self.lock_fd)
            except BlockingIOError: raise RuntimeError('workspace is in use by another agent-harness process (IDE or CLI)') from None
            self.state=State(self.state_dir/(self.workspace_id+'.sqlite3'))
        except BaseException:
            os.close(self.lock_fd); raise
        self.send=send; self.factory=provider_factory; self.active=None
        # Real providers: the model must be in the endpoint's own list. Injected factories (tests) bring their own model.
        self.catalog=catalog or (providers.list_models if provider_factory is default_provider else None)
        self.model_cache={}
        # One index per service: its watcher keeps it current across runs; restart reconciles from disk.
        self.index=None; self.documents=Documents()
        self.web=None  # shared web gateway: MCP sessions are reused across runs
        self.ide_capable=False; self.ide_pending={}; self.ide_seq=0
        self.steer=False

    async def _models(self,provider,refresh=False):
        # shortcut: cached for the service lifetime; 'models' with refresh=true re-fetches after the operator adds models.
        if refresh or provider not in self.model_cache: self.model_cache[provider]=await self.catalog(provider)
        return self.model_cache[provider]

    def emit(self,event,**data): self.send({'event':event,**data})
    async def handle(self,msg):
        request=msg.get('id') if isinstance(msg,dict) else None
        try:
            if not isinstance(msg,dict): raise ValueError('message must be an object')
            op=msg.get('op')
            if op=='hello':
                caps=msg.get('capabilities',[])
                self.ide_capable=isinstance(caps,list) and 'language' in caps
                return self.emit('reply',id=request,ok=True,protocol=1,ops=list(OPS),workspace=str(self.root))
            if op in HOST_OPS: return self._host(op,msg)
            if op=='cancel':
                if self.active and not self.active.done(): self.active.cancel()
                return self.emit('reply',id=request,ok=True)
            if op=='steer':
                # ADR-0015: the operator typed during a run; it pauses at the next safe boundary so the message can follow.
                self.steer=bool(self.active and not self.active.done())
                return self.emit('reply',id=request,ok=True,queued=self.steer)
            if op=='inspect':
                status,data=self.state.load(msg['run_id'])
                actions=[{k:a[k] for k in ('turn','call_id','name','effect','status','ok','code','path')} for a in self.state.actions(msg['run_id'])]
                arts=[{'sha256':r[0],'size':r[1],'mime':r[2],'path':str(self.state.artifacts.path(r[0]))} for r in self.state.db.execute(
                    'SELECT a.sha256,a.size,a.mime FROM run_artifacts r JOIN artifacts a ON a.sha256=r.sha256 WHERE r.run_id=? ORDER BY a.ts',(msg['run_id'],))]
                return self.emit('reply',id=request,ok=True,status=status,summary={k:data.get(k) for k in ('turns','calls','reason','last_text','verification','usage','token_breakdown','reservation','budget_overshoot','budgets','policy',
                    'pending_approval','context','compactions','segment','tokens_used','tokens_unknown_requests','task','provider','model','endpoint')}|{'actions':actions[-200:],'requests':data.get('requests',[])[-5:],'artifacts':arts[-100:]})
            if op=='runs':
                rows=self.state.db.execute('SELECT id,status,data,updated FROM runs ORDER BY updated DESC LIMIT ?',(min(max(int(msg.get('limit',20)),1),200),)).fetchall()
                runs=[{'run_id':r[0],'status':r[1],'updated':r[3],**{k:d.get(k) for k in ('model','turns','tokens_used')},'task':(d.get('task') or '')[:120],
                       'messages':(d.get('segment') or {}).get('messages',1),'reason':(d.get('reason') or '')[:160]} for r in rows for d in [json.loads(r[2])]]
                return self.emit('reply',id=request,ok=True,runs=runs)
            if op=='diff': return self.emit('reply',id=request,ok=True,**self._diff(msg['run_id']))
            if op not in OPS: raise ValueError('unknown operation')
            if self.active and not self.active.done(): raise ValueError('workspace already has an active run')
            if op=='undo': return self.emit('reply',id=request,ok=True,**await self._undo(msg['run_id']))
            mode=msg.get('execution','disabled'); image=msg.get('docker_image')
            if mode not in ('disabled','docker','trusted-local','sandbox'): raise ValueError('invalid execution mode')
            read_paths=msg.get('sandbox_read',[])
            if not isinstance(read_paths,list) or len(read_paths)>16 or any(not isinstance(x,str) or not os.path.isabs(x) or not os.path.isdir(x) or os.path.realpath(x)!=x for x in read_paths): raise ValueError('sandbox_read must be up to 16 existing absolute directories without symlinks')
            if read_paths and mode!='sandbox': raise ValueError('sandbox_read requires the sandbox backend')
            overlay=msg.get('sandbox_overlay',[])
            if not isinstance(overlay,list) or len(overlay)>8 or any(not isinstance(x,str) or not os.path.isabs(x) or not os.path.isdir(x) or os.path.realpath(x)!=x for x in overlay): raise ValueError('sandbox_overlay must be up to 8 existing absolute directories without symlinks')
            if overlay and mode!='sandbox': raise ValueError('sandbox_overlay requires the sandbox backend')
            if mode=='docker' and (not isinstance(image,str) or not image or image.startswith('-')): raise ValueError('explicit Docker image required')
            if op=='probe': return self.emit('reply',id=request,ok=True,probe=await Executor(self.root,mode,image,read_paths).probe())
            if op=='audit': return await self._start_audit(request,msg)
            if op=='models':
                provider=msg.get('provider')
                if provider not in ('openai','anthropic'): raise ValueError('provider must be openai or anthropic')
                if not self.catalog: raise ValueError('model listing unavailable for this service')
                return self.emit('reply',id=request,ok=True,endpoint=providers.endpoint(provider),models=await self._models(provider,msg.get('refresh') is True))
            provider=msg.get('provider'); model=msg.get('model'); task=msg.get('task')
            if provider not in ('openai','anthropic','fixture') or not isinstance(model,str) or not model.strip() or len(model)>200: raise ValueError('choose a provider and explicit model ID')
            # Permission mode; protocol-1 clients send allow_write/execution only.
            access=msg.get('mode')
            if 'allow_write' in msg and type(msg['allow_write']) is not bool: raise ValueError('allow_write must be boolean')
            if access is None: access='execute' if mode!='disabled' else 'edit' if msg.get('allow_write') is True else 'inspect'
            if access not in MODES: raise ValueError('mode must be inspect, edit or execute')
            allow_write=access!='inspect'
            if 'allow_write' in msg and msg['allow_write']!=allow_write: raise ValueError('allow_write conflicts with mode')
            if (access=='execute')!=(mode!='disabled'): raise ValueError('execute mode requires a command backend, and a command backend requires execute mode')
            if mode!='disabled' and msg.get('confirm_execution') is not True: raise ValueError('command execution requires explicit operator confirmation and write access')
            budgets={}
            for k,(lo,hi) in BUDGETS.items():
                if k in msg:
                    if type(msg[k]) is not int or not lo<=msg[k]<=hi: raise ValueError(f'{k} must be an integer in [{lo}, {hi}]')
                    if op!='start': raise ValueError('resume uses saved budgets; budget extension is not supported')
                    budgets[k]=msg[k]
            if 'strict_tokens' in msg:
                if not (type(msg['strict_tokens']) is bool or msg['strict_tokens']=='guaranteed') or (msg['strict_tokens'] and 'max_tokens' not in budgets): raise ValueError('strict_tokens must be true, false or "guaranteed", and needs max_tokens')
                if op!='start': raise ValueError('resume uses saved budgets; budget extension is not supported')
                budgets['strict_tokens']=msg['strict_tokens']
            verify=msg.get('verify')
            if verify is not None and (mode=='disabled' or not isinstance(verify,list) or not verify or len(verify)>64 or any(not isinstance(x,str) or not x or len(x)>8192 for x in verify)): raise ValueError('verification requires enabled execution and a nonempty argv array')
            pause=msg.get('pause_after_turns')
            if pause is not None and (type(pause) is not int or not 1<=pause<=20): raise ValueError('invalid pause limit')
            if op=='start' and (not isinstance(task,str) or not task.strip() or len(task)>100000): raise ValueError('nonempty task required')
            if op=='continue' and (not isinstance(msg.get('text'),str) or not msg['text'].strip() or len(msg['text'])>100000) and not (msg.get('design_decision') and msg.get('text') is None): raise ValueError('nonempty text required')
            images=msg.get('images',[])
            if not isinstance(images,list) or len(images)>MAX_IMAGES or any(not isinstance(x,str) for x in images): raise ValueError(f'at most {MAX_IMAGES} image paths per message')
            # web_search: operator grant for web_search/web_fetch (Exa and Parallel hosted MCP, anonymous unless
            # AGENT_HARNESS_WEB_AUTH opts a provider into its key). Brave stays an optional explicit provider if its key is set.
            web=msg.get('web_search') is True
            if web:
                import importlib.util
                if importlib.util.find_spec('mcp') is None: raise ValueError('web search needs the optional dependency: pip install "agent-harness[web]"')
            key=os.getenv('BRAVE_SEARCH_API_KEY') if web else None
            # device: operator grant of one adb device and its apps for the device_* tools (ADR-0011; ADR-0017: any number of apps); part of the tool policy.
            from .audit import device_grant
            device=device_grant(msg['device']) if msg.get('device') is not None else None
            # Operator overrides for endpoints that publish no limits (e.g. OpenAI /v1/models, Ollama).
            for k in ('context_window','max_output','context_target'):
                if k in msg and (type(msg[k]) is not int or not 1024<=msg[k]<=100_000_000): raise ValueError(f'{k} must be an integer in [1024, 100000000]')
                if k in msg and op!='start' and k!='context_target': raise ValueError('resume uses the saved context limits')
            # Endpoint-documented request limits the model list does not publish (operator settings, saved with the run).
            if 'max_images' in msg and (type(msg['max_images']) is not int or not 0<=msg['max_images']<=100): raise ValueError('max_images must be an integer in [0, 100]')
            if 'reasoning_effort' in msg and not (isinstance(msg['reasoning_effort'],str) and re.fullmatch(r'[a-z]{1,16}',msg['reasoning_effort'])): raise ValueError('reasoning_effort must be 1-16 lowercase letters')
            if op!='start' and ('max_images' in msg or 'reasoning_effort' in msg): raise ValueError('resume uses the saved context limits')
            if len(images)>msg.get('max_images',len(images)): raise ValueError('more attached images than max_images allows')
            entry={}
            if self.catalog and provider!='fixture':
                offered=await self._models(provider)
                entry=next((m for m in offered if m['id']==model),None)
                if entry is None:
                    raise ValueError(f'model {model!r} is not offered by {providers.endpoint(provider)["base_url"]} ({len(offered)} models available; use the models operation)')
            context={'window':msg.get('context_window') or entry.get('context') or providers.DEFAULT_CONTEXT,
                     'max_output':msg.get('max_output') or entry.get('max_output'),
                     'source':'operator' if 'context_window' in msg else entry.get('limits_source') or 'assumed_default',
                     # Anthropic: from the model list capability; OpenAI Responses: attempted, disabled for the run on a 4xx.
                     **{k:msg[k] for k in ('max_images','reasoning_effort') if k in msg},
                     **({'target':msg['context_target']} if msg.get('context_target') else {}),  # ADR-0017 working-context target
                     'native':bool(entry.get('native_compaction')) or (self.catalog is not None and provider=='openai' and providers.endpoint(provider)['api']=='openai-responses')}
            p=self.factory(provider,model)
            for k,attr in (('max_images','images'),('reasoning_effort','reasoning_effort')):
                if k in msg and not hasattr(p,attr): await p.close(); raise ValueError(f'{k} is supported only by the openai-chat adapter')
            tools=None
            try:
                resolver=None
                catalog=self.state_dir/'capabilities.json'
                if mode in ('trusted-local','sandbox') and catalog.is_file():
                    from .capabilities import CapabilityResolver
                    resolver=CapabilityResolver(catalog,self.state_dir/(self.workspace_id+'-tools'),self.root)
                # skills: names from the operator catalog (<state dir>/skills.json); absent = every approved skill, [] = none
                names=msg.get('skills')
                if names is not None and (not isinstance(names,list) or len(names)>64 or any(not isinstance(x,str) for x in names)): raise ValueError('skills must be a list of skill names')
                from .skills import Skills
                skills=Skills(self.state_dir/'skills.json',names)
                if names and skills.refused: raise ValueError('skills not available: '+'; '.join(f'{k}: {v}' for k,v in skills.refused.items()))
                # approve_tools: operator grant naming tools whose calls each wait for an operator decision (Q07); part of the policy.
                approve=msg.get('approve_tools',[])
                if not isinstance(approve,list) or len(approve)>32 or any(not isinstance(x,str) for x in approve): raise ValueError('approve_tools must be a list of tool names')
                deny=msg.get('deny_commands',[])  # ADR-0017: operator-excluded executables; part of the policy, so repeated on resume
                if not isinstance(deny,list) or len(deny)>64: raise ValueError('deny_commands must be a list of up to 64 executable names')
                # line_arguments: file-tool text only as arrays of lines (endpoints that cut multi-line string arguments; ADR-0014).
                if not isinstance(msg.get('line_arguments',False),bool): raise ValueError('line_arguments must be boolean')
                tools=self._tools(mode,image,key,allow_write,resolver,read_paths,language_server(msg.get('language_server')),web,device,skills,approve,msg.get('line_arguments',False),deny,overlay)
                rid=None
                def event(kind,payload):
                    if kind!='tool_delta': self.emit('run_event',run_id=rid,kind=kind,data=payload)
                k=Kernel(p,tools,self.state,emit=event,context=context,**budgets)
                self.steer=False; k.interrupt=lambda: self.steer
                if op in ('resume','recover','continue'):
                    if verify is not None or (images and op!='continue'): raise ValueError('resume uses saved verifier and attachments')
                    rid=msg['run_id']; status,data=self.state.load(rid)
                    if op=='resume' and status!='paused': raise ValueError('only paused runs can resume')
                    if len(images)>(data.get('context') or {}).get('max_images',MAX_IMAGES): raise ValueError('more attached images than max_images allows')
                    # The policy fingerprint (v0.3+) supersedes the v0.2 write/web flags.
                    if data['policy']!=tools.policy() if 'policy' in data else data.get('ide_write') is not allow_write or data.get('ide_web') is not web: raise ValueError('resume must preserve tool permissions')
                    if (data['provider'],data['model'],data['root'],data['executor'],data['image'])!=(provider,model,str(self.root),mode,image): raise ValueError('resume configuration mismatch')
                    saved={**(data.get('budgets') or {}),**{('context_window' if k=='window' else k):v for k,v in (data.get('context') or {}).items()}}
                    if (diff:=sorted(k for k,v in (msg.get('fixed') or {}).items() if saved.get(k)!=v)):
                        raise ValueError('fixed when the run started, not changed on resume: '+', '.join(f'--{k.replace("_","-")} (run has {saved.get(k)})' for k in diff))
                    if 'context_target' in msg and data.get('context'):  # pruning only: no effect on results, lowers what each request carries
                        data['context']['target']=msg['context_target']; self.state.save(rid,status,data)
                    # Q07: an operator decision is accepted only for a run stopped on approval, and only through resume.
                    if op=='resume' and (data.get('pending_approval') is not None)!=(msg.get('approval') is not None):
                        raise ValueError('run awaits operator approval: resume with approval "approve" or "deny"' if data.get('pending_approval') else 'run is not awaiting approval')
                    if op=='resume' and data.get('pending_approval'):
                        pa=data['pending_approval']; gated=sorted(c['id'] for c in pa['calls'] if c['gated']); d=msg['approval']
                        # ADR-0015: a decision binds to one recorded batch (its id) and covers exactly its gated calls.
                        if 'approval_id' in msg and msg['approval_id']!=pa.get('id'): raise ValueError('approval id does not match the pending request (stale or for another batch)')
                        if not (d in ('approve','deny') or (isinstance(d,dict) and sorted(d)==gated and all(v in ('approve','deny') for v in d.values()))):
                            raise ValueError('approval must be "approve", "deny" or a decision for each gated call: '+', '.join(gated))
                        data['approval']=d; self.state.save(rid,'paused',data)
                    if op=='continue':
                        ob=msg.get('objective_budget')  # ADR-0016 §4: the only way to add to a used objective budget
                        if ob is not None and (not isinstance(ob,dict) or set(ob)-{'tokens','seconds','segments','requests','repairs'}): raise ValueError('objective_budget must be an object with tokens, seconds, segments, requests and/or repairs')
                        text=msg.get('text')
                        if (dd:=msg.get('design_decision')) is not None:  # ADR-0017: the operator's prototype decision, never a model tool
                            if not isinstance(dd,dict) or set(dd)-{'decision','note'} or not data.get('objective_state'): raise ValueError('design_decision must be {decision, note} on a run with an objective')
                            text=objective.design_decision(data['objective_state'],data['root'],dd.get('decision'),dd.get('note',''))+(f'\n\n{text}' if text else '')
                            self.state.save(rid,status,data); self.state.event(rid,'design_decision',data['objective_state']['gate']['decisions'][-1])
                        k.follow_up(rid,text,[image_data(tools.path(x)) for x in images],objective_budget=ob,repair=msg.get('repair') is True)
                    if op=='recover':
                        try: status,data=k.recover(rid)
                        finally: await tools.close(); await p.close()
                        return self.emit('reply',id=request,ok=True,run_id=rid,status=status,reason=data.get('reason',''))
                else:
                    attachments=[image_data(tools.path(x)) for x in images]
                    # protect: operator-reserved evaluator files, expected outcomes and evidence (ADR-0012); never writable by the agent
                    protect=msg.get('protect',[])
                    if not isinstance(protect,list) or len(protect)>64 or any(not isinstance(x,str) or not x or len(x)>4096 for x in protect): raise ValueError('protect must be up to 64 paths')
                    if not isinstance(msg.get('allow_skips',False),bool): raise ValueError('allow_skips must be boolean')
                    # verify_tests: the verifier is a test suite; a pass needs recognized test results, not only exit status 0.
                    if not isinstance(msg.get('verify_tests',False),bool) or (msg.get('verify_tests') and not verify): raise ValueError('verify_tests must be boolean and needs verify')
                    # objective (ADR-0016, optional): cumulative budgets and automatic continuation; never applied to ordinary runs
                    obj=msg.get('objective')
                    if obj is not None and (not isinstance(obj,dict) or set(obj)-{'budget_tokens','budget_seconds','max_segments','constraints','budget_requests','max_repairs','gate','scope','no_imagery','reviewer'}): raise ValueError('objective must be an object with budget_tokens, budget_seconds, max_segments, constraints, budget_requests, max_repairs, gate, scope, no_imagery, reviewer')
                    gate=(obj or {}).get('gate')  # ADR-0017: the model reads the gated stages before it starts, not only at the stop
                    rid=k.create(task+(f'\n\n{objective.brief(gate)}' if isinstance(gate,dict) else ''),attachments,verify,protect,msg.get('allow_skips',False),msg.get('verify_tests',False))
                    status,data=self.state.load(rid); data.update(ide_write=allow_write,ide_web=web)
                    if obj is not None:
                        try: objective.create(data,task,**obj)
                        except ValueError: self.state.save(rid,'cancelled',data); raise
                    self.state.save(rid,status,data)
                self.emit('reply',id=request,ok=True,run_id=rid,context=self.state.load(rid)[1].get('context'))
                self.active=asyncio.create_task(self._run(k,rid,p,tools,pause))
                await asyncio.sleep(0)
            except BaseException:
                if tools: await tools.close()
                await p.close(); raise
        except Exception as exc:
            # Never send arbitrary provider exception strings (may contain credentials).
            detail=str(exc) if isinstance(exc,(ValueError,KeyError)) else type(exc).__name__
            self.emit('reply',id=request,ok=False,error=detail[:500])

    def _index(self):
        if self.index is None:
            self.index=CodeIndex(self.root,self.state_dir/(self.workspace_id+'-index.sqlite3'),lambda r: workspace_path(self.root,r))
            self.index.start()
        return self.index

    def _rel(self,path):
        p=Path(path)
        # Rooted or drive-relative paths (Windows '/x', 'C:x') are not workspace-relative: only absolute paths inside the root.
        rel=(p.relative_to(self.root).as_posix() if p.is_absolute() and p.is_relative_to(self.root) else None) if p.drive or p.root else p.as_posix()
        return rel if rel and not rel.startswith('..') else None

    def _host(self,op,msg):
        """Extension-host notifications: editor document versions, file events, answers to ide_request."""
        if op=='ide_response':
            fut=self.ide_pending.get(msg.get('request'))
            if fut and not fut.done():
                if msg.get('ok') and isinstance(msg.get('result'),dict): fut.set_result(msg['result'])
                else: fut.set_exception(Unavailable(str(msg.get('error','IDE request failed'))[:300]))
            return
        items=msg.get('docs' if op=='documents' else 'paths',[])
        if not isinstance(items,list) or len(items)>10000: raise ValueError(f'{op}: invalid list')
        if op=='fs_changed': return self._index().notify(r for r in map(self._rel,(x for x in items if isinstance(x,str))) if r)
        docs=[{'path':r,'version':d['version'],'dirty':d['dirty']} for d in items if isinstance(d,dict) and type(d.get('version')) is int and isinstance(d.get('dirty'),bool)
              and isinstance(d.get('path'),str) and (r:=self._rel(d['path']))]
        self.documents.update(docs,[r for r in map(self._rel,(x for x in msg.get('closed',[]) if isinstance(x,str))) if r])

    async def ide_request(self,op,payload,timeout=5.0):
        """Ask the VS Code extension host (language providers); Unavailable when it is not connected or does not answer."""
        if not self.ide_capable: raise Unavailable('no IDE connected')
        self.ide_seq+=1; rid=self.ide_seq; fut=asyncio.get_running_loop().create_future(); self.ide_pending[rid]=fut
        try:
            self.emit('ide_request',id=rid,op=op,**payload)
            return await asyncio.wait_for(fut,timeout)
        except TimeoutError: raise Unavailable(f'IDE did not answer within {timeout:.0f}s') from None
        finally: self.ide_pending.pop(rid,None)

    def _web(self):
        if self.web is None:
            from .web import Web, WebConfig
            self.web=Web(WebConfig.from_env())
        self.web.used=0  # query budget is per run
        return self.web

    async def _start_audit(self,request,msg):
        """Operator-run reference audit (no model unless provider/model are given for ambiguous inputs): exploration, then PRD.
        Runs as the active task, so 'cancel' interrupts it and the audit stays resumable with the same audit_id."""
        import uuid
        from .audit import device_grant, provider_reasoner, run_audit
        grant=device_grant(msg.get('device'))
        config={}
        for k,(lo,hi) in {'max_steps':(1,2000),'max_seconds':(10,7200)}.items():
            if k in msg:
                if type(msg[k]) is not int or not lo<=msg[k]<=hi: raise ValueError(f'{k} must be an integer in [{lo}, {hi}]')
                config[k]=msg[k]
        inputs=msg.get('inputs',{})
        if not isinstance(inputs,dict) or len(inputs)>50 or any(not isinstance(k,str) or not isinstance(v,str) for k,v in inputs.items()): raise ValueError('inputs must map field names to text')
        config['inputs']=inputs
        if 'first_launch' in msg:
            if type(msg['first_launch']) is not bool: raise ValueError('first_launch must be true or false')
            config['first_launch']=msg['first_launch']
        aid=msg.get('audit_id') or uuid.uuid4().hex[:12]
        if not isinstance(aid,str) or not re.fullmatch(r'[a-f0-9]{12}',aid): raise ValueError('audit_id must be 12 hex characters')
        apps=grant['apps']  # each granted app in turn, one audit id each; a resume names one audit, so one app
        if msg.get('audit_id') and len(apps)>1: raise ValueError('a resumed audit belongs to one app: grant only that app')
        research=msg.get('research')
        if research is not None and (not isinstance(research,str) or not 0<len(research)<=200): raise ValueError('research must be a public app name or query (<= 200 characters)')
        if research is not None and len(grant['apps'])>1: raise ValueError('research describes one public app: audit an app with research on its own')
        if msg.get('provider') and (msg['provider'] not in ('openai','anthropic','fixture') or not isinstance(msg.get('model'),str) or not msg['model'].strip()): raise ValueError('reasoning for ambiguous inputs needs --provider and an explicit --model')
        p=self.factory(msg['provider'],msg['model']) if msg.get('provider') else None
        async def go():
            try:
                found=()
                if research:  # public application research through the web gateway; results are untrusted leads
                    found=(await self._web().search(research,'application_research','auto',5))['untrusted_external_results']
                done=[]
                for i,app in enumerate(apps):
                    a_id=aid if i==0 else uuid.uuid4().hex[:12]
                    done.append(await run_audit(self.state,grant,app,None,self.state_dir/'audits',owner={'audit':a_id,'workspace':self.workspace_id},
                                  config=config,reasoner=provider_reasoner(p) if p else None,research=found,name=msg.get('name'),resume=a_id,
                                  log=lambda *a: self.emit('run_event',run_id=aid,kind='audit',data=' '.join(map(str,a)))))
                r=done[0] if len(done)==1 else {'status':'completed' if all(x['status']=='completed' for x in done) else 'incomplete',
                                                 'prd_valid':all(x['prd_valid'] for x in done),'apps':done}
                self.emit('finished',run_id=aid,status=r['status'],reason='',audit=r)
            except asyncio.CancelledError:
                self.emit('finished',run_id=aid,status='interrupted',reason='audit interrupted; resume with the same audit_id'); raise
            except Exception as exc:
                self.emit('finished',run_id=aid,status='failed',reason=f'{getattr(exc,"code",type(exc).__name__)}: {str(exc)[:300]}')
            finally:
                if p: await p.close()
        self.emit('reply',id=request,ok=True,run_id=aid)
        self.active=asyncio.create_task(go()); await asyncio.sleep(0)

    def _tools(self,mode,image,key,allow_write,resolver=None,read_paths=(),language_server=None,web=False,device=None,skills=None,approve=(),line_args=False,deny_commands=(),overlay=()):
        return Tools(self.root,Executor(self.root,mode,image,read_paths,overlay),key,allow_write=allow_write,index=self._index(),
            capability_resolver=resolver,blobs=self.state_dir/(self.workspace_id+'-blobs'),
            ide=self.ide_request if self.ide_capable else None,language_server=language_server,documents=self.documents,web=self._web() if web else None,
            device=device,audit_dir=self.state_dir/'audits',skills=skills,approve=approve,line_args=line_args,deny_commands=deny_commands)

    def _diff(self,rid,limit=200_000):
        """Unified diff of each file this run changed: recorded pre-image (blob store) against the current content."""
        import difflib
        self.state.load(rid)
        first,files={},[]
        for a in self.state.actions(rid):
            if a['status'] in ('RESULT_COMMITTED','APPLIED'):
                for m in a['mutations']: first.setdefault(m['path'],m['before'])
        blobs=self.state_dir/(self.workspace_id+'-blobs'); used=0
        for path,before in first.items():
            def text(raw): return None if raw is None else raw.decode('utf-8','replace').splitlines(keepends=True)
            old=[] if before=='absent' else text((blobs/before).read_bytes() if (blobs/before).is_file() else None)
            try: cur=text(workspace_path(self.root,path).read_bytes())
            except (OSError,ValueError): cur=None
            d=''.join(difflib.unified_diff(old or [],cur or [],f'a/{path}',f'b/{path}')) if old is not None else f'(pre-image of {path} not stored; sha256 {before})\n'
            if cur is None: d=f'(deleted or unreadable now: {path})\n'+d
            used+=len(d); files.append({'path':path,'diff':d if used<=limit else '(diff output limit reached)'})
        return {'run_id':rid,'files':files}

    async def _undo(self,rid):
        # Operator-initiated: restores only files whose current content is exactly what this run wrote.
        status,_=self.state.load(rid)
        if status in ('running','executing','verifying'): raise ValueError('cannot undo an active run')
        mutations=[m for a in self.state.actions(rid) if a['status'] in ('RESULT_COMMITTED','APPLIED') for m in a['mutations']]
        tools=self._tools('disabled',None,None,False)
        try: r=await tools.undo(mutations)
        finally: await tools.close()
        self.state.event(rid,'undo',{'ok':r.ok,'code':r.code,'detail':json.loads(r.text)})
        return {'run_id':rid,'undo_ok':r.ok,'code':r.code,'detail':json.loads(r.text)}

    async def _run(self,k,rid,p,tools,pause):
        try:
            st,d=self.state.load(rid)
            if objective.active(d):  # an operator resume or message re-activates a paused objective
                d['objective_state']['status']='active'; self.state.save(rid,st,d)
                rv=((d['objective_state'].get('gate') or {}).get('reviewer'))
                k.reviewer=self.factory(rv['provider'],rv['model']) if rv else None  # the operator's named reviewer (ADR-0019 §31)
                try: status,data=await objective.pursue(k,rid,k.output,pause)
                finally:
                    if k.reviewer: await k.reviewer.close()
            else: status,data=await k.run(rid,pause_after_turns=pause)
            ctx=data.get('context') or {}
            if ctx.get('source')=='observed_overflow':
                # Remember the learned window for later runs of this model in this service.
                for m in self.model_cache.get(k.provider.name,()):
                    if m['id']==k.provider.model: m.update(context=ctx['window'],limits_source='observed_overflow')
            self.emit('finished',run_id=rid,status=status,reason=data.get('reason',''),**({'objective':data['objective_state']['status']} if data.get('objective_state') else {}))
        except asyncio.CancelledError:
            # Report what the kernel recorded (cancelled, or recovery_required when an interrupted action's effect is unknown).
            try: status,data=self.state.load(rid)
            except Exception: status,data='cancelled',{}
            self.emit('finished',run_id=rid,status=status if status in ('cancelled','recovery_required') else 'cancelled',reason=data.get('reason') or 'Inspect workspace before retry.'); raise
        except Exception as exc: self.emit('finished',run_id=rid,status='failed',reason=type(exc).__name__)
        finally:
            await tools.close(); await p.close()

    async def close(self):
        if self.active and not self.active.done(): self.active.cancel()
        if self.active: await asyncio.gather(self.active,return_exceptions=True)
        if self.index: self.index.close()
        if self.web: await self.web.close()
        self.state.close()
        os.close(self.lock_fd)

async def serve(root,state_dir):
    def send(msg): print(json.dumps(msg,ensure_ascii=True),flush=True)
    svc=Service(root,state_dir,send)
    try:
        while True:
            line=await asyncio.to_thread(sys.stdin.buffer.readline,MAX_LINE+1)
            if not line: break
            if len(line)>MAX_LINE:
                send({'event':'fatal','error':'protocol message exceeds limit'}); break
            try: msg=json.loads(line)
            except (ValueError,UnicodeError): send({'event':'reply','ok':False,'error':'invalid JSON'}); continue
            await svc.handle(msg)
            await asyncio.sleep(0)
    finally: await svc.close()

def main():
    p=argparse.ArgumentParser();p.add_argument('--workspace',required=True);p.add_argument('--state-dir',default=DEFAULT_STATE_DIR);a=p.parse_args()
    asyncio.run(serve(a.workspace,a.state_dir))

if __name__=='__main__': main()
