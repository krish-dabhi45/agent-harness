"""Interactive terminal conversation (ADR-0015). A client of the same Service the one-shot CLI and the IDE use: one
conversation is one run and every later message is a 'continue' of it, so policy, journal, approvals, budgets and state
stay in the Service and kernel. Standard library only (readline for line editing where the platform has it)."""
import asyncio, json, signal, subprocess, sys, threading
from pathlib import Path
from .cli import session, start_settings
from .ide import Service, default_provider
from .kernel import FOLLOW_UP
from . import models

try: import readline  # noqa: F401  line editing and input history
except ImportError: pass

IMAGE_EXT={'.png','.jpg','.jpeg','.webp','.gif'}
MAX_TEXT_ATTACH=200_000
READ_ONLY=('/status','/usage','/context','/diff','/history','/artifacts','/help','/cancel','/exit')
HELP="""Type a message to talk to the agent; follow-ups continue the same conversation.
While the agent works, typing a message queues it: the run pauses at the next safe checkpoint
(after the current model response and tool batch) and your message is sent then.
Ctrl-C cancels a running task. Ctrl-D or /exit quits; conversations stay saved for /resume.
  /help                         this list
  /new                          start a new conversation (settings changes apply from here)
  /resume [RUN_ID]              continue a saved conversation (the latest when omitted)
  /history [N]                  saved conversations in this workspace
  /model [list | [PROVIDER] MODEL]   show, list or select the model (a new model starts a new conversation)
  /status                       conversation, model, endpoint and permissions
  /permissions [mode M | execution E | approve T1,T2 | approve none]   show or change permissions
  /devices [grant SERIAL PACKAGE [install] | revoke]   adb devices and the device grant
  /skills [use A,B | none | all]   approved skills offered to the agent
  /attach PATH                  attach an image (sent as an image) or a text/PRD file (sent as text) to your next message
  /diff                         file changes made in this conversation
  /undo                         restore files this conversation changed (only where unchanged since)
  /context                      context window, request sizes, compactions
  /usage                        tokens and requests (turn/call/token budgets apply per message)
  /cancel                       cancel the running task
  /artifacts                    stored artifacts and where evidence lives
  /exit                         quit"""
# ADR-0016 §11: the model stopping is not completion. Only an operator check that passed is reported as done.
DONE={'unverified':'model finished, unverified (no operator check configured)','checks_passed':'done, operator checks passed'}

