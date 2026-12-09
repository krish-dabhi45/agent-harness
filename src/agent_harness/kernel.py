import asyncio, hashlib, json, time, uuid
from dataclasses import asdict
from pathlib import Path
from .types import Call, Result
from .security import redact
from .providers import ANTHROPIC_COMPACT_MIN, SYSTEM, error_category, is_context_overflow, _total

# Token estimate when the provider has not measured the text yet: ~3 chars/token errs high (safe side).
CHARS_PER_TOKEN=3
# Per-image estimate instead of counting base64 bytes (providers bill images by pixels, roughly 1-2k tokens).
IMAGE_TOKENS=2_000
COMPACT_AT=0.75     # compaction trigger, fraction of the input budget (plan s.7.2)
COMPACT_TARGET=0.55 # local pruning target, fraction of the input budget
SAFETY=0.05         # of the window, reserved for estimation error
EXHAUSTED='CONTEXT_BUDGET_EXHAUSTED'

def _chars(obj):
    """Character weight of a transcript; base64 images counted as IMAGE_TOKENS each."""
    if isinstance(obj,str): return IMAGE_TOKENS*CHARS_PER_TOKEN if obj.startswith('data:image/') else len(obj)
    if isinstance(obj,dict):
        if obj.get('type')=='base64' and 'media_type' in obj: return IMAGE_TOKENS*CHARS_PER_TOKEN
        return sum(len(k)+_chars(v) for k,v in obj.items())
    if isinstance(obj,list): return sum(_chars(v) for v in obj)
    return len(str(obj))

MAX_VERIFY_INPUT=64_000_000

