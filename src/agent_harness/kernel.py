import asyncio, email.utils, hashlib, json, random, re, time, uuid
from dataclasses import asdict
from pathlib import Path
from .types import Call, Result, redact
from .providers import ANTHROPIC_COMPACT_MIN, SYSTEM, breakdown, error_category, is_context_overflow, is_image_refused, _total
from . import verify as V
from . import objective
from .objective import capture_records

# Token estimate when the provider has not measured the text yet: ~3 chars/token errs high (safe side).
CHARS_PER_TOKEN=3
# Unmeasured (first) request: system prompt and JSON tool schemas are token-dense. ADR-0014 live (inkling-2-small, 7 text-only
# first requests): actual/(chars/3) = 1.39-1.43; chars/2 gives 0.93-0.95. A measured margin for that endpoint, not a bound.
FIRST_CHARS_PER_TOKEN=2
# Per-image estimate instead of counting base64 bytes (providers bill images by pixels, roughly 1-2k tokens).
IMAGE_TOKENS=2_000
COMPACT_AT=0.75     # compaction trigger, fraction of the input budget (plan s.7.2)
COMPACT_TARGET=0.55 # local pruning target, fraction of the input budget
# of the window, reserved for estimation error. ADR-0019 §8.2 measured (qwen4-35b-a3b, NVIDIA, 1,101 unpruned requests): p95 error 2.1 %,
# worst under-estimate 7.6 %, so 5 % could overflow a full window
SAFETY=0.08
# chars per token assumed for text a prune removes: higher than CHARS_PER_TOKEN, so the removal is under-counted (conservative)
REMOVED_CHARS_PER_TOKEN=4
EXHAUSTED='CONTEXT_BUDGET_EXHAUSTED'
HEARTBEAT=20.0  # seconds between heartbeat events while waiting on the provider or a retry backoff
OUTPUT_LIMIT_CONTINUES=2  # cut-off replies continued with a note before the run stops as incomplete (OpenCode llm.ts L430-460)
DEVICE_BLOCKED_LIMIT=3  # consecutive device results needing the operator before the run stops as blocked
# ADR-0016 §3: read-only tools whose repeated identical call is refused before dispatch while their input is unchanged.
PATH_READS=frozenset({'read_file','read_image'})                                  # input: that file
WORKSPACE_READS=frozenset({'list_files','search_code','index_search','find_symbol','code_intel','index_dependencies'})  # input: the workspace
STATIC_READS=frozenset({'web_search','web_fetch','skill_load','skill_read','history_get','history_read'})  # fixed for the run
WORKSPACE_EXEC=frozenset({'run_command','run_capability'})  # may change files without reporting them: bump the workspace version

def _chars(obj):
    """Character weight of a transcript; base64 images counted as IMAGE_TOKENS each."""
    if isinstance(obj,str): return IMAGE_TOKENS*CHARS_PER_TOKEN if obj.startswith('data:image/') else len(obj)
    if isinstance(obj,dict):
        if obj.get('type')=='base64' and 'media_type' in obj: return IMAGE_TOKENS*CHARS_PER_TOKEN
        return sum(len(k)+_chars(v) for k,v in obj.items())
    if isinstance(obj,list): return sum(_chars(v) for v in obj)
    return len(str(obj))

MAX_VERIFY_INPUT=64_000_000
# Statuses whose history ends at a complete boundary, so the operator may send a follow-up (ADR-0015).
# recovery_required too: nothing is replayed; the model sees RECOVERY_REQUIRED results and the operator's message decides.
FOLLOW_UP=('unverified','checks_passed','paused','cancelled','timeout','failed','incomplete','budget_exhausted','blocked','failed_checks','recovery_required')