class Chat:
    def __init__(self,a,factory=default_provider,out=sys.stdout):
        self.a,self.factory,self.out=a,factory,out
        self.run_id=None; self.run_session=None; self.images=[]; self.texts=[]; self.queued=[]
        self.replies={}; self.seq=0; self.running=False; self.midline=False
        self.prompt=''; self.go=threading.Event(); self.reading=False; self.line_task=None; self.eof=False

    # --- terminal I/O -------------------------------------------------------------------------------------------
    def say(self,text=''):
        if self.midline: self.out.write('\n'); self.midline=False
        self.out.write(text+'\n'); self.out.flush()
    def _reader(self,loop):
        # One thread owns input(); it reads only when a consumer asked for a line, so no prompt is printed unasked.
        while True:
            self.go.wait(); self.go.clear(); self.reading=True
            try: line=input(self.prompt)
            except (EOFError,OSError,ValueError): line=None
            self.reading=False
            loop.call_soon_threadsafe(self.lines.put_nowait,line)
            if line is None: return
    def _line_future(self,prompt):
        if self.line_task is None:
            self.prompt=prompt
            if self.reading and prompt: self.out.write(prompt); self.out.flush()
            elif not self.reading: self.go.set()
            self.line_task=asyncio.ensure_future(self.lines.get())
        elif prompt: self.out.write(prompt); self.out.flush()  # the reader is already waiting (no prompt shown)
        return self.line_task
    async def readline(self,prompt):
        if self.eof: return None  # input closed: prompts (e.g. approvals) get no answer, which means deny
        line=await self._line_future(prompt); self.line_task=None
        if line is None: self.eof=True
        return line

    # --- service ------------------------------------------------------------------------------------------------
    def _send(self,m):
        if m.get('event')=='reply' and m.get('id') is not None: self.replies[m['id']]=m
        else: self.events.put_nowait(m)
    async def call(self,op,**kw):
        self.seq+=1; i=self.seq
        await self.svc.handle({'id':i,'op':op,**kw})
        r=self.replies.pop(i)
        if not r['ok']: raise ValueError(r['error'])
        return r
    def _interrupt(self):
        if self.running:
            self.say('[cancelling: the current tool batch is reconciled, then the task stops]')
            asyncio.ensure_future(self.call('cancel'))
        else: self.say('(nothing is running; Ctrl-D or /exit quits)'); self.out.write(self.prompt); self.out.flush()

    async def main(self):
        loop=asyncio.get_running_loop(); self.events=asyncio.Queue(); self.lines=asyncio.Queue()
        self.svc=Service(Path(self.a.workspace),self.a.state_dir,self._send,self.factory)
        threading.Thread(target=self._reader,args=(loop,),daemon=True).start()
        try: loop.add_signal_handler(signal.SIGINT,self._interrupt)
        except (NotImplementedError,RuntimeError): pass  # no signal handlers on this platform: Ctrl-C ends the process
        try:
            self._banner()
            if self.a.resume: await self.cmd_resume([self.a.resume])
            if self.a.task: await self.message(self.a.task)
            while True:
                line=await self.readline('you› ')
                if line is None: self.say(); break
                line=line.strip()
                if not line: continue
                try:
                    if line.startswith('/'):
                        if await self.command(line) is False: break
                    else: await self.message(line)
                except ValueError as e: self.say(f'error: {e}')
        finally: await self.svc.close()
        return 0

    def _banner(self):
        a=self.a
        self.say(f'agent-harness interactive · workspace {Path(a.workspace).resolve()}')
        self.say(self._model_line())
        self.say(self._permission_line())
        self.say('Type a message, or /help. Ctrl-C cancels a running task; Ctrl-D quits.')
    def _model_line(self):
        a=self.a
        if not (a.provider and a.model): return 'model: none selected (use /model list, then /model PROVIDER MODEL_ID)'
        try: ep=models.endpoint(a.provider)['base_url'] if a.provider in ('openai','anthropic') else 'offline fixture (MOCK)'
        except Exception: ep='?'
        return f'model: {a.provider} {a.model} @ {ep}'
    def _permission_line(self):
        a=self.a; s=session(a)
        return (f"permissions: mode {s['mode']} · execution {a.execution} · approval required for: {', '.join(a.approve_tool) or 'nothing'}"
                f"{' · web search' if a.enable_web_search else ''}{' · device '+a.device+'/'+(a.device_app or '?') if a.device else ''}"
                f" · skills: {'none' if a.no_skills else ','.join(a.skill) if a.skill else 'all approved'}")

    # --- conversation -------------------------------------------------------------------------------------------
    async def message(self,text):
        if not (self.a.provider and self.a.model): return self.say('Select a model first: /model list, then /model PROVIDER MODEL_ID.')
        body='\n\n'.join([text,*self.texts])
        if self.run_id is None:
            self.run_session=session(self.a)
            r=await self.call('start',task=body,images=self.images,**self.run_session,**start_settings(self.a))
            self.run_id=r['run_id']; self.say(f'[conversation {self.run_id}]')
        else: await self.call('continue',run_id=self.run_id,text=body,images=self.images,**self.run_session)
        self.texts=[]; self.images=[]
        await self.watch()

    async def watch(self):
        """Stream one run until it finishes; lines typed meanwhile are steering (queued) or read-only commands."""
        self.running=True; self.say('[working: Ctrl-C cancels; type to queue a correction]')
        ev=asyncio.ensure_future(self.events.get())
        try:
            while True:
                ln=None if self.eof else self._line_future('')  # after EOF the reader has ended: wait for the run only
                done,_=await asyncio.wait({ev,ln} - {None},return_when=asyncio.FIRST_COMPLETED)
                if ln in done:
                    self.line_task=None; line=ln.result()
                    if line is None: self.eof=True; self.queued.clear(); await self.call('cancel'); self.say('[input closed: cancelling, then exiting]')
                    elif (line:=line.strip()).startswith('/'):
                        cmd=line.split()[0]
                        if cmd not in READ_ONLY: self.say(f'[{cmd} is not available while a task runs; use it afterwards]')
                        elif cmd=='/exit': self.say('[cancelling before exit]'); await self.call('cancel'); self.lines.put_nowait('/exit')
                        else: await self.command(line)
                    elif line:
                        self.queued.append(line); r=await self.call('steer')
                        self.say('[queued: the run pauses at the next safe checkpoint and your message is sent then]' if r['queued'] else '[queued for after this task]')
                if ev in done:
                    m=ev.result(); ev=asyncio.ensure_future(self.events.get())
                    if m.get('event')!='finished' or m.get('run_id')!=self.run_id: self._show(m); continue
                    # 'finished' precedes the run's cleanup (tools, device session); the next request must wait for it.
                    if self.svc.active: await asyncio.gather(self.svc.active,return_exceptions=True)
                    if not await self._after(m['status'],m['reason']): return
        finally:
            self.running=False; ev.cancel()

    async def _after(self,status,reason):
        """Report a finished run; returns True when it continues (approval decided or queued message sent)."""
        s=(await self.call('inspect',run_id=self.run_id))['summary']
        if s.get('pending_approval'):
            await self.approve(s['pending_approval']); return True
        seg=(s.get('segment') or {}).get('tokens',0); used=s.get('tokens_used') or 0
        self.say(f'[{DONE.get(status,status)}{"" if status in DONE else ": "+reason}]  tokens: this message {used-seg:,} · conversation {used:,}')
        if status=='recovery_required': self.say('[an interrupted action has an unknown effect: check /diff and the workspace. Your next message continues; the agent is told the effect is unknown and nothing is re-run]')
        if self.queued and status in FOLLOW_UP and status!='cancelled':  # a cancel means stop: the queued text is shown, not sent
            text='\n'.join(self.queued); self.queued=[]
            self.say('[sending your queued message]')
            await self.call('continue',run_id=self.run_id,text=text,images=[],**self.run_session); return True
        if self.queued: self.say(f'[kept your queued message; send it again if still wanted: {" / ".join(self.queued)[:200]}]'); self.queued=[]
        return False

    async def approve(self,pa):
        self.say(f'Approval needed (id {pa["id"]}). The agent asks to run:')
        decisions={}
        for c in pa['calls']:
            args=json.dumps(c['arguments'],ensure_ascii=False)
            if not c['gated']: self.say(f'  (also in this batch, no approval required) {c["name"]} {args[:200]}'); continue
            self.say(f'  {c["name"]} {args[:1500]}{"…" if len(args)>1500 else ""}')
            while c['id'] not in decisions:
                ans=await self.readline(f'  allow {c["name"]}? [y]es / [n]o / [s]how full arguments: ')
                ans=(ans or 'n').strip().lower()
                if ans in ('s','show'): self.say(json.dumps(c['arguments'],ensure_ascii=False,indent=1))
                elif ans in ('y','yes'): decisions[c['id']]='approve'
                elif ans in ('n','no',''): decisions[c['id']]='deny'
        self.say('[decision: '+', '.join(f"{k} {'approved' if v=='approve' else 'denied'}" for k,v in decisions.items())+']')
        await self.call('resume',run_id=self.run_id,approval=decisions,approval_id=pa['id'],**self.run_session)

    def _show(self,m):
        if m.get('event')!='run_event': return
        k,d=m['kind'],m['data']
        if k=='text':
            self.out.write(d); self.out.flush(); self.midline=not d.endswith('\n')
        elif k=='tool':
            self.say(f"  {'✓' if d['ok'] else '✗'} {d['name']}{' '+d['target'] if d.get('target') else ''}{'' if d['ok'] else ' ('+str(d.get('code'))+')'}")
        elif k=='model_turn':
            self.say(f"  · model response {d['ms']/1000:.1f}s, {d.get('tokens') if d.get('tokens') is not None else 'unreported'} tokens, {d['calls']} tool call(s)")
        elif k=='verification':
            self.say(f"  · verification {'passed' if d['ok'] else 'failed'}{': '+d['problem'] if d.get('problem') else ''}")
        elif k in ('compaction','image_limit','context_overflow','verification_baseline','approval'): self.say(f'  · {k}')
        elif k=='audit': self.say(f'  · {d}')
        elif k=='retry': self.say(f"  · provider {d['category']}{' (HTTP '+str(d['status'])+')' if d.get('status') else ''}: retry {d['attempt']} in {d['wait_s']:g}s ({d['basis']})")
        elif k=='heartbeat': self.say(f"  · still waiting ({d['phase'].replace('_',' ')}, {d['elapsed_s']}s)")
        elif k=='output_limit': self.say(f"  · reply cut off at the output limit; asked to continue in parts ({d['streak']})")
        elif k=='blocker': self.say(f"  ! blocked: {d['reason']}")
        elif k=='objective':
            u=d['used']; sg=d.get('segment')
            self.say(f"  ◆ objective {d['status']}: segment {u['segments']}"+(f" ({sg['status']}, {sg['mutations']} file change(s))" if sg else '')+f", {u['tokens']:,} tokens, {u['api_attempts']} API attempt(s)"+(f" · {d['stop_reason']}" if d.get('stop_reason') else ''))

    # --- commands -----------------------------------------------------------------------------------------------
    async def command(self,line):
        name,*args=line.split(maxsplit=1); args=args[0].split() if args else []
        fn=getattr(self,'cmd_'+name[1:],None)
        if fn is None: return self.say(f'unknown command {name}; /help lists them')
        return await fn(args)
    async def cmd_help(self,args): self.say(HELP)
    async def cmd_exit(self,args): return False
    async def cmd_new(self,args):
        self.run_id=None; self.run_session=None; self.say('[new conversation: it starts with your next message]')
    async def cmd_cancel(self,args):
        if self.running: await self.call('cancel'); self.say('[cancel requested]')
        else: self.say('nothing is running')
    async def cmd_history(self,args):
        runs=(await self.call('runs',limit=int(args[0]) if args else 20))['runs']
        if not runs: return self.say('no saved conversations in this workspace')
        for r in runs:
            self.say(f"{r['run_id']}  {r['status']:<14} {r['messages']} msg  {r['tokens_used'] or 0:>8,} tok  {r['task'][:70].replace(chr(10),' ')}")
    async def cmd_resume(self,args):
        rid=args[0] if args else next(iter((await self.call('runs',limit=1))['runs']),{}).get('run_id')
        if not rid: return self.say('no saved conversation to resume')
        r=await self.call('inspect',run_id=rid); s,status=r['summary'],r['status']
        self.a.provider,self.a.model=s['provider'],s['model']
        self.run_id,self.run_session=rid,session(self.a)
        self.say(f'[resumed conversation {rid}: {status}; {s["turns"]} model turns; task: {s["task"][:100]!r}]')
        if s.get('last_text'): self.say('last reply: '+s['last_text'][-600:])
        if s.get('pending_approval'):
            await self.approve(s['pending_approval']); await self.watch()
    async def cmd_model(self,args):
        a=self.a
        if not args: return self.say(self._model_line())
        if args[0]=='list':
            prov=args[1] if len(args)>1 else a.provider or 'openai'
            r=await self.call('models',provider=prov,refresh=True)
            self.say(f"{len(r['models'])} model(s) at {r['endpoint']['base_url']}:")
            for m in r['models'][:200]: self.say(f"  {m['id']}"+(f"  context {m['context']:,}" if m.get('context') else ''))
            return
        prov,model=(args[0],args[1]) if len(args)>1 else (a.provider or 'openai',args[0])
        if prov not in ('openai','anthropic','fixture'): return self.say('provider must be openai or anthropic')
        a.provider,a.model=prov,model
        if self.run_id: self.run_id=None; self.say('[model changed: your next message starts a new conversation]')
        self.say(self._model_line())
    async def cmd_status(self,args):
        self.say(self._model_line()); self.say(self._permission_line())
        if not self.run_id: return self.say('conversation: none yet (your next message starts one)')
        r=await self.call('inspect',run_id=self.run_id); s=r['summary']
        self.say(f"conversation {self.run_id}: {r['status']} · {s['turns']} model turns · {s['calls']} tool calls · messages {(s.get('segment') or {}).get('messages',1)}")
        if s.get('reason'): self.say(f"last status: {s['reason']}")
        self.say(f"conversation policy: {json.dumps(s.get('policy'),ensure_ascii=False)[:600]}")
    async def cmd_permissions(self,args):
        a=self.a
        if len(args)>=2 and args[0]=='mode' and args[1] in ('inspect','edit','execute'): a.mode=args[1]
        elif len(args)>=2 and args[0]=='execution' and args[1] in ('disabled','sandbox'): a.execution=args[1]; a.mode=None if args[1]=='disabled' and a.mode=='execute' else a.mode
        elif len(args)>=2 and args[0]=='approve': a.approve_tool=[] if args[1]=='none' else args[1].split(',')
        elif args: return self.say('usage: /permissions [mode inspect|edit|execute | execution disabled|sandbox | approve TOOL1,TOOL2 | approve none]')
        self.say(self._permission_line())
        if args and self.run_id: self.say('[applies from the next conversation (/new); this conversation keeps the permissions it started with]')
    async def cmd_devices(self,args):
        a=self.a
        if args[:1]==['grant'] and len(args)>=3: a.device,a.device_app,a.device_install=args[1],args[2],'install' in args[3:]
        elif args[:1]==['revoke']: a.device=a.device_app=None; a.device_install=False
        elif args: return self.say('usage: /devices [grant SERIAL PACKAGE [install] | revoke]')
        try: out=subprocess.run(['adb','devices','-l'],capture_output=True,text=True,timeout=15).stdout.strip()
        except (OSError,subprocess.TimeoutExpired) as e: out=f'adb unavailable: {type(e).__name__}'
        self.say(out)
        self.say(f"grant: {a.device}: app {a.device_app}{' (install allowed)' if a.device_install else ''}{' · allow '+','.join(a.device_allow) if a.device_allow else ''}" if a.device else 'grant: none (the agent has no device tools)')
        if args and self.run_id: self.say('[applies from the next conversation (/new)]')
    async def cmd_skills(self,args):
        from .skills import Skills
        a=self.a
        if args[:1]==['none']: a.no_skills,a.skill=True,None
        elif args[:1]==['all']: a.no_skills,a.skill=False,None
        elif args[:1]==['use'] and len(args)>1: a.no_skills,a.skill=False,args[1].split(',')
        elif args: return self.say('usage: /skills [use A,B | none | all]')
        sk=Skills(Path(a.state_dir).expanduser()/'skills.json')
        if not sk.offered and not sk.refused: self.say('no approved skills (operator approves with: python -m agent_harness.skills approve DIR)')
        for n,s in sorted(sk.offered.items()): self.say(f"  {n}  {s['digest'][:21]}…  {s['front']['description'][:110]}")
        for n,why in sorted(sk.refused.items()): self.say(f'  {n}  REFUSED: {why}')
        self.say(self._permission_line())
        if args and self.run_id: self.say('[applies from the next conversation (/new)]')
    async def cmd_attach(self,args):
        if not args: return self.say(f"attached for the next message: {self.images + [t.split(chr(10))[0] for t in self.texts] or 'nothing'}")
        root=Path(self.a.workspace).resolve(); p=Path(' '.join(args)).expanduser(); p=(p if p.is_absolute() else root/p).resolve()
        if not p.is_file(): return self.say(f'not a file: {p}')
        if p.suffix.lower() in IMAGE_EXT:
            if not p.is_relative_to(root): return self.say('images must be inside the workspace (copy it there first)')
            self.images.append(p.relative_to(root).as_posix()); return self.say(f'[image attached to your next message: {self.images[-1]}]')
        raw=p.read_bytes()
        if len(raw)>MAX_TEXT_ATTACH: return self.say(f'file too large to attach as text ({len(raw):,} bytes > {MAX_TEXT_ATTACH:,})')
        try: text=raw.decode('utf-8')
        except UnicodeDecodeError: return self.say('not a UTF-8 text file; attach images (png/jpg/webp/gif) or text files')
        self.texts.append(f'Attached file {p.name} (operator-provided):\n```\n{text}\n```'); self.say(f'[text file attached to your next message: {p.name}, {len(text):,} characters]')
    async def cmd_diff(self,args):
        if not self.run_id: return self.say('no conversation yet')
        files=(await self.call('diff',run_id=self.run_id))['files']
        if not files: return self.say('no file changes in this conversation')
        for f in files: self.say(f['diff'].rstrip('\n'))
    async def cmd_undo(self,args):
        if not self.run_id: return self.say('no conversation yet')
        if (await self.readline('restore every file this conversation changed (only where unchanged since)? [y/N] ') or '').strip().lower() not in ('y','yes'): return self.say('undo skipped')
        r=await self.call('undo',run_id=self.run_id)
        self.say(f"[undo {'done' if r['undo_ok'] else 'refused'}: {json.dumps(r['detail'],ensure_ascii=False)[:600]}]")
    async def cmd_context(self,args):
        if not self.run_id: return self.say('no conversation yet')
        s=(await self.call('inspect',run_id=self.run_id))['summary']; c=s.get('context') or {}
        self.say(f"context window {c.get('window') or '?'} tokens ({c.get('source')}) · max output {c.get('max_output')} · image parts per request {c.get('max_images','no limit')}")
        for q in s.get('requests') or []: self.say(f"  turn {q['turn']}: input {q.get('input')} tokens reported, estimate {q.get('estimate')} · {q.get('ms')} ms")
        self.say(f"compactions: {len(s.get('compactions') or [])}")
    async def cmd_usage(self,args):
        if not self.run_id: return self.say('no conversation yet')
        s=(await self.call('inspect',run_id=self.run_id))['summary']; b=s.get('budgets') or {}; seg=(s.get('segment') or {}).get('tokens',0); used=s.get('tokens_used') or 0
        self.say(f"tokens: conversation {used:,} · this message {used-seg:,}" + (f" of {b['max_tokens']:,} per message ({'reserved before each request, estimate-based' if b.get('strict_tokens') is True else 'guaranteed mode' if b.get('strict_tokens')=='guaranteed' else 'checked after each response'})" if b.get('max_tokens') else ' (no token budget set)'))
        self.say(f"breakdown: {json.dumps(s.get('token_breakdown'))} · model responses {len(s.get('usage') or [])} · requests with unknown usage {s.get('tokens_unknown_requests') or 0}")
        self.say(f"per-message limits: turns {b.get('max_turns')} · tool calls {b.get('max_calls')} · seconds {b.get('max_seconds')}")
    async def cmd_artifacts(self,args):
        sd=Path(self.a.state_dir).expanduser()
        self.say(f'state directory: {sd} (runs database, blob pre-images, artifacts, audits under audits/)')
        if not self.run_id: return
        arts=(await self.call('inspect',run_id=self.run_id))['summary']['artifacts']
        if not arts: self.say('no stored artifacts for this conversation')
        for x in arts: self.say(f"  {x['mime']:<24} {x['size']:>9,} B  {x['path']}")

def main(a,factory=default_provider):
    try: return asyncio.run(Chat(a,factory).main())
    except (ValueError,RuntimeError,OSError) as exc: print(f'Configuration error: {exc}',file=sys.stderr); return 2