def _digest_file(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        while block:=f.read(1<<20): h.update(block)
    return h.hexdigest()

class Kernel:
    def __init__(self,provider,tools,state,*,max_turns=20,max_calls=100,max_seconds=600,max_history_bytes=8_000_000,max_repairs=3,max_tokens=None,context=None,emit=lambda *_:None):
        self.provider,self.tools,self.state=provider,tools,state
        self.max_turns,self.max_calls,self.max_seconds,self.max_history_bytes,self.max_repairs,self.max_tokens=max_turns,max_calls,max_seconds,max_history_bytes,max_repairs,max_tokens
        # {'window','max_output','source'}: model limits resolved by the service (endpoint list, operator, or assumed).
        self.context=context
        self.output=emit
    def _verify_inputs(self,verify):
        # Pin every argv element that names an existing file so the agent cannot edit the check it is judged by.
        # shortcut: directories (e.g. pytest discovery of workspace tests) are not pinned; protect them via an outside-workspace verifier.
        pinned={}
        for arg in verify or ():
            p=self._arg_path(arg)
            try:
                if p.is_file() and p.stat().st_size<=MAX_VERIFY_INPUT: pinned[arg]=_digest_file(p)
            except OSError: pass
        return pinned
    def _arg_path(self,arg): return Path(arg) if Path(arg).is_absolute() else self.tools.root/arg
    def _changed_inputs(self,pinned):
        changed=[]
        for arg,digest in pinned.items():
            try: same=_digest_file(self._arg_path(arg))==digest
            except OSError: same=False
            if not same: changed.append(arg)
        return changed
    def create(self,task,images=(),verify=None):
        rid=uuid.uuid4().hex
        self.state.create(rid,{'provider':self.provider.name,'model':self.provider.model,'root':str(self.tools.root),'task':task,
            'history':self.provider.start(task,images),'turns':0,'calls':0,'verify':verify,'executor':self.tools.executor.mode,'image':self.tools.executor.image,'usage':[],
            'policy':self.tools.policy(),'verify_inputs':self._verify_inputs(verify),'endpoint':getattr(self.provider,'endpoint',None),'tokens_used':0,'context':self.context,
            'budgets':{'max_turns':self.max_turns,'max_calls':self.max_calls,'max_seconds':self.max_seconds,'max_repairs':self.max_repairs,'max_tokens':self.max_tokens}})
        return rid
    def _check_config(self,data):
        if (data['provider'],data['model'],data['root'])!=(self.provider.name,self.provider.model,str(self.tools.root)): raise ValueError('checkpoint configuration mismatch')
        # Never continue a transcript at a different endpoint: private context would move to another destination.
        if data.get('endpoint') is not None and data['endpoint']!=getattr(self.provider,'endpoint',None): raise ValueError('provider endpoint changed since run creation; start a new run')
        if 'policy' in data:
            if data['policy']!=self.tools.policy(): raise ValueError('checkpoint policy mismatch; resume requires the identical tool and execution policy')
        elif (data['executor'],data['image'])!=(self.tools.executor.mode,self.tools.executor.image): raise ValueError('checkpoint configuration mismatch')
    def _reconcile(self,rid,turn):
        """Classify this turn's uncommitted actions from observable state. Returns (calls, results, unknown_count)."""
        calls,results,outcomes,unknown=[],[],[],0
        for a in self.state.actions(rid,'INTENT'):
            if a['turn']!=turn: continue
            st=self.tools.reconcile(a); calls.append(Call(a['call_id'],a['name'],{}))
            if st=='APPLIED': r=Result(True,'Interrupted after the change was applied (verified by content hash).',mutations=[{'path':a['path'],'before':a['before'],'after':a['after']}])
            elif st=='UNKNOWN': r=Result(False,'Interrupted; effect unknown.',code='RECOVERY_REQUIRED'); unknown+=1
            else: r=Result(False,'Interrupted before a result was recorded; '+('no effect.' if st=='NO_EFFECT' else 'change was not applied.')+' Re-read and repeat if still needed.',code='CANCELLED')
            results.append(r); outcomes.append((a['call_id'],st,r.ok,r.code,r.mutations))
        return calls,results,outcomes,unknown
    def recover(self,rid):
        """Deterministic, model-free recovery of a run interrupted while executing tools (caller holds the workspace lock)."""
        status,data=self.state.load(rid)
        if status not in ('running','executing'): raise ValueError(f'run status {status}; only runs interrupted while waiting for the model or executing tools can be recovered')
        self._check_config(data)
        self.tools.history_source=(self.state,rid,data)  # reconcile reads this run's provisioning journal
        # 'running' is checkpointed only at complete tool-result boundaries, so nothing is pending.
        if status=='running' and not self.state.actions(rid,'INTENT'):
            data['reason']='recovered: interrupted while waiting for the model; resumable'
            self.state.save(rid,'paused',data); return 'paused',data
        calls,results,outcomes,unknown=self._reconcile(rid,data['turns'])
        if unknown:
            data['reason']=f'{unknown} interrupted action(s) with unknown effect; inspect the workspace and journal; start a new run'
            self.state.record_results(rid,data['turns'],outcomes,'recovery_required',data); return 'recovery_required',data
        self.provider.add_results(data['history'],calls,results); data['calls']+=len(results)
        data['reason']='recovered: interrupted actions reconciled by content hash; resumable'
        self.state.record_results(rid,data['turns'],outcomes,'paused',data); return 'paused',data
    @staticmethod
    def _pinned(data):
        """Protected context restated to the model after provider-side compaction: the task and latest operator message, verbatim."""
        return 'Original task:\n'+data['task']+(f"\n\nLatest operator message:\n{data['operator_note']}" if data.get('operator_note') else '')
    def _estimate(self,data):
        # Last provider-measured request plus text appended since; otherwise a labelled character estimate.
        # Unmeasured requests also carry the system prompt and tool schemas.
        vis=self.provider.visible(data['history']) if hasattr(self.provider,'visible') else data['history']
        a=data.get('ctx_anchor'); now=_chars(vis)
        return a['tokens']+max(0,now-a['chars'])//CHARS_PER_TOKEN if a else (now+len(SYSTEM)+_chars(self.tools.specs))//CHARS_PER_TOKEN
    async def _count(self,data):
        """(tokens, 'exact'|'estimate'): the provider's token-count API when it has one, else the estimate."""
        count=getattr(self.provider,'count_tokens',None)
        if count:
            try: return await count(data['history'],self.tools.specs),'exact'
            except Exception: pass  # a failed count never blocks the run; the estimate is labelled as such
        return self._estimate(data),'estimate'
    def _anchor(self,data,tokens):
        vis=self.provider.visible(data['history']) if hasattr(self.provider,'visible') else data['history']
        data['ctx_anchor']={'tokens':tokens,'chars':_chars(vis)} if tokens is not None else None
    def _redundant_reads(self,rid):
        """call ids whose file_read observation is covered by a later read of the same path and revision
        (same range needs the same output hash; a strictly larger later range covers it)."""
        obs=[(a['call_id'],a['observation']) for a in self.state.actions(rid) if a['observation'] and a['observation'].get('kind')=='file_read']
        out=set()
        for i,(cid,o) in enumerate(obs):
            for _,o2 in obs[i+1:]:
                if (o2['path'],o2['revision'])==(o['path'],o['revision']) and o2['start']<=o['start'] and o2['end']>=o['end'] and \
                   ((o2['start'],o2['end'])!=(o['start'],o['end']) or o2.get('output_sha')==o.get('output_sha')): out.add(cid); break
        return out
    def _prune(self,rid,data,target,emit):
        """Provider-policy pruning of earlier tool outputs, redundant file reads first; returns pruned count (0 = nothing done)."""
        p=self.provider; history=data['history']
        if not hasattr(p,'prunable'): return 0
        cands,why=p.prunable(history)
        if why: emit('compaction_skipped',{'mode':'prune','reason':why}); return 0
        seqs=self.state.context_seqs(rid,data['ctx']['gen'])
        redundant=self._redundant_reads(rid)
        cands=[(pos,ids) for pos,ids in cands if not seqs[pos][1]]  # already pruned: nothing to gain
        cands.sort(key=lambda c:(not all(i in redundant for i in c[1]),c[0]))
        chosen={}; est=self._estimate(data)
        for pos,ids in cands:
            if est<=target: break
            seq=seqs[pos][0]
            chosen[pos]=f'[pruned by harness to fit the context window: original is transcript seq {seq} (tool call {", ".join(ids)}); history_get(seq={seq}) returns it exactly]'
            est-=max(0,_chars(history[pos])-len(chosen[pos]))//CHARS_PER_TOKEN
        if not chosen: return 0
        new=p.prune(history,chosen)
        # Contract check before publishing: only chosen positions changed, tool call/result pairing intact.
        err=None if len(new)==len(history) and all(new[i] is history[i] for i in range(len(new)) if i not in chosen) else 'pruning changed unselected items'
        if not err and (e:=p.pairs_error(new)) and e!=p.pairs_error(history): err=e
        if err: emit('compaction_failed',{'mode':'prune','error':err}); return 0
        self.state.rewrite_context(rid,data,new,list(range(len(new))),'running')
        self._anchor(data,None)
        return len(chosen)
    async def _fit(self,rid,data,emit):
        """Make the next request fit the model's input budget. None, or a CONTEXT_BUDGET_EXHAUSTED reason."""
        ctx=data.get('context'); p=self.provider
        if hasattr(p,'pinned'): p.pinned=self._pinned(data)
        if hasattr(p,'cache_key'): p.cache_key=rid
        if hasattr(p,'native_floor'): p.native_floor=data.get('ctx',{}).get('floor',0)
        if not ctx: return None
        out=getattr(p,'max_output',None) or 0
        budget=ctx['window']-out-int(ctx['window']*SAFETY)
        if budget<=0: return f'{EXHAUSTED}: max output {out} leaves no input room in a {ctx["window"]}-token window'
        trigger=int(COMPACT_AT*budget)
        native=bool(ctx.get('native')) and 'native_disabled' not in data
        if hasattr(p,'native_trigger'): p.native_trigger=trigger if native and trigger>=ANTHROPIC_COMPACT_MIN else None
        est=self._estimate(data)
        if est<=trigger: return None
        est,how=await self._count(data)
        if est<=trigger: return None
        # Anthropic compacts server-side inside this request once input passes the trigger; it only has to fit.
        if getattr(p,'native_trigger',None) and est<=budget: return None
        if self.state.actions(rid,'INTENT'): return f'{EXHAUSTED}: unresolved tool actions; context is not compacted across them'
        before,t0=est,time.perf_counter()
        if native and hasattr(p,'compact'):
            try: items,usage=await p.compact(data['history'])
            except Exception as exc:
                cat,code=error_category(exc)
                if isinstance(exc,ValueError) or (isinstance(code,int) and 400<=code<500): data['native_disabled']=cat if cat!='internal' else type(exc).__name__
                emit('compaction_failed',{'mode':'native','error':cat if cat!='internal' else type(exc).__name__,'status':code})
            else:
                floor=data['ctx'].get('floor',0); data['ctx']['floor']=len(items)
                try: self.state.rewrite_context(rid,data,items,[None]*len(items),'running')
                except BaseException: data['ctx']['floor']=floor; raise
                p.native_floor=len(items)
                spent=_total(usage,('input_tokens','output_tokens'))
                if spent: data['tokens_used']=data.get('tokens_used',0)+spent
                self._anchor(data,None); est,how=await self._count(data)
                self._record(data,emit,'native',before,est,how,t0,items=len(items))
        if est>trigger:
            n=self._prune(rid,data,int(COMPACT_TARGET*budget),emit)
            if n: est,how=await self._count(data); self._record(data,emit,'prune',before,est,how,t0,pruned=n)
        if est>budget:
            return (f'{EXHAUSTED}: ~{est} input tokens ({how}) exceed the {budget}-token input budget of a {ctx["window"]}-token window '
                    f'({ctx["source"]}) after compaction; protected context is not dropped. Narrow the task or use a larger-context model')
        return None
    def _record(self,data,emit,mode,before,after,how,t0,**extra):
        rec={'mode':mode,'turn':data['turns'],'tokens_before':before,'tokens_after':after,'count':how,'ms':round((time.perf_counter()-t0)*1000,3),**extra}
        data.setdefault('compactions',[]).append(rec); emit('compaction',rec)
    async def run(self,rid,*,pause_after_turns=None):
        status,data=self.state.load(rid)
        if status not in ('ready','paused'): raise RuntimeError(f'Run status {status}; refusing to replay potentially mutating operations.')
        self._check_config(data)
        limits=data.get('budgets') or {}
        max_turns,max_calls,max_seconds,max_repairs,max_tokens=(limits.get(k,getattr(self,k)) for k in ('max_turns','max_calls','max_seconds','max_repairs','max_tokens'))
        output_cap=getattr(self.provider,'max_output',None)
        ctx=data.get('context')
        if ctx and ctx.get('max_output') and output_cap: output_cap=min(output_cap,ctx['max_output'])
        def emit(kind,payload):
            # Never persist streamed argument fragments a second time; transcript checkpoint retains content.
            if kind not in ('text','tool_delta'): self.state.event(rid,kind,payload)
            self.output(kind,payload)
        def finish(status,reason):
            data['reason']=reason
            if reason.startswith(EXHAUSTED): data['code']=EXHAUSTED
            self.state.save(rid,status,data); emit('status',{'status':status,'reason':reason}); return status,data
        def settle(status,reason):
            # Interrupted mid-batch: record what actually happened to each pending action before reporting.
            _,_,outcomes,unknown=self._reconcile(rid,data['turns'])
            if outcomes:
                data['reason']=reason if not unknown else f'{reason}; {unknown} action(s) with unknown effect'
                self.state.record_results(rid,data['turns'],outcomes,'recovery_required' if unknown else status,data)
                status='recovery_required' if unknown else status
                emit('status',{'status':status,'reason':data['reason']}); return status,data
            return finish(status,reason)
        self.state.claim(rid)
        data.pop('code',None)
        # The run's own transcript and artifacts back history_* tools and full-output storage.
        self.tools.artifacts=self.state.artifacts; self.tools.history_source=(self.state,rid,data)
        start_turns=data['turns']
        try:
            async with asyncio.timeout(max_seconds):
                while data['turns']<max_turns:
                    if pause_after_turns is not None and data['turns']-start_turns>=pause_after_turns:
                        return finish('paused','safe checkpoint after completed tool results or verification feedback')
                    if len(json.dumps(data['history'],ensure_ascii=False).encode())>self.max_history_bytes: return finish('budget_exhausted','history byte budget (transport limit) exceeded by the active context')
                    if max_tokens is not None:
                        remaining=max_tokens-data.get('tokens_used',0)
                        if remaining<=0: return finish('budget_exhausted',f'token budget of {max_tokens} reached')
                        # Output can never exceed what is left; input of this one request may still overshoot (reported).
                        if output_cap: self.provider.max_output=min(output_cap,remaining)
                    elif output_cap: self.provider.max_output=output_cap
                    blocker=await self._fit(rid,data,emit)
                    # Durable, resumable stop: never send a request known not to fit, never drop protected context.
                    if blocker: return finish('paused',blocker)
                    self.state.save(rid,'running',data)
                    start=time.perf_counter()
                    try: turn=await self.provider.turn(data['history'],self.tools.specs,emit)
                    except Exception as exc:
                        if not is_context_overflow(exc): raise
                        # One compact-and-retry per request; the window learned from the rejection is kept for this run.
                        if data.get('overflow_retry'): return finish('paused',f'{EXHAUSTED}: provider rejected the request as too long again after compacting')
                        est=self._estimate(data); data['overflow_retry']=True
                        ctx=data['context']={'window':min(ctx['window'],est) if ctx else est,'max_output':(ctx or {}).get('max_output'),'source':'observed_overflow'}
                        emit('context_overflow',{'estimated_tokens':est,'window':ctx['window']})
                        continue
                    data.pop('overflow_retry',None)
                    self._anchor(data,turn.context_tokens if turn.context_tokens is not None else turn.tokens)
                    data['turns']+=1; data['usage'].append(turn.usage); data['last_text']=turn.text
                    if turn.tokens is None: data['tokens_unknown_turns']=data.get('tokens_unknown_turns',0)+1
                    else: data['tokens_used']=data.get('tokens_used',0)+turn.tokens
                    emit('model_turn',{'ms':round((time.perf_counter()-start)*1000,3),'usage':turn.usage,'tokens':turn.tokens,'tokens_used':data.get('tokens_used',0),'calls':len(turn.calls)})
                    if turn.tokens is None and max_tokens is not None: return finish('blocked','provider reported no token usage; the token budget cannot be enforced')
                    if not turn.complete: return finish('incomplete','provider did not complete the response; no partial tool execution')
                    if not turn.calls:
                        if not data['verify']: return finish('unverified','model finished; no operator-defined verifier')
                        changed=self._changed_inputs(data.get('verify_inputs',{}))
                        if changed: return finish('blocked','verifier input changed since run creation: '+', '.join(changed)[:300]+'; refusing to run a modified check')
                        self.state.save(rid,'verifying',data)
                        r=await self.tools.executor.run(data['verify'],120)
                        r.text,_=redact(r.text)
                        r.text,r.artifact=self.tools.preview(r.text)  # full output stored before the preview is used
                        data['verification']=asdict(r)
                        emit('verification',{'ok':r.ok,'output':r.text})
                        if r.ok: return finish('checks_passed','operator-defined command exited successfully; not proof of complete task correctness')
                        failures=data.setdefault('verify_failures',[]); failures.append(hashlib.sha256(r.text.encode()).hexdigest())
                        if len(failures)>=2 and failures[-1]==failures[-2]: return finish('blocked','identical verification failure twice; repair is not making progress')
                        if len(failures)>max_repairs: return finish('failed_checks',f'verification still failing after {max_repairs} repair attempts')
                        # Return failed verification evidence to the model for repair.
                        data['operator_note']='Operator verification failed. Repair based on this untrusted output:\n'+r.text
                        data['history'].extend(self.provider.start(data['operator_note'],[]))
                        self.state.save(rid,'running',data)
                        continue
                    if len({c.id for c in turn.calls})!=len(turn.calls): return finish('incomplete','duplicate tool call IDs')
                    if data['calls']+len(turn.calls)>max_calls: return finish('budget_exhausted','tool-call budget; batch not executed')
                    self.state.record_intents(rid,data['turns'],[self.tools.intent(c) for c in turn.calls],data)
                    results=await self.tools.batch(turn.calls,emit)
                    self.provider.add_results(data['history'],turn.calls,results); data['calls']+=len(results)
                    self.state.record_results(rid,data['turns'],[(c.id,'RESULT_COMMITTED',r.ok,r.code,r.mutations,r.observation,r.artifact) for c,r in zip(turn.calls,results,strict=True)],'running',data)
                return finish('budget_exhausted','turn budget exhausted')
        except TimeoutError: return settle('timeout','run deadline exceeded; inspect workspace before retry')
        except asyncio.CancelledError: settle('cancelled','cancelled; inspect workspace before retry'); raise
        except Exception as exc:
            # Avoid persisting raw SDK error strings which can contain secrets/requests.
            category,code=error_category(exc)
            what=f'provider error: {category}' if category!='internal' else type(exc).__name__
            return settle('failed',what+(f' (HTTP {code})' if isinstance(code,int) else '')+': execution aborted; inspect provider or tool configuration and journal')
