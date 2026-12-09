"""Local newline-delimited JSON protocol. No socket or listening port."""
import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from .execution import Executor
from .kernel import Kernel
from .providers import OpenAIProvider, AnthropicProvider
from .state import State
from .tools import Tools, image_data

MAX_LINE=256_000

def default_provider(provider,model):
    key={'openai':'OPENAI_API_KEY','anthropic':'ANTHROPIC_API_KEY'}[provider]
    if not os.environ.get(key): raise ValueError(f'{key} is not configured in the IDE process environment')
    return (OpenAIProvider if provider=='openai' else AnthropicProvider)(model)

class Service:
    def __init__(self,root,state_dir,send,provider_factory=default_provider):
        self.root=Path(root).resolve(strict=True)
        self.state_dir=Path(state_dir).expanduser().resolve()
        if not self.root.is_dir() or self.state_dir.is_relative_to(self.root): raise ValueError('state directory must be outside workspace')
        self.state_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.workspace_id=hashlib.sha256(str(self.root).encode()).hexdigest()[:24]
        import fcntl
        self.lock_fd=os.open(self.state_dir/(self.workspace_id+'.lock'),os.O_CREAT|os.O_RDWR,0o600)
        try:
            fcntl.flock(self.lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.state=State(self.state_dir/(self.workspace_id+'.sqlite3'))
        except BaseException:
            os.close(self.lock_fd); raise
        self.send=send; self.factory=provider_factory; self.active=None

    def emit(self,event,**data): self.send({'event':event,**data})
    async def handle(self,msg):
        request=msg.get('id') if isinstance(msg,dict) else None
        try:
            if not isinstance(msg,dict): raise ValueError('message must be an object')
            op=msg.get('op')
            if op=='hello': return self.emit('reply',id=request,ok=True,protocol=1,workspace=str(self.root))
            if op=='cancel':
                if self.active and not self.active.done(): self.active.cancel()
                return self.emit('reply',id=request,ok=True)
            if op=='inspect':
                status,data=self.state.load(msg['run_id'])
                return self.emit('reply',id=request,ok=True,status=status,summary={k:data.get(k) for k in ('turns','calls','reason','last_text','verification','usage')})
            if op not in ('start','resume'): raise ValueError('unknown operation')
            if self.active and not self.active.done(): raise ValueError('workspace already has an active run')
            provider=msg.get('provider'); model=msg.get('model'); task=msg.get('task')
            if provider not in ('openai','anthropic') or not isinstance(model,str) or not model.strip() or len(model)>200: raise ValueError('choose a provider and explicit model ID')
            mode=msg.get('execution','disabled'); image=msg.get('docker_image')
            if mode not in ('disabled','docker','trusted-local'): raise ValueError('invalid execution mode')
            allow_write=msg.get('allow_write',False)
            if type(allow_write) is not bool: raise ValueError('allow_write must be boolean')
            if mode!='disabled' and (not allow_write or msg.get('confirm_execution') is not True): raise ValueError('command execution requires explicit operator confirmation and write access')
            if mode=='docker' and (not isinstance(image,str) or not image or image.startswith('-')): raise ValueError('explicit Docker image required')
            verify=msg.get('verify')
            if verify is not None and (mode=='disabled' or not isinstance(verify,list) or not verify or len(verify)>64 or any(not isinstance(x,str) or not x or len(x)>8192 for x in verify)): raise ValueError('verification requires enabled execution and a nonempty argv array')
            pause=msg.get('pause_after_turns')
            if pause is not None and (type(pause) is not int or not 1<=pause<=20): raise ValueError('invalid pause limit')
            if op=='start' and (not isinstance(task,str) or not task.strip() or len(task)>100000): raise ValueError('nonempty task required')
            images=msg.get('images',[])
            if not isinstance(images,list) or len(images)>1 or any(not isinstance(x,str) for x in images): raise ValueError('at most one image path supported per task')
            key=os.getenv('BRAVE_SEARCH_API_KEY') if msg.get('web_search') is True else None
            if msg.get('web_search') is True and not key: raise ValueError('BRAVE_SEARCH_API_KEY is not configured')
            p=self.factory(provider,model)
            tools=None
            try:
                resolver=None
                catalog=self.state_dir/'capabilities.json'
                if mode=='trusted-local' and catalog.is_file():
                    from .capabilities import CapabilityResolver
                    resolver=CapabilityResolver(catalog,self.state_dir/(self.workspace_id+'-tools'),self.root)
                tools=Tools(self.root,Executor(self.root,mode,image),key,allow_write=allow_write,index_path=self.state_dir/(self.workspace_id+'-index.sqlite3'),capability_resolver=resolver)
                rid=None
                def event(kind,payload):
                    if kind!='tool_delta': self.emit('run_event',run_id=rid,kind=kind,data=payload)
                k=Kernel(p,tools,self.state,emit=event)
                if op=='resume':
                    if verify is not None or images: raise ValueError('resume uses saved verifier and attachments')
                    rid=msg['run_id']; status,data=self.state.load(rid)
                    if status!='paused': raise ValueError('only paused runs can resume')
                    if data.get('ide_write') is not allow_write or data.get('ide_web') is not bool(key): raise ValueError('resume must preserve tool permissions')
                    if (data['provider'],data['model'],data['root'],data['executor'],data['image'])!=(provider,model,str(self.root),mode,image): raise ValueError('resume configuration mismatch')
                else:
                    attachments=[image_data(tools.path(x)) for x in images]
                    rid=k.create(task,attachments,verify)
                    status,data=self.state.load(rid); data.update(ide_write=allow_write,ide_web=bool(key)); self.state.save(rid,status,data)
                self.emit('reply',id=request,ok=True,run_id=rid)
                self.active=asyncio.create_task(self._run(k,rid,p,tools,pause))
                await asyncio.sleep(0)
            except BaseException:
                if tools: await tools.close()
                await p.close(); raise
        except Exception as exc:
            # Never send arbitrary provider exception strings (may contain credentials).
            detail=str(exc) if isinstance(exc,(ValueError,KeyError)) else type(exc).__name__
            self.emit('reply',id=request,ok=False,error=detail[:500])

    async def _run(self,k,rid,p,tools,pause):
        try:
            status,data=await k.run(rid,pause_after_turns=pause)
            self.emit('finished',run_id=rid,status=status,reason=data.get('reason',''))
        except asyncio.CancelledError:
            self.emit('finished',run_id=rid,status='cancelled',reason='Inspect workspace before retry.'); raise
        except Exception as exc: self.emit('finished',run_id=rid,status='failed',reason=type(exc).__name__)
        finally:
            await tools.close(); await p.close()

    async def close(self):
        if self.active and not self.active.done(): self.active.cancel()
        if self.active: await asyncio.gather(self.active,return_exceptions=True)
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
    p=argparse.ArgumentParser();p.add_argument('--workspace',required=True);p.add_argument('--state-dir',default='~/.local/state/agent-harness/ide');a=p.parse_args()
    asyncio.run(serve(a.workspace,a.state_dir))

if __name__=='__main__': main()
