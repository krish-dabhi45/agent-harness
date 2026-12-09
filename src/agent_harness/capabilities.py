"""Operator-approved offline wheel provisioning; only for explicitly trusted local runs."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from .execution import subprocess_run
from .types import Result

SAFE_ID=re.compile(r'^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}$')

class CapabilityResolver:
    def __init__(self, catalog, cache, workspace):
        self.catalog=Path(catalog).resolve(strict=True); self.cache=Path(cache).resolve(); self.root=Path(workspace).resolve()
        if self.catalog.is_relative_to(self.root) or self.cache.is_relative_to(self.root): raise ValueError('capability catalog and cache must be outside workspace')
        if self.catalog.stat().st_size>128_000: raise ValueError('catalog too large')
        self.entries=json.loads(self.catalog.read_text()); self.cache.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not isinstance(self.entries,dict) or len(self.entries)>50: raise ValueError('invalid capability catalog')
        self.lock=asyncio.Lock()
        for name,entry in self.entries.items():
            if not SAFE_ID.fullmatch(name) or not isinstance(entry,dict) or not SAFE_ID.fullmatch(entry.get('entrypoint','')): raise ValueError('invalid capability or entrypoint')
            if not isinstance(entry.get('wheels'),list) or not 1<=len(entry['wheels'])<=30: raise ValueError('explicit wheel list required')
            smoke=entry.get('smoke_args',['--version'])
            if not isinstance(smoke,list) or any(not isinstance(x,str) for x in smoke): raise ValueError('invalid smoke arguments')
            for wheel in entry['wheels']:
                if not isinstance(wheel,dict) or not re.fullmatch(r'[a-f0-9]{64}',wheel.get('sha256','')): raise ValueError('wheel sha256 required')
                p=Path(wheel['path'])
                if not p.is_absolute() or p.suffix!='.whl' or p.resolve().is_relative_to(self.root): raise ValueError('wheel must be an absolute .whl path outside workspace')
    def env(self):
        return {k:v for k,v in os.environ.items() if k in ('PATH','LANG','LC_ALL','TMPDIR')} | {'HOME':str(self.cache),'PYTHONNOUSERSITE':'1','PIP_CONFIG_FILE':os.devnull}
    async def run(self,capability,argv,timeout=60):
        if capability not in self.entries: return Result(False,'Capability is not in operator-approved catalog')
        entry=self.entries[capability]
        fingerprint=hashlib.sha256(json.dumps([entry,sys.version,sys.executable],sort_keys=True).encode()).hexdigest()[:32]
        dest=self.cache/fingerprint; binary=dest/'venv'/'bin'/entry['entrypoint']; marker=dest/'ready'
        async with self.lock:
            if not marker.is_file() or not binary.is_file():
                # Stable venv path: generated entrypoint shebangs reference the absolute path.
                # The directory is private to this service; partial installs are discarded on next attempt.
                if dest.exists(): shutil.rmtree(dest)
                dest.mkdir(mode=0o700)
                wheel_dir=dest/'wheels'; wheel_dir.mkdir()
                requirements=[]; names=set()
                for wheel in entry['wheels']:
                    p=Path(wheel['path']).resolve(strict=True)
                    if p.is_relative_to(self.root) or not p.is_file(): return Result(False,'Wheel path outside approved location or not regular')
                    if p.name in names: return Result(False,'Duplicate wheel filename')
                    names.add(p.name)
                    target=wheel_dir/p.name
                    with p.open('rb') as src,target.open('wb') as out:
                        digest=hashlib.sha256(); size=0
                        while block:=src.read(1024*1024):
                            size+=len(block)
                            if size>256_000_000: return Result(False,'Wheel exceeds size limit')
                            digest.update(block);out.write(block)
                    if digest.hexdigest()!=wheel['sha256']: return Result(False,'Approved wheel hash mismatch: '+p.name)
                    requirements.append(target.as_uri()+' --hash=sha256:'+wheel['sha256'])
                req=dest/'requirements.txt';req.write_text('\n'.join(requirements)+'\n')
                env=self.env()
                r=await subprocess_run([sys.executable,'-m','venv',str(dest/'venv')],dest,90,env)
                if not r.ok: return Result(False,'Virtual environment provisioning failed: '+r.text)
                r=await subprocess_run([str(dest/'venv/bin/python'),'-m','pip','--isolated','install','--no-index','--no-deps','--only-binary=:all:','--require-hashes','--disable-pip-version-check','-r',str(req)],dest,120,env)
                if not r.ok: return Result(False,'Approved wheel installation failed: '+r.text)
                r=await subprocess_run([str(dest/'venv/bin/python'),'-m','pip','--isolated','check'],dest,30,env)
                if not r.ok: return Result(False,'Dependency closure check failed: '+r.text)
                if not binary.is_file(): return Result(False,'Approved entrypoint was not installed')
                r=await subprocess_run([str(binary),*entry.get('smoke_args',['--version'])],dest,30,env)
                if not r.ok: return Result(False,'Capability smoke test failed: '+r.text)
                marker.write_text('verified\n')
                provisioned=True
            else: provisioned=False
        r=await subprocess_run([str(binary),*argv],self.root,timeout,self.env())
        return Result(r.ok,('provisioned and verified\n' if provisioned else 'cached capability\n')+r.text)
