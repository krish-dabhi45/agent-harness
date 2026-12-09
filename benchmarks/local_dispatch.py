"""Local warm dispatch and four-read batch benchmark, excluding model/network and state logging."""
import asyncio, json, platform, statistics, tempfile, time
from pathlib import Path
from agent_harness.tools import Tools
from agent_harness.types import Call

def stats(values):
    s=sorted(values);return {'p50_ms':round(statistics.median(s),3),'p95_ms':round(s[int(.95*(len(s)-1))],3),'n':len(s)}
async def main():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); (root/'fixture.txt').write_text('sample line\n'*100)
        t=Tools(root); c=Call('1','read_file',{'path':'fixture.txt'}); batch=[Call(str(i),'read_file',{'path':'fixture.txt'}) for i in range(4)]
        try:
            for _ in range(20): await t.invoke(c)
            singles=[];batches=[]
            for _ in range(250):
                start=time.perf_counter();r=await t.invoke(c);assert r.ok;singles.append((time.perf_counter()-start)*1000)
                start=time.perf_counter();rs=await t.batch(batch,lambda *_:None);assert all(r.ok for r in rs);batches.append((time.perf_counter()-start)*1000)
            print(json.dumps({'python':platform.python_version(),'platform':platform.platform(),'warm_read_100_lines':stats(singles),'four_read_batch':stats(batches),'excludes':'provider, network, SQLite, compilation; synthetic local fixture'},indent=2))
        finally: await t.close()
if __name__=='__main__':asyncio.run(main())
