import asyncio, json, time, uuid
from dataclasses import asdict
from .types import Result

class Kernel:
    def __init__(self,provider,tools,state,*,max_turns=20,max_calls=100,max_seconds=600,max_history_bytes=8_000_000,emit=lambda *_:None):
        self.provider,self.tools,self.state=provider,tools,state
        self.max_turns,self.max_calls,self.max_seconds,self.max_history_bytes=max_turns,max_calls,max_seconds,max_history_bytes
        self.output=emit
    def create(self,task,images=(),verify=None):
        rid=uuid.uuid4().hex
        self.state.create(rid,{'provider':self.provider.name,'model':self.provider.model,'root':str(self.tools.root),'task':task,
            'history':self.provider.start(task,images),'turns':0,'calls':0,'verify':verify,'executor':self.tools.executor.mode,'image':self.tools.executor.image,'usage':[]})
        return rid
    async def run(self,rid,*,pause_after_turns=None):
        status,data=self.state.load(rid)
        if status not in ('ready','paused'): raise RuntimeError(f'Run status {status}; refusing to replay potentially mutating operations.')
        if (data['provider'],data['model'],data['root'],data['executor'],data['image'])!=(self.provider.name,self.provider.model,str(self.tools.root),self.tools.executor.mode,self.tools.executor.image): raise ValueError('checkpoint configuration mismatch')
        def emit(kind,payload):
            # Never persist streamed argument fragments a second time; transcript checkpoint retains content.
            if kind not in ('text','tool_delta'): self.state.event(rid,kind,payload)
            self.output(kind,payload)
        def finish(status,reason):
            data['reason']=reason; self.state.save(rid,status,data); emit('status',{'status':status,'reason':reason}); return status,data
        self.state.claim(rid)
        start_turns=data['turns']
        try:
            async with asyncio.timeout(self.max_seconds):
                while data['turns']<self.max_turns:
                    if pause_after_turns is not None and data['turns']-start_turns>=pause_after_turns:
                        return finish('paused','safe checkpoint after completed tool results or verification feedback')
                    if len(json.dumps(data['history'],ensure_ascii=False).encode())>self.max_history_bytes: return finish('budget_exhausted','history byte budget; compaction is not implemented')
                    self.state.save(rid,'running',data)
                    start=time.perf_counter()
                    turn=await self.provider.turn(data['history'],self.tools.specs,emit)
                    data['turns']+=1; data['usage'].append(turn.usage); data['last_text']=turn.text
                    emit('model_turn',{'ms':round((time.perf_counter()-start)*1000,3),'usage':turn.usage,'calls':len(turn.calls)})
                    if not turn.complete: return finish('incomplete','provider did not complete the response; no partial tool execution')
                    if not turn.calls:
                        if not data['verify']: return finish('unverified','model finished; no operator-defined verifier')
                        self.state.save(rid,'verifying',data)
                        r=await self.tools.executor.run(data['verify'],120)
                        data['verification']=asdict(r)
                        emit('verification',{'ok':r.ok,'output':r.text})
                        if r.ok: return finish('checks_passed','operator-defined command exited successfully; not proof of complete task correctness')
                        # Return failed verification evidence to the model for repair.
                        data['history'].extend(self.provider.start('Operator verification failed. Repair based on this untrusted output:\n'+r.text,[]))
                        self.state.save(rid,'running',data)
                        continue
                    if len({c.id for c in turn.calls})!=len(turn.calls): return finish('incomplete','duplicate tool call IDs')
                    if data['calls']+len(turn.calls)>self.max_calls: return finish('budget_exhausted','tool-call budget; batch not executed')
                    self.state.save(rid,'executing',data)
                    results=await self.tools.batch(turn.calls,emit)
                    self.provider.add_results(data['history'],turn.calls,results); data['calls']+=len(results)
                    self.state.save(rid,'running',data)
                return finish('budget_exhausted','turn budget exhausted')
        except TimeoutError: return finish('timeout','run deadline exceeded; inspect workspace before retry')
        except asyncio.CancelledError: finish('cancelled','cancelled; inspect workspace before retry'); raise
        except Exception as exc:
            # Avoid persisting raw SDK error strings which can contain secrets/requests.
            code=getattr(exc,'status_code',None)
            return finish('failed',f'{type(exc).__name__}'+(f' (HTTP {code})' if isinstance(code,int) else '')+': execution aborted; inspect provider or tool configuration and journal')
