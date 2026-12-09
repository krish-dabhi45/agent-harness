"""Interleaved same-process A/B of warm read_file dispatch: v0.2 baseline vs current. Protected-regression check (plan s.17).
Setup: mkdir -p /tmp/ab && git archive 950840c src/agent_harness | tar -x -C /tmp/ab && mv /tmp/ab/src/agent_harness /tmp/ab/agent_harness_base
Run:   PYTHONPATH=src:/tmp/ab python benchmarks/ab_read_dispatch.py 5000"""
import asyncio, json, platform, sys, tempfile, time
from pathlib import Path
import agent_harness_base.tools as BT, agent_harness_base.types as BTy
import agent_harness.tools as CT, agent_harness.types as CTy
def pct(xs,q): xs=sorted(xs); return xs[int(q*(len(xs)-1))]
async def main(n=int(sys.argv[1]) if len(sys.argv)>1 else 5000):
    d=Path(tempfile.mkdtemp()); (d/'f.txt').write_text('sample line\n'*100)
    b=BT.Tools(d); c=CT.Tools(d)
    bc=BTy.Call('1','read_file',{'path':'f.txt'}); cc=CTy.Call('1','read_file',{'path':'f.txt'})
    for _ in range(500): await b.invoke(bc); await c.invoke(cc)
    out={'base':[], 'cur':[]}
    for i in range(n):
        for name,t,call in (('base',b,bc),('cur',c,cc)) if i%2 else (('cur',c,cc),('base',b,bc)):
            s=time.perf_counter(); r=await t.invoke(call); out[name].append((time.perf_counter()-s)*1e3); assert r.ok
    res={k:{'p50_ms':round(pct(v,.5),4),'p95_ms':round(pct(v,.95),4),'n':len(v)} for k,v in out.items()}
    res['delta_p50_pct']=round(100*(res['cur']['p50_ms']/res['base']['p50_ms']-1),1)
    res['delta_p95_pct']=round(100*(res['cur']['p95_ms']/res['base']['p95_ms']-1),1)
    res['python']=platform.python_version(); res['method']='same process, alternating order per iteration, warm, 100-line file'
    print(json.dumps(res)); await b.close(); await c.close()
asyncio.run(main())