class Kernel:
    def __init__(self,provider,tools,state,*,max_turns=20,max_calls=100,max_seconds=600,max_history_bytes=8_000_000,max_repairs=3,max_tokens=None,strict_tokens=False,context=None,emit=lambda *_:None):
        self.provider,self.tools,self.state=provider,tools,state
        self.max_turns,self.max_calls,self.max_seconds,self.max_history_bytes,self.max_repairs,self.max_tokens=max_turns,max_calls,max_seconds,max_history_bytes,max_repairs,max_tokens
        # K07 strict: reserve each request's input (provider count, else labelled estimate) plus its output allowance before sending.
        self.strict_tokens=strict_tokens
        # {'window','max_output','source'}: model limits resolved by the service (endpoint list, operator, or assumed).
        self.context=context
        self.output=emit
        # ADR-0015: operator steering; when it returns True the run pauses at the next safe boundary (between turns).
        self.interrupt=None
    def _verify_inputs(self,verify,protect=()):
        """Pin what the agent is judged by: every verifier argv element naming an existing file or directory, and every
        operator-protected path (absent ones too: creating them later is a change). The workspace root and its ancestors
        are never pinned from argv (that would forbid all work); protect a narrower path instead."""
        pinned={}
        for arg in verify or ():
            p=self._arg_path(arg)
            try:
                if (p.is_file() and p.stat().st_size<=MAX_VERIFY_INPUT) or (p.is_dir() and not self.tools.root.is_relative_to(p.resolve())): pinned[arg]=V.digest(p)
            except (OSError,ValueError): pass  # an unreadable or oversized argv directory is not a protected input; protect explicitly
        for arg in protect: pinned[arg]=V.digest(self._arg_path(arg))
        return pinned
    def _protected_paths(self,data):
        """Workspace paths file tools must not write in this run: the operator-protected ones. Verifier argv inputs stay
        detect-only (ADR-0003): changing them blocks the run at verification."""
        root=self.tools.root
        return tuple(p for p in (self._arg_path(a).resolve() for a in data.get('protect',())) if p.is_relative_to(root) and p!=root)
    def _arg_path(self,arg): return Path(arg) if Path(arg).is_absolute() else self.tools.root/arg
    def _changed_inputs(self,pinned):
        changed=[]
        for arg,digest in pinned.items():
            try: same=V.digest(self._arg_path(arg))==digest
            except OSError: same=False
            if not same: changed.append(arg)
        return changed
    def create(self,task,images=(),verify=None,protect=(),allow_skips=False,verify_tests=False):
        rid=uuid.uuid4().hex
        self.state.create(rid,{'provider':self.provider.name,'model':self.provider.model,'root':str(self.tools.root),'task':task,
            'history':self.provider.start(task,images),'turns':0,'calls':0,'verify':verify,'executor':self.tools.executor.mode,'image':self.tools.executor.image,'usage':[],
            'policy':self.tools.policy(),'verify_inputs':self._verify_inputs(verify,protect),'protect':list(protect),'allow_skips':allow_skips,'verify_tests':verify_tests,'endpoint':getattr(self.provider,'endpoint',None),'tokens_used':0,'context':self.context,
            'budgets':{'max_turns':self.max_turns,'max_calls':self.max_calls,'max_seconds':self.max_seconds,'max_repairs':self.max_repairs,'max_tokens':self.max_tokens,'strict_tokens':self.strict_tokens}})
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
            if st=='APPLIED': r=Result(True,'Interrupted after the change was applied (verified by content hash).',
                mutations=json.loads(a['path']) if a['effect']=='file_patch' else [{'path':a['path'],'before':a['before'],'after':a['after']}])
            elif st=='UNKNOWN': r=Result(False,'Interrupted; effect unknown.',code='RECOVERY_REQUIRED'); unknown+=1
            else: r=Result(False,'Interrupted before a result was recorded; '+('no effect.' if st=='NO_EFFECT' else 'change was not applied.')+' Re-read and repeat if still needed.',code='CANCELLED')
            results.append(r); outcomes.append((a['call_id'],st,r.ok,r.code,r.mutations))
        return calls,results,outcomes,unknown
    def recover(self,rid):
        """Deterministic, model-free recovery of a run interrupted while executing tools (caller holds the workspace lock)."""
        status,data=self.state.load(rid)
        if status not in ('running','executing','verifying'): raise ValueError(f'run status {status}; only runs interrupted while waiting for the model, executing tools or verifying can be recovered')
        self._check_config(data)
        self.tools.history_source=(self.state,rid,data)  # reconcile reads this run's provisioning journal
        if status=='verifying':  # the operator's check was running: run it again on resume, before any model request
            data['reverify']=True; data['reason']='recovered: interrupted during verification; the check runs again on resume'
            self.state.save(rid,'paused',data); return 'paused',data
        # 'running' is checkpointed only at complete tool-result boundaries, so nothing is pending.
        if status=='running' and not self.state.actions(rid,'INTENT'):
            data['reason']='recovered: interrupted while waiting for the model; resumable'
            self.state.save(rid,'paused',data); return 'paused',data
        calls,results,outcomes,unknown=self._reconcile(rid,data['turns'])
        self.provider.add_results(data['history'],calls,results); data['calls']+=len(results)
        if unknown:
            data['reason']=f'{unknown} interrupted action(s) with unknown effect; inspect the workspace and journal before continuing (nothing is replayed)'
            self.state.record_results(rid,data['turns'],outcomes,'recovery_required',data); return 'recovery_required',data
        data['reason']='recovered: interrupted actions reconciled by content hash; resumable'
        self.state.record_results(rid,data['turns'],outcomes,'paused',data); return 'paused',data
    def follow_up(self,rid,text,images=(),objective_budget=None,repair=False):
        """ADR-0015: the operator's next message in the same conversation, appended to the persisted history. Turn, call,
        token and repair budgets apply per message (the segment starting here); usage stays cumulative in the run.
        ADR-0016 §4: a message never adds to a persistent objective's cumulative budget; once it is used, only an explicit
        objective_budget (new totals, at least the amounts already used) authorizes more work on it."""
        status,data=self.state.load(rid)
        o=data.get('objective_state')
        if objective_budget is not None:
            if not o: raise ValueError('objective_budget given, but this conversation has no objective')
            objective.raise_budget(o,**objective_budget)
        elif o and o['status']=='awaiting_approval':
            raise ValueError('the prototype awaits the operator\'s design decision (approve, reject or revise); a message cannot bypass it')
        elif o and o['status']=='budget_limited':
            raise ValueError(f"the objective's cumulative budget is used ({o['stop_reason']}); a message does not add budget. Raise it explicitly (objective budget) or start a new conversation")
        elif o and o['status']=='blocked':  # ADR-0017 live: the operator answered what blocked it (a reconnected phone); the objective drives the run again
            o['status'],o['stop_reason']='paused',None
        if status not in FOLLOW_UP: raise ValueError(f'run status {status}; a follow-up needs a finished or paused run'+(' (run --recover first)' if status in ('running','executing') else ''))
        if data.get('pending_approval'): raise ValueError('run awaits an operator approval decision; approve or deny it first')
        self._check_config(data)
        err=self.provider.pairs_error(data['history']) if hasattr(self.provider,'pairs_error') else None
        if err: raise ValueError(f'run history is not continuable ({err}); start a new conversation')
        if status=='incomplete' and 'output limit' in (data.get('reason') or ''):  # the cut-off reply was discarded; without this the model regenerates it unchanged
            text=(f"[harness: your previous response was cut off at the output limit and discarded, so none of its tool calls ran ({data['reason'].split(';')[0]}). "
                  'Keep each response well under that limit: write a large file in parts (write_file with the first part, then edit_file to append the rest).]\n\n')+text
        data['history'].extend(self.provider.start(text,images)); data['operator_note']=text
        if repair: data['repairs']=data.get('repairs',0)+1  # a driver's protected-check repair: cumulative, never reset by the new message
        data['segment']={'turns':data['turns'],'calls':data['calls'],'tokens':data.get('tokens_used',0),'messages':data.get('segment',{}).get('messages',1)+1}
        for k in ('verify_failures','budget_overshoot','reservation','code','length_streak','device_blocked'): data.pop(k,None)
        Progress(data).reset()  # an operator message is new direction: stagnation strikes start over
        data['ws_version']=data.get('ws_version',0)+1  # the operator may have changed files: earlier workspace reads are not reused
        self.state.save(rid,'paused',data); self.state.event(rid,'operator_message',{'chars':len(text),'images':len(images)})
        return data
    @staticmethod
    def _pinned(data):
        """Protected context restated to the model after provider-side compaction: the task and latest operator message, verbatim."""
        return ('Original task:\n'+data['task']+(f"\n\nObjective (persistent):\n{data['objective']}" if data.get('objective') else '')+
                (f"\n\nLatest operator message:\n{data['operator_note']}" if data.get('operator_note') else ''))
    def _knowledge(self,rid,data):
        """ADR-0019 §6 working knowledge: what the harness's own records say the run has established, rebuilt before each request once
        earlier results were pruned (live: 212 of 249 repeated reads came after pruning, none while the original was in context). No model
        inference and no model-written text: file revisions from journaled reads and writes, checked against the disk; builds, captures,
        loaded skills and failed strategies. Sent after the last message, outside the cacheable prefix. None before any pruning."""
        if not data.get('pruned_ids'): return None
        files,inst,caps,skills={},None,[],[]
        for a in self.state.actions(rid):
            o=a['observation'] or {}
            if not a['ok']: continue
            if o.get('kind')=='file_read': files[o['path']]=(o['revision'],f'read lines {o["start"]}-{o["end"]}'+(f' of {o["lines"]}' if 'lines' in o else ''))
            for m in a['mutations'] or ():
                if m.get('after') and m['after']!='absent': files[str(m['path']).removeprefix('./')]=(m['after'],'written')
            if o.get('kind')=='device_install': inst=f'{o["path"]} sha256={o["apk_sha256"][:12]}'
            caps+=[f'{c["path"]}@{(c.get("build") or "unknown")[:8]}' for c in capture_records([o])]
            if o.get('kind')=='skill_load' and o['name'] not in skills: skills.append(o['name'])
        rows=[]
        for path,(rev,how) in list(files.items())[-KNOW_FILES:]:
            try: now=self.tools._hash(path)
            except (OSError,ValueError): now=None
            rows.append(f'- {path} sha256={rev[:12]} {how}'+('' if now==rev else ' — CHANGED since (by a command or the operator)' if now and now!='absent' else ' — no longer exists'))
        failed=[f'- {f["what"]}: '+'; '.join(f['calls'])[:300] for f in (data.get('progress') or {}).get('failed',[])[-3:]]
        g=(data.get('objective_state') or {}).get('gate') or {}
        # ADR-0019 §35: what the run must still satisfy, restated beside the facts (Lost in the Middle: the end of the request)
        reqs=self._mandatory(g.get('bind') or {})
        decided=[f'- {d["decision"]} (submission {d.get("submission")})'+(f': {d["note"][:200]}' if d.get('note') else '') for d in g.get('decisions',[])[-3:]]
        out=('[harness working knowledge, from its own records; earlier tool results were pruned from context. A read of an unchanged file '
             'returns the same text again: read only the lines you need now.]\nFiles (latest first in the list end):\n'+'\n'.join(rows)
             +(f'\nInstalled build: {inst}' if inst else '')+(f'\nDevice captures ({len(caps)}): '+', '.join(caps[-12:]) if caps else '')
             +(f'\nSkills loaded: {", ".join(skills)}' if skills else '')+('\nStrategies that already failed (do not repeat):\n'+'\n'.join(failed) if failed else '')
             +('\nOperator design decisions (from the operator, recorded by the harness):\n'+'\n'.join(decided) if decided else ''))
        # the requirements come last so a cut never drops them
        tail=(f'\nMandatory requirements ({reqs[0]}):\n'+'\n'.join(reqs[1]))[:KNOW_CHARS//2] if reqs else ''
        return out[:KNOW_CHARS-len(tail)]+tail
    def _mandatory(self,bind):
        """(PRD-1 path@revision, ['- R-nn title']) for the bound PRD-1's mandatory requirements, or None."""
        from .prd import REQ
        if 'prd1' not in bind: return None
        try: raw=self.tools._read(self.tools.path(bind['prd1']))
        except (OSError,ValueError): return None
        rows=[f'- {m.group(1)} {m.group(2)[:90]}' for line in raw.decode('utf-8','replace').splitlines() if (m:=REQ.match(line)) and m.group(3)=='mandatory']
        return (f'{bind["prd1"]} sha256={hashlib.sha256(raw).hexdigest()[:12]}',rows) if rows else None
    def _estimate(self,data):
        # Last provider-measured request plus text appended since; otherwise a labelled character estimate.
        # Unmeasured requests also carry the system prompt and tool schemas.
        vis=self.provider.visible(data['history']) if hasattr(self.provider,'visible') else data['history']
        a=data.get('ctx_anchor'); now=_chars(vis)
        note=len(getattr(self.provider,'notes',None) or '')  # the working-knowledge block is sent too (ADR-0019 §8.2)
        return a['tokens']+max(0,now-a['chars']+note)//CHARS_PER_TOKEN if a else (now+note+len(SYSTEM)+_chars(self.tools.specs))//FIRST_CHARS_PER_TOKEN
    async def _count(self,data):
        """(tokens, 'exact'|'estimate'): the provider's token-count API when it has one, else the estimate."""
        count=getattr(self.provider,'count_tokens',None)
        if count:
            try: return await count(data['history'],self.tools.specs),'exact'
            except Exception: pass  # a failed count never blocks the run; the estimate is labelled as such
        return self._estimate(data),'estimate'
    def _anchor(self,data,tokens):
        vis=self.provider.visible(data['history']) if hasattr(self.provider,'visible') else data['history']
        # the measured request carried the knowledge block too: its characters are part of the anchor, so it is not counted twice
        data['ctx_anchor']={'tokens':tokens,'chars':_chars(vis)+len(getattr(self.provider,'notes',None) or '')} if tokens is not None else None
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
    def _prune(self,rid,data,target,emit,protect=True):
        """Provider-policy pruning of earlier tool outputs, redundant file reads first; returns pruned count (0 = nothing done)."""
        p=self.provider; history=data['history']
        if not hasattr(p,'prunable'): return 0
        cands,why=p.prunable(history)
        if why: emit('compaction_skipped',{'mode':'prune','reason':why}); return 0
        seqs=self.state.context_seqs(rid,data['ctx']['gen'])
        redundant=self._redundant_reads(rid)
        names=_call_names(history)
        # skill guidance stays (live: the build skill was cut to a placeholder before the UI was written); old screen reads go
        # first after redundant file reads, since only the latest screen is ever acted on
        # and the model's last PROTECT_TURNS turns keep their results (live: a target under the unprunable floor pruned each
        # result one turn after it arrived, and the model re-ran the same command 9 times)
        turns=[i for i,h in enumerate(history) if h.get('role')=='assistant' or h.get('type')=='function_call']
        floor=(turns[-PROTECT_TURNS] if len(turns)>=PROTECT_TURNS else 0) if protect else len(history)
        past=self._past_skills(rid,data)
        cands=[(pos,ids) for pos,ids in cands if pos<floor and not seqs[pos][1] and not any(names.get(i) in GUIDANCE_TOOLS and i not in past for i in ids)]  # already pruned: nothing to gain
        cands.sort(key=lambda c:(not all(i in redundant for i in c[1]),not all(str(names.get(i)).startswith('device_') for i in c[1]),c[0]))
        chosen={}; est=self._estimate(data)
        for pos,ids in cands:
            if est<=target: break
            chosen[pos]=self._placeholder(seqs,pos,ids,'pruned')
            est-=max(0,_chars(history[pos])-len(chosen[pos]))//CHARS_PER_TOKEN
        return self._publish(rid,data,chosen,emit,'prune')
    def _past_skills(self,rid,data):
        """ADR-0019 §14: call ids of skill_load/skill_read results whose skill serves only pipeline steps already behind the run
        (live: the audit skill's body stayed in every request of the Flutter build). Steps run audit, prd, design, code, review; a
        step is behind once a later step's bound file exists. Without a gate nothing is behind."""
        from .tools import STEP_SKILLS
        bind=((data.get('objective_state') or {}).get('gate') or {}).get('bind') or {}
        order=['audit','prd','design','code','review']
        reached=max((order.index(st) for st,role in (('prd','prd2'),('design','design'),('code','source')) if role in bind and (self.tools.root/bind[role]).exists()),default=-1)
        if reached<0: return set()
        live={n for st in order[reached:] for n in STEP_SKILLS[st][1]}
        return {a['call_id'] for a in self.state.actions(rid) if a['name'] in GUIDANCE_TOOLS and a['observation'] and a['observation'].get('name') not in live}
    @staticmethod
    def _placeholder(seqs,pos,ids,why):
        # short: live, 333 long placeholders held 18k tokens. ADR-0019: no history_get hint (live: 54 history calls, then the same read
        # again); a pruned read is restored by repeating it, and what the run knows is restated in the working-knowledge block
        # an image the endpoint cap replaced may show a screen that is gone: it keeps the address of its stored original
        return f'[{why}: repeat the call if you need it again]' if why=='pruned' else f'[{why}; history_get(seq={seqs[pos][0]})]'
    def _publish(self,rid,data,chosen,emit,mode):
        """Replace the chosen positions with their placeholders as a new context generation; returns the count (0 = refused)."""
        if not chosen: return 0
        p=self.provider; history=data['history']
        new=p.prune(history,chosen)
        ids=[i for pos in chosen for i in _result_ids(history[pos])]
        # Contract check before publishing: only chosen positions changed, tool call/result pairing intact.
        err=None if len(new)==len(history) and all(new[i] is history[i] for i in range(len(new)) if i not in chosen) else 'pruning changed unselected items'
        if not err and (e:=p.pairs_error(new)) and e!=p.pairs_error(history): err=e
        if err: emit('compaction_failed',{'mode':mode,'error':err}); return 0
        gone=data.get('pruned_ids',[]); data['pruned_ids']=(gone+ids)[-4096:]
        removed=_chars(p.visible(history) if hasattr(p,'visible') else history)-_chars(p.visible(new) if hasattr(p,'visible') else new)
        try: self.state.rewrite_context(rid,data,new,list(range(len(new))),'running')
        except BaseException: data['pruned_ids']=gone; raise
        # ADR-0019 §8.2: the measured anchor survives, less what was removed (live: dropping it made the next estimate a chars/2
        # guess, 70 % above the measured input on all 210 post-compaction requests, so each compaction pruned far more than needed)
        a=data.get('ctx_anchor')
        data['ctx_anchor']={'tokens':max(0,a['tokens']-removed//REMOVED_CHARS_PER_TOKEN),'chars':a['chars']-removed} if a else None
        return len(chosen)
    def _limit_images(self,rid,data,cap,emit):
        """Endpoint cap on image parts per request, history included: the oldest harness-made tool images are replaced by
        references to their stored originals. User-attached images are never replaced. None, or why the request is not sent."""
        p=self.provider; found=p.images(data['history'])
        excess=len(found)-cap
        if excess<=0: return None
        user=sum(1 for _,cid in found if cid is None)
        if user>cap: return f'{user} user-attached images exceed the endpoint limit of {cap} images per request; they are not dropped'
        if self.state.actions(rid,'INTENT'): return 'unresolved tool actions; images are not replaced across them'
        seqs=self.state.context_seqs(rid,data['ctx']['gen']); chosen={}
        for pos,cid in found:  # transcript order: oldest first
            if excess<=0: break
            if cid is None or pos in chosen: continue
            chosen[pos]=self._placeholder(seqs,pos,[cid],f'image replaced by harness: the endpoint accepts at most {cap} images per request')
            excess-=sum(1 for q,_ in found if q==pos)
        if excess>0 or not self._publish(rid,data,chosen,emit,'image_limit'): return f'cannot reduce the request to the endpoint limit of {cap} images'
        emit('image_limit',{'cap':cap,'replaced':len(chosen),'images':len(found)-len(chosen)})
        return None
    async def _fit(self,rid,data,emit):
        """Make the next request fit the model's input budget. None, or a CONTEXT_BUDGET_EXHAUSTED reason."""
        ctx=data.get('context'); p=self.provider
        if hasattr(p,'pinned'): p.pinned=self._pinned(data)
        if hasattr(p,'notes'): p.notes=self._knowledge(rid,data)
        if hasattr(p,'cache_key'): p.cache_key=rid
        if hasattr(p,'native_floor'): p.native_floor=data.get('ctx',{}).get('floor',0)
        if hasattr(p,'reasoning_effort'): p.reasoning_effort=(ctx or {}).get('reasoning_effort')
        if not ctx: return None
        if ctx.get('max_images') is not None and (why:=self._limit_images(rid,data,ctx['max_images'],emit)): return why
        out=getattr(p,'max_output',None) or 0
        budget=ctx['window']-out-int(ctx['window']*SAFETY)
        if budget<=0: return f'{EXHAUSTED}: max output {out} leaves no input room in a {ctx["window"]}-token window'
        trigger=int(COMPACT_AT*budget)
        # ADR-0017: a working-context target compacts well before the window fills; the window stays the hard limit.
        target=ctx.get('target'); prune_to=int(COMPACT_TARGET*budget)
        if target: trigger,prune_to=min(trigger,target),min(prune_to,int(target*COMPACT_TARGET/COMPACT_AT))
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
                p.native_floor=len(items); data['answered']={}  # every earlier result left the context: a repeat reads again
                spent=_total(usage,('input_tokens','output_tokens'))
                if spent: data['tokens_used']=data.get('tokens_used',0)+spent
                self._anchor(data,None); est,how=await self._count(data)
                self._record(data,emit,'native',before,est,how,t0,items=len(items))
        if est>trigger:
            n=self._prune(rid,data,prune_to,emit)
            if n: est,how=await self._count(data); self._record(data,emit,'prune',before,est,how,t0,pruned=n)
            # the window is the hard limit: only then do the latest turns' results go too
            if est>budget and (n:=self._prune(rid,data,prune_to,emit,protect=False)): est,how=await self._count(data); self._record(data,emit,'prune',before,est,how,t0,pruned=n)
        if est>budget:
            return (f'{EXHAUSTED}: ~{est} input tokens ({how}) exceed the {budget}-token input budget of a {ctx["window"]}-token window '
                    f'({ctx["source"]}) after compaction; protected context is not dropped. Narrow the task or use a larger-context model')
        return None
    def _record(self,data,emit,mode,before,after,how,t0,**extra):
        rec={'mode':mode,'turn':data['turns'],'tokens_before':before,'tokens_after':after,'count':how,'ms':round((time.perf_counter()-t0)*1000,3),**extra}
        data.setdefault('compactions',[]).append(rec); emit('compaction',rec)
    @staticmethod
    async def _beat(aw,emit,phase):
        """Await `aw`, emitting a heartbeat every HEARTBEAT seconds so a long wait is visibly alive."""
        t=asyncio.ensure_future(aw); t0=time.monotonic()
        try:
            while True:
                done,_=await asyncio.wait({t},timeout=HEARTBEAT)
                if done: return t.result()
                emit('heartbeat',{'phase':phase,'elapsed_s':round(time.monotonic()-t0)})
        finally:
            if not t.done(): t.cancel()
    async def _request(self,data,emit):
        """One model turn under the run's single retry policy (reliability.py): transient provider failures are retried
        with backoff; permanent ones, context overflow, waits beyond MAX_RETRY_AFTER and any attempt that already changed
        the history are raised. Every physical attempt is counted in data['api_attempts']."""
        for attempt in range(1,MAX_ATTEMPTS+1):
            data['api_attempts']=data.get('api_attempts',0)+1; size=len(data['history'])
            try: return await self._beat(self.provider.turn(data['history'],self.tools.specs,emit),emit,'model_request')
            except Exception as exc:
                if is_context_overflow(exc) or len(data['history'])!=size: raise
                cat,code=error_category(exc); hint=retry_after(exc)
                if classify(cat)!='transient' or attempt==MAX_ATTEMPTS or (hint is not None and hint>MAX_RETRY_AFTER): raise
                wait=delay(attempt,hint,category=cat)
                ev={'turn':data['turns'],'attempt':attempt,'category':cat,'status':code,'wait_s':round(wait,2),'basis':'retry-after' if hint is not None else 'backoff'}
                data.setdefault('retries',[]).append(ev); emit('retry',ev)
                await self._beat(asyncio.sleep(wait),emit,'retry_backoff')
    async def run(self,rid,*,pause_after_turns=None):
        status,data=self.state.load(rid)
        if status not in ('ready','paused'): raise RuntimeError(f'Run status {status}; refusing to replay potentially mutating operations.')
        self._check_config(data)
        limits=data.get('budgets') or {}
        max_turns,max_calls,max_seconds,max_repairs,max_tokens,strict=(limits.get(k,getattr(self,k)) for k in ('max_turns','max_calls','max_seconds','max_repairs','max_tokens','strict_tokens'))
        output_cap=getattr(self.provider,'max_output',None)
        ctx=data.get('context')
        # The run's limit (operator or endpoint list) replaces the adapter's default; min() kept --max-output above 8192 from ever applying.
        if ctx and ctx.get('max_output') and output_cap: output_cap=ctx['max_output']
        def emit(kind,payload):
            # Never persist streamed argument fragments a second time; transcript checkpoint retains content.
            if kind not in ('text','tool_delta'): self.state.event(rid,kind,payload)
            self.output(kind,payload)
        def finish(status,reason):
            data['reason']=reason
            if reason.startswith(EXHAUSTED): data['code']=EXHAUSTED
            self.state.save(rid,status,data)
            if status in ('blocked','recovery_required') or data.get('code')=='APPROVAL_REQUIRED': emit('blocker',{'status':status,'code':data.get('code'),'reason':reason})
            emit('status',{'status':status,'reason':reason}); return status,data
        def unknown_request():
            # The request was sent (or may have been) and no usage came back: counted as unknown, never as 0 tokens.
            if data.pop('inflight',None) is not None: data['tokens_unknown_requests']=data.get('tokens_unknown_requests',0)+1
        def settle(status,reason):
            # Interrupted mid-batch: record what actually happened to each pending action before reporting.
            calls,results,outcomes,unknown=self._reconcile(rid,data['turns'])
            if outcomes:
                # Results recorded in the history too, so the conversation can continue (unknown effects still block that).
                self.provider.add_results(data['history'],calls,results); data['calls']+=len(results)
                data['reason']=reason if not unknown else f'{reason}; {unknown} action(s) with unknown effect'
                self.state.record_results(rid,data['turns'],outcomes,'recovery_required' if unknown else status,data)
                status='recovery_required' if unknown else status
                if unknown: emit('blocker',{'status':status,'code':'RECOVERY_REQUIRED','reason':data['reason']})
                emit('status',{'status':status,'reason':data['reason']}); return status,data
            return finish(status,reason)
        self.state.claim(rid)
        data.pop('code',None)
        # The run's own transcript and artifacts back history_* tools and full-output storage.
        self.tools.artifacts=self.state.artifacts; self.tools.history_source=(self.state,rid,data)
        self.tools.protected=self._protected_paths(data)
        # Q03: verification inputs are read-only inside sandboxed commands, so even a temporary change is impossible there.
        root=self.tools.root
        self.tools.executor.protected=tuple(p for p in (self._arg_path(a).resolve() for a in data.get('verify_inputs',{})) if p.is_relative_to(root) and p!=root)
        if data['verify'] and 'baseline' not in data and self.tools.executor.mode!='disabled':
            # Q04: the check as found, before any agent change, so remaining failures can be classified as pre-existing or introduced.
            b=await self.tools.executor.run(data['verify'],120)
            data['baseline']={'ok':b.ok,'counts':V.counts(b.text),'failing':V.failing(b.text)}
            self.state.save(rid,'running',data); emit('verification_baseline',data['baseline'])
        start_turns=data['turns']; seg=data.get('segment') or {}
        def skip(calls,why):
            # Calls the run stops before executing still get results, so the history stays continuable (ADR-0015).
            if calls: self.provider.add_results(data['history'],calls,[Result(False,f'Not executed: {why}.',code='CANCELLED') for _ in calls])
        def loop_guard(calls,results):
            # ADR-0015 (live): the same command ran 15+ times. An identical executed call whose output is the same for the third
            # time gets a REPEATED (non-success) result: it ran, and repeating it again cannot change anything. File changes in
            # between do not reset this: if the output is still identical, they did not affect it (ADR-0016 §3).
            seen=data.setdefault('repeat_calls',{})
            for i,(c,r) in enumerate(zip(calls,results)):
                if c.name=='device_screen' or r.image or r.code in ('DENIED','REPEATED'): continue  # observations (screens, images) are never replaced
                k=hashlib.sha256(json.dumps([c.name,c.arguments],sort_keys=True).encode()).hexdigest()[:16]  # across follow-ups too: a cycle can span them
                out=hashlib.sha256(f'{r.ok}{r.code}{r.text}'.encode()).hexdigest()[:16]
                n=seen[k][1]+1 if k in seen and seen[k][0]==out else 1; seen[k]=[out,n]
                if n>=3: results[i]=Result(False,f'REPEATED: this {c.name} call ran ({"succeeded" if r.ok else "failed"+(" with "+r.code if r.code else "")}) and printed exactly the same output as the previous {n-1} identical calls. '
                    'Whatever changed in between did not affect it. Do not run it again unchanged: '+('for web_fetch, pass find or offset (next_offset) to read another part; ' if c.name=='web_fetch' else '')+
                    'read the output, change the input that produces it, or take a different step.',code='REPEATED',mutations=r.mutations,artifact=r.artifact)
        def input_key(c):
            """Key under which an identical read-only call is known to give the same result: tool, arguments and the version of
            what it reads (the file's stat for path reads; the workspace version, bumped by any file change or command, for
            workspace-wide reads). None: never deduplicated (side effects, device and browser state, unknown tools)."""
            if c.error or not isinstance(c.arguments,dict): return None
            name,args=c.name,c.arguments
            if name=='run_command' and (q:=shell_read(c)): name,args='read_file',q  # ADR-0019 §11: the same observation as read_file
            if name not in PATH_READS|WORKSPACE_READS|STATIC_READS: return None
            if name in PATH_READS:
                try: st=self.tools.path(args.get('path','')).stat(); ver=f'f{st.st_ino}:{st.st_mtime_ns}:{st.st_size}'
                except (OSError,ValueError,PermissionError): return None  # missing or refused: the tool reports it
            else: ver=f'w{data.get("ws_version",0)}' if name in WORKSPACE_READS else 's'
            # ADR-0019 §10: a result is reused only under the permissions it was produced with (redaction is part of the policy)
            return call_key(name,args)+':'+ver+':'+hashlib.sha256(json.dumps(data.get('policy'),sort_keys=True,default=str).encode()).hexdigest()[:8]
        def shell_read(c):
            return getattr(self.tools,'as_read',None) and isinstance(c.arguments,dict) and self.tools.as_read(c.arguments.get('argv'))
        def repeated(c,prior):
            emit('tool',{'id':c.id,'name':c.name,'ok':False,'code':'REPEATED','ms':0})
            # ADR-0019 §10 case A: the evidence is still in context (a pruned one is read again instead: case B, below)
            return Result(False,f'REPEATED (not executed): an identical {c.name} call (call {prior[1]}, turn {prior[0]}) read the same unchanged input and its output is still in your context above. '
                'Use it. '+('To read another part of the page, pass find or offset (next_offset). ' if c.name=='web_fetch' else '')+'Take the next step instead of repeating the read.',code='REPEATED')
        async def execute(calls,deny=()):
            """One journaled tool batch; calls the operator denied get DENIED results and never run. Returns a stop, or None."""
            self.state.record_intents(rid,data['turns'],[self.tools.intent(c) for c in calls],data)
            answered=data.setdefault('answered',{}); keys={}; barrier=False
            for c in calls:  # ADR-0019 §9.2: a read after a change in the same batch reads the changed file; it is never answered from before
                keys[c.id]=None if barrier else input_key(c)
                barrier=barrier or (c.name not in PATH_READS|WORKSPACE_READS|STATIC_READS and not shell_read(c))
            gone=set(data.get('pruned_ids',()))
            # ADR-0016 §3: refused before dispatch while the earlier result is in context; ADR-0019 §10 case B: pruned, it simply runs again
            prior={c.id:answered[keys[c.id]] for c in calls if c.id not in deny and keys[c.id] in answered and answered[keys[c.id]][1] not in gone}
            ran=iter(await self.tools.batch([c for c in calls if c.id not in deny and c.id not in prior],emit))
            results=[Result(False,'The operator denied this call; it was not executed.',code='DENIED') if c.id in deny else repeated(c,prior[c.id]) if c.id in prior else next(ran) for c in calls]
            last=max((i for i,c in enumerate(calls) if keys[c.id] is None and c.name not in PATH_READS|WORKSPACE_READS|STATIC_READS and not shell_read(c)),default=-1)
            for i,(c,r) in enumerate(zip(calls,results)):
                # a read after the batch's last change saw what is there now: keyed after the batch, so its repeat is recognised
                k=keys[c.id] or (input_key(c) if i>last and c.id not in deny else None)
                if k and r.ok: answered[k]=[data['turns'],c.id]
            for k in list(answered)[:-2048]: del answered[k]
            if any(r.mutations for r in results) or any(c.name in WORKSPACE_EXEC and c.id not in deny and not shell_read(c) for c in calls): data['ws_version']=data.get('ws_version',0)+1
            loop_guard(calls,results)
            prog=Progress(data); verdict=prog.turn(calls,results)
            if verdict=='note' and results:  # first strike: told in the batch's own result, so history stays well-formed
                f=prog.d['failed'][-1]
                results[-1].text+=(f'\n\n[harness: no progress detected ({f["what"]}). The failing strategy was: '+'; '.join(f['calls'])+'. '
                    'Do not try a variant of it. Materially different options: (1) read the last error or output and change the input that produced it; '
                    '(2) use a different tool or source for the same information; (3) narrow the step (one file, one screen, one command); '
                    '(4) if it cannot be done, stop and report the exact blocker and the evidence. A second time stops the run.]')
            self.provider.add_results(data['history'],calls,results); data['calls']+=len(results)
            data['mutations']=data.get('mutations',0)+sum(len(r.mutations or ()) for r in results)  # objective progress evidence
            if (o:=data.get('objective_state')) and o.get('scope'):  # ADR-0017: only changes inside the stage's scope are its progress
                data['scoped_mutations']=data.get('scoped_mutations',0)+sum(1 for r in results for m in r.mutations or () if objective.in_scope(o,str(m.get('path',''))))
            self.state.record_results(rid,data['turns'],[(c.id,'RESULT_COMMITTED',r.ok,r.code,r.mutations,r.observation,r.artifact) for c,r in zip(calls,results,strict=True)],'running',data)
            # Q03: checked after every batch, so a change later restored before finishing is still caught.
            changed=self._changed_inputs(data.get('verify_inputs',{}))
            if changed: return finish('blocked',f'verifier input changed during the run (turn {data["turns"]}): '+', '.join(changed)[:300]+'; refusing to continue with a modified check')
            emit('progress',{'turn':data['turns'],'mutations':sum(len(r.mutations or ()) for r in results),'stagnant_turns':prog.d['stagnant'],'strikes':prog.d['strikes']})
            if verdict=='stop': return finish('blocked',f'no progress: {prog.d["last"]}, detected twice; stopped instead of spending more tokens. Send new direction to continue')
            dev=[r for c,r in zip(calls,results) if c.name.startswith('device_')]
            if dev:  # a locked or disconnected device does not clear by polling (ADR-0015 live: 28 turns of sleep and re-read)
                data['device_blocked']=data.get('device_blocked',0)+1 if all(r.code in ('DEVICE_BLOCKED','NETWORK_ERROR') for r in dev) else 0
                if data['device_blocked']>=DEVICE_BLOCKED_LIMIT:
                    return finish('blocked','device needs the operator: '+dev[-1].text.splitlines()[0][:200]+f' ({DEVICE_BLOCKED_LIMIT} consecutive device results); unlock, reconnect or clear the device, then continue')
            return None
        async def check():
            """The operator's check after the model finished (or again after an interrupted verification). A stop, or None after
            returning a failure to the model for repair."""
            changed=self._changed_inputs(data.get('verify_inputs',{}))
            if changed: return finish('blocked','verifier input changed since run creation: '+', '.join(changed)[:300]+'; refusing to run a modified check')
            if not data['verify']: return finish('unverified','model finished; no operator-defined verifier')
            self.state.save(rid,'verifying',data)
            r=await self.tools.executor.run(data['verify'],120)
            r.text,_=redact(r.text)
            r.text,r.artifact=self.tools.preview(r.text)  # full output stored before the preview is used
            data['verification']=asdict(r)
            n=V.counts(r.text); data['verification']['counts']=n
            # Q03: an exit status of 0 is not a pass when the runner reports no tests, or skips the operator did not allow.
            problem=None if not r.ok else 'the verifier exited 0 but ran no tests' if n and n['total']==0 else \
                f'{n["skipped"]} test(s) skipped; this run does not allow skipped tests' if n and n['skipped'] and not data.get('allow_skips') else \
                'the verifier exited 0 but printed no recognizable test results; this run requires test results (exit status alone is a build-only check)' if n is None and data.get('verify_tests') else None
            passed=r.ok and not problem
            emit('verification',{'ok':passed,'output':r.text,'counts':n,'problem':problem})
            if passed: return finish('checks_passed',f'operator-defined check passed ({n["passed"]} passed, {n["skipped"]} skipped)' if n else
                                     'operator-defined command exited successfully (test counts not recognized: exit status only); not proof of complete task correctness')
            fails=V.failing(r.text); base=set((data.get('baseline') or {}).get('failing',()))
            data['verification']['classification']={'pre_existing':[f for f in fails if f in base],'introduced':[f for f in fails if f not in base],'problem':problem}
            failures=data.setdefault('verify_failures',[]); failures.append(hashlib.sha256((r.text+(problem or '')).encode()).hexdigest())
            cls=data['verification']['classification']; why=problem or (f'{len(cls["introduced"])} introduced, {len(cls["pre_existing"])} pre-existing failing test(s)' if fails else 'check failed')
            if len(failures)>=2 and failures[-1]==failures[-2]: return finish('blocked',f'identical verification failure twice; repair is not making progress ({why})')
            if len(failures)>max_repairs: return finish('failed_checks',f'verification still failing after {max_repairs} repair attempts ({why})')
            # Return failed verification evidence to the model for repair.
            data['repairs']=data.get('repairs',0)+1
            data['operator_note']='Operator verification failed'+(f' ({problem})' if problem else '')+'. Repair based on this untrusted output:\n'+r.text
            data['history'].extend(self.provider.start(data['operator_note'],[]))
            self.state.save(rid,'running',data)
            return None
        try:
            async with asyncio.timeout(max_seconds):
                if data.pop('reverify',None) and (stop:=await check()): return stop
                if (pending:=data.get('pending_approval')):
                    # Q07: the batch the model asked for is executed exactly as recorded, after the operator's decision.
                    # ADR-0015: one decision for the batch ('approve'/'deny') or one per gated call ({call id: decision}).
                    decision=data.get('approval'); gated_ids=[c['id'] for c in pending['calls'] if c['gated']]
                    per=decision if isinstance(decision,dict) else dict.fromkeys(gated_ids,decision)
                    if sorted(per)!=sorted(gated_ids) or any(v not in ('approve','deny') for v in per.values()):
                        data['code']='APPROVAL_REQUIRED'; return finish('paused',pending['reason'])
                    if any(hashlib.sha256(json.dumps(c['arguments'],sort_keys=True).encode()).hexdigest()!=c['args_sha256'] for c in pending['calls']):
                        return finish('blocked','pending approval arguments changed after the request was recorded; nothing executed')
                    del data['pending_approval'],data['approval']
                    self.state.event(rid,'approval',{'id':pending.get('id'),'turn':pending['turn'],'decisions':per})
                    calls=[Call(c['id'],c['name'],c['arguments']) for c in pending['calls']]
                    if (stop:=await execute(calls,{i for i,v in per.items() if v=='deny'})): return stop
                while data['turns']-seg.get('turns',0)<max_turns:
                    if self.interrupt and data['turns']>start_turns and self.interrupt():
                        return finish('paused','operator message received; paused at a safe checkpoint')
                    if pause_after_turns is not None and data['turns']-start_turns>=pause_after_turns:
                        return finish('paused','safe checkpoint after completed tool results or verification feedback')
                    if len(json.dumps(data['history'],ensure_ascii=False).encode())>self.max_history_bytes: return finish('budget_exhausted','history byte budget (transport limit) exceeded by the active context')
                    # ADR-0017: the objective's cumulative budgets (tokens, seconds, requests, repairs) are checked before every
                    # request, not only between segments; a follow-up or repair message never resets them.
                    stop,why,obj_left=objective.gate(data)
                    if stop: return finish(stop,why)
                    remaining=max_tokens-(data.get('tokens_used',0)-seg.get('tokens',0)) if max_tokens is not None else None
                    which=f'message token budget of {max_tokens}'
                    if obj_left is not None and (remaining is None or obj_left<remaining): remaining,which=obj_left,f"objective token budget of {data['objective_state']['budgets']['tokens']}"
                    if remaining is not None:
                        if remaining<=0: return finish('budget_exhausted',f'{which} reached')
                        # Output can never exceed what is left; input of this one request may still overshoot (reported).
                        if output_cap: self.provider.max_output=min(output_cap,remaining)
                    elif output_cap: self.provider.max_output=output_cap
                    blocker=await self._fit(rid,data,emit)
                    # Durable, resumable stop: never send a request known not to fit, never drop protected context.
                    if blocker: return finish('paused',blocker)
                    # An objective token budget always reserves (estimated unless strict='guaranteed'), so its remainder bounds the request.
                    if remaining is not None and (strict or obj_left is not None):
                        # The input is reserved from the provider's count API when the cheap estimate says it may not fit;
                        # 'estimate' (character heuristic) is not a guaranteed bound, and the basis is recorded as such.
                        # 'guaranteed' dispatches only with a provider count (no tokenizer is assumed for any model).
                        need,how=await self._count(data) if strict=='guaranteed' else (self._estimate(data),'estimate')
                        if strict=='guaranteed' and how!='exact':
                            return finish('blocked','guaranteed token budget: this endpoint offers no input-token count, so there is no defensible upper bound for the next request; not sent (use --strict-tokens for an estimated reservation)')
                        if need>=remaining and how!='exact': need,how=await self._count(data)
                        if need>=remaining: return finish('budget_exhausted',f'token budget: the next request needs ~{need} input tokens ({how}) and {remaining} of the {which} remain; not sent')
                        self.provider.max_output=min(getattr(self.provider,'max_output',None) or remaining-need,remaining-need)
                        data['reservation']={'turn':data['turns'],'input':need,'input_basis':how,'output':self.provider.max_output,'remaining':remaining,'budget':which}
                    vis=self.provider.visible(data['history']) if hasattr(self.provider,'visible') else data['history']
                    estimate,chars_estimate=self._estimate(data),(_chars(vis)+len(SYSTEM)+_chars(self.tools.specs))//CHARS_PER_TOKEN
                    data['inflight']=data['turns']  # a request in flight when the run stops has unknown usage
                    self.state.save(rid,'running',data)
                    start=time.perf_counter()
                    try: turn=await self._request(data,emit)
                    except Exception as exc:
                        if not is_context_overflow(exc): raise
                        unknown_request()
                        # One compact-and-retry per request; the window learned from the rejection is kept for this run.
                        if data.get('overflow_retry'): return finish('paused',f'{EXHAUSTED}: provider rejected the request as too long again after compacting')
                        est=self._estimate(data); data['overflow_retry']=True
                        ctx=data['context']={'window':min(ctx['window'],est) if ctx else est,'max_output':(ctx or {}).get('max_output'),'source':'observed_overflow'}
                        emit('context_overflow',{'estimated_tokens':est,'window':ctx['window']})
                        continue
                    data.pop('overflow_retry',None); data.pop('inflight',None)
                    # Estimate versus provider-reported input, per request (K07 measurement; no content recorded).
                    data.setdefault('requests',[]).append({'turn':data['turns'],'estimate':estimate,'chars_estimate':chars_estimate,'input':breakdown(turn.usage)['input'],'tokens':turn.tokens,
                        'ms':round((time.perf_counter()-start)*1000,1),**turn.meta})
                    self._anchor(data,turn.context_tokens if turn.context_tokens is not None else turn.tokens)
                    data['turns']+=1; data['usage'].append(turn.usage); data['last_text']=turn.text
                    if turn.tokens is None: data['tokens_unknown_turns']=data.get('tokens_unknown_turns',0)+1
                    else: data['tokens_used']=data.get('tokens_used',0)+turn.tokens
                    # Per-kind totals; a kind the response did not report is counted as unreported, never as 0.
                    tb=data.setdefault('token_breakdown',{'input':0,'output':0,'reasoning':0,'cached':0,'unreported':{}})
                    for k,v in breakdown(turn.usage).items():
                        if v is None: tb['unreported'][k]=tb['unreported'].get(k,0)+1
                        else: tb[k]+=v
                    if max_tokens is not None and data.get('tokens_used',0)-seg.get('tokens',0)>max_tokens: data['budget_overshoot']=data['tokens_used']-seg.get('tokens',0)-max_tokens
                    emit('model_turn',{'ms':round((time.perf_counter()-start)*1000,3),'usage':turn.usage,'tokens':turn.tokens,'tokens_used':data.get('tokens_used',0),'calls':len(turn.calls),
                                       **({'reservation':data['reservation']} if 'reservation' in data else {})})
                    if turn.tokens is None and remaining is not None: skip(turn.calls,'token usage not reported'); return finish('blocked','provider reported no token usage; the token budget cannot be enforced')
                    if not turn.complete:
                        skip(turn.calls,'the response was incomplete')
                        cut=turn.meta.get('finish_reason')=='length'
                        if cut and data.get('length_streak',0)<OUTPUT_LIMIT_CONTINUES:
                            # The cut reply is discarded; say so, or the model regenerates it unchanged (ADR-0015 live, 3.6M tokens).
                            data['length_streak']=data.get('length_streak',0)+1
                            data['history'].extend(self.provider.start(f'[harness: your previous response was cut off at the output limit ({turn.meta.get("max_tokens")} tokens, reasoning included) and none of its tool calls ran. '
                                'Keep each response well under that limit: write a large file in parts (write_file with the first part, then edit_file to append the rest).]',[]))
                            emit('output_limit',{'turn':data['turns'],'streak':data['length_streak']}); self.state.save(rid,'running',data); continue
                        return finish('incomplete',f'response cut off at the output limit (max_tokens {turn.meta.get("max_tokens")}, reasoning included); raise --max-output' if cut
                                      else 'provider did not complete the response; no partial tool execution')
                    data.pop('length_streak',None)
                    if not turn.calls:
                        if (stop:=await check()): return stop
                        continue
                    if len({c.id for c in turn.calls})!=len(turn.calls): skip(turn.calls,'duplicate tool call IDs'); return finish('incomplete','duplicate tool call IDs')
                    if data['calls']-seg.get('calls',0)+len(turn.calls)>max_calls: skip(turn.calls,'tool-call budget reached'); return finish('budget_exhausted','tool-call budget; batch not executed')
                    gated=[c for c in turn.calls if c.name in self.tools.approve and not c.error]
                    if gated:
                        # Q07: durable stop before any effect; the decision comes from the operator through the Service (resume).
                        data['pending_approval']={'turn':data['turns'],'calls':[{'id':c.id,'name':c.name,'arguments':c.arguments,'gated':c in gated,
                            'args_sha256':hashlib.sha256(json.dumps(c.arguments,sort_keys=True).encode()).hexdigest()} for c in turn.calls]}
                        # The approval id binds a decision to exactly this batch: same run, turn, calls and arguments.
                        pa=data['pending_approval']; pa['id']=hashlib.sha256(json.dumps([rid,pa['turn'],pa['calls']],sort_keys=True).encode()).hexdigest()[:16]
                        pa['reason']='awaiting operator approval for '+', '.join(f'{c.name} ({c.id})' for c in gated)[:300]+f'; approval id {pa["id"]}; resume with approve or deny'
                        data['code']='APPROVAL_REQUIRED'; return finish('paused',data['pending_approval']['reason'])
                    if (stop:=await execute(turn.calls)): return stop
                return finish('budget_exhausted','turn budget exhausted')
        except TimeoutError: unknown_request(); return settle('timeout','run deadline exceeded; inspect workspace before retry')
        except asyncio.CancelledError: unknown_request(); settle('cancelled','cancelled; inspect workspace before retry'); raise
        except Exception as exc:
            unknown_request()
            # Avoid persisting raw SDK error strings which can contain secrets/requests.
            category,code=error_category(exc)
            what=f'provider error: {category}' if category!='internal' else type(exc).__name__
            hint={'auth':'the API key is missing or invalid','permission':'the API key was rejected for this model (wrong, revoked or unauthorized key)',
                  'rate_limited':'rate limit reached; wait and retry','not_found':'the model or endpoint path was not found'}.get(category)
            if is_image_refused(exc): hint='the endpoint refused image input for this model; start the run with --max-images 0'
            n=1+sum(1 for e in data.get('retries',()) if e['turn']==data['turns']); retried=f'; {n} attempt(s)' if classify(category)=='transient' else ''
            return settle('failed',what+(f' (HTTP {code})' if isinstance(code,int) else '')+(f' - {hint}' if hint else '')+retried+': execution aborted; inspect provider or tool configuration and journal')

# ── formerly reliability.py ────────────────────────────────────────
# ADR-0016 M1: the one physical-request retry policy, repeated-call cycle detection and evidence-based stagnation.
# Sources (docs/evidence/adr0016.json#m0/upstream-reviews.md): retry classes, Retry-After precedence and jitter from Kilo Code retry.ts L26-121; SDK
# retries disabled so attempts never multiply (Kilo llm.ts L510); retry-after ceiling from OpenCode model-retry.ts L11-20;
# cycles of length 1-5 over sorted-key call hashes from Gemini CLI loopDetectionService.ts L313-349; two strikes from
# Gemini client.ts L791-899; no-progress counters from Codex ext/goal accounting.rs L155-246.
MAX_ATTEMPTS = 6            # physical requests per model turn: the first plus five retries (Kilo RETRY_MAX_RETRIES = 5)
INITIAL_DELAY = 2.0         # seconds; doubles per retry
MAX_DELAY_NO_HEADER = 30.0  # without a server hint (Kilo RETRY_MAX_DELAY_NO_HEADERS)
MAX_RETRY_AFTER = 900.0     # a server hint is honoured up to 15 min (OpenCode); longer waits stop the run instead
JITTER = 0.25               # additive, 0..+25 %
# 429 without a server hint: rate windows clear in minutes, not seconds (ADR-0016 live: NVIDIA 429 outlasted 2-30 s backoff)
RATE_INITIAL_DELAY, RATE_MAX_DELAY = 10.0, 120.0
TRANSIENT = frozenset({'rate_limited', 'server', 'overloaded', 'timeout', 'connection'})
INCOMPLETE_RETRIES = 2      # a response that ended without a finish reason and without usable output (Kilo)

def classify(category):
    """'transient' (retry with backoff) or 'permanent' (stop now) for a providers.error_category() category."""
    return 'transient' if category in TRANSIENT else 'permanent'

def retry_after(exc):
    """Seconds the server asked to wait (retry-after-ms, then retry-after as seconds or an HTTP date), or None."""
    headers = getattr(getattr(exc, 'response', None), 'headers', None) or {}
    try:
        if (ms := headers.get('retry-after-ms')) is not None: return max(0.0, float(ms) / 1000)
        if (v := headers.get('retry-after')) is not None:
            try: return max(0.0, float(v))
            except ValueError:
                when = email.utils.parsedate_to_datetime(v)
                return max(0.0, when.timestamp() - time.time()) if when else None
    except (TypeError, ValueError, AttributeError): return None
    return None

def delay(attempt, hint=None, rand=random.random, category=None):
    """Wait before retry number `attempt` (1-based). A server hint wins; otherwise capped exponential with additive jitter,
    slower for rate limits."""
    if hint is not None: return hint
    first, cap = (RATE_INITIAL_DELAY, RATE_MAX_DELAY) if category == 'rate_limited' and INITIAL_DELAY else (INITIAL_DELAY, MAX_DELAY_NO_HEADER)
    base = first * 2 ** (attempt - 1)
    return min(cap, base + base * JITTER * rand())

def call_key(name, arguments):
    if name.startswith('device_') and isinstance(arguments, dict):  # a new observation id per screen read hides navigation cycles
        arguments = {k: v for k, v in arguments.items() if k != 'observation'}
    return hashlib.sha256(json.dumps([name, arguments], sort_keys=True, default=str).encode()).hexdigest()[:16]

CYCLE_REPEATS = 5   # a cycle must repeat this many times in a row (Gemini TOOL_CALL_LOOP_THRESHOLD)
MAX_CYCLE = 5       # longest cycle checked (A, AB, ABC, ... up to 5 distinct steps)

def cycle(keys):
    """Length of the shortest cycle (1..MAX_CYCLE) that the tail of `keys` repeats CYCLE_REPEATS times, else 0."""
    for k in range(1, MAX_CYCLE + 1):
        n = k * CYCLE_REPEATS
        if len(keys) >= n and all(keys[-n + i] == keys[-k + i % k] for i in range(n)): return k
    return 0

PROTECT_TURNS = 3  # the latest model turns whose tool results are never pruned
GUIDANCE_TOOLS = ('skill_load', 'skill_read')  # results pruned only once their pipeline steps are behind the run (Kernel._past_skills)
KNOW_FILES, KNOW_CHARS = 40, 6_000  # working-knowledge block: files listed, total characters

def _result_ids(h):
    """Tool call ids whose result or arguments this history item carries (chat, Responses, Anthropic formats)."""
    ids = [h.get('tool_call_id') or h.get('tool')] if h.get('role') == 'tool' else [h['call_id']] if h.get('type') == 'function_call_output' else []
    ids += [t.get('id') for t in h.get('tool_calls') or ()]
    ids += [b.get('tool_use_id') or b.get('id') for b in h['content'] if isinstance(b, dict) and b.get('type') in ('tool_result', 'tool_use')] if isinstance(h.get('content'), list) else []
    if (cid := _image_call(h)): ids.append(cid)
    return [i for i in ids if i]

def _image_call(h):
    c = h.get('content') if h.get('role') == 'user' else None
    t = c[0].get('text', '') if isinstance(c, list) and c and isinstance(c[0], dict) else ''
    return t[len('Image artifact from tool call '):] if t.startswith('Image artifact from tool call ') else None

def _call_names(history):
    """{tool call id: tool name} across the adapters' history formats (chat tool_calls, Responses items, Anthropic blocks)."""
    out = {}
    for h in history:
        for t in h.get('tool_calls') or (): out[t.get('id')] = (t.get('function') or {}).get('name')
        if h.get('type') == 'function_call': out[h.get('call_id')] = h.get('name')
        for b in h['content'] if isinstance(h.get('content'), list) else ():
            if isinstance(b, dict) and b.get('type') == 'tool_use': out[b.get('id')] = b.get('name')
    return out

STAGNANT_TURNS = 8  # consecutive model turns with no evidence of progress before a strike

class Progress:
    """Evidence of progress per turn, persisted in run data: file content the run has not produced before, or an output the
    run has not seen before (new information). Rewriting a file to content it already had (or toggling between two versions)
    is not progress. A turn with neither is stagnant. Two strikes: the first returns a note to the model, the second stops the
    run (blocked); the strike count only resets on an operator message. Each strike records the failed strategy."""
    def __init__(self, data):
        self.d = data.setdefault('progress', {'seen': [], 'stagnant': 0, 'strikes': 0, 'calls': []})
    def turn(self, calls, results):
        """Record one executed batch; returns None, 'note' (first strike) or 'stop' (second strike)."""
        d = self.d; seen = set(d['seen']); new = False
        for c, r in zip(calls, results):
            d['calls'] = (d['calls'] + [call_key(c.name, c.arguments)])[-MAX_CYCLE * CYCLE_REPEATS:]
            d['recent'] = (d.get('recent', []) + [_brief(c)])[-MAX_CYCLE * CYCLE_REPEATS:]
            if r.code == 'REPEATED': continue  # ADR-0019 §35: an answer from earlier evidence is never new progress
            h = hashlib.sha256(f'{c.name}{r.ok}{r.code}{_stable(r)}'.encode()).hexdigest()[:16]
            states = {hashlib.sha256(f"{m.get('path')}{m.get('after')}".encode()).hexdigest()[:16] for m in r.mutations or ()}
            if h not in seen or states - seen: new = True
            if c.name.startswith('device_') and r.ok and h not in seen: d['device_new'] = d.get('device_new', 0) + 1  # verification evidence (objective)
            seen |= states | {h}
        d['seen'] = list(seen)[-4096:]
        looping = cycle(d['calls'])
        d['stagnant'] = 0 if new and not looping else d['stagnant'] + 1
        if looping or d['stagnant'] >= STAGNANT_TURNS:
            d['strikes'] += 1; d['stagnant'] = 0
            d['last'] = f'the same {looping}-step tool-call cycle repeated {CYCLE_REPEATS} times' if looping else f'{STAGNANT_TURNS} turns without new file content or new tool output'
            d['failed'] = (d.get('failed', []) + [{'what': d['last'], 'calls': list(dict.fromkeys(d['recent'][-2 * (looping or MAX_CYCLE):])), 'last_result': _stable(results[-1])[:300] if results else ''}])[-10:]
            d['calls'] = []
            return 'stop' if d['strikes'] >= 2 else 'note'
        return None
    def reset(self): self.d.update(stagnant=0, strikes=0, calls=[])

def _brief(c):
    a = c.arguments if isinstance(c.arguments, dict) else {}
    return f'{c.name} ' + json.dumps({k: v for k, v in a.items() if k not in ('content', 'content_lines', 'new_text', 'old_text', 'observation')}, default=str)[:160]

def _stable(r):
    """Tool output without per-call identifiers (observation ids, timestamps) that make identical screens look new."""
    return re.sub(r'\b[0-9a-f]{12,64}\b|\b\d{10}(\.\d+)?\b|\bbytes=\d+', '#', r.text or '')  # bytes=: run_command's header length follows them
