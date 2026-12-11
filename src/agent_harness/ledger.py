"""Release-status finalizer (plan Q08, ADR-0012): status is computed from evidence, never taken from the ledger's text.

A PASSED entry counts only when every evidence file it names exists and, where its directory has a SHA256SUMS file,
matches the recorded digest. Edited or missing evidence demotes the entry; a non-PASSED entry keeps the release an
engineering preview. Usage: python -m agent_harness.ledger [repo root]  (exit 1 when evidence is missing or altered)"""
import hashlib, json, subprocess, sys
from pathlib import Path

def _sums(d, cache):
    if d not in cache:
        f = d/'SHA256SUMS'
        cache[d] = {line.split(maxsplit=1)[1].strip().lstrip('*'): line.split(maxsplit=1)[0] for line in f.read_text().splitlines() if line.strip()} if f.is_file() else None
    return cache[d]

def check(root):
    root = Path(root); entries = json.loads((root/'docs'/'requirement-ledger.json').read_text())
    cache, demoted, altered, counted = {}, [], [], {}
    for e in entries:
        st = e.get('status')
        if st == 'PASSED':
            for ev in e.get('evidence_ids') or ():
                p = root/ev.split('#')[0].split(' ')[0]
                if not p.is_file(): demoted.append((e['test_id'], f'evidence missing: {ev}')); st = 'UNVERIFIED'; break
                sums = _sums(p.parent, cache)
                if sums is not None and p.name in sums and hashlib.sha256(p.read_bytes()).hexdigest() != sums[p.name]:
                    altered.append((e['test_id'], f'evidence differs from {p.parent.relative_to(root)}/SHA256SUMS: {p.name}')); st = 'UNVERIFIED'; break
            if not e.get('evidence_ids'): demoted.append((e['test_id'], 'PASSED without evidence')); st = 'UNVERIFIED'
        counted[st] = counted.get(st, 0)+1
    open_items = sum(v for k, v in counted.items() if k != 'PASSED')
    manifests = ownership(root, [d/'SHA256SUMS' for d, v in cache.items() if v is not None])
    unowned = sorted(k for k, v in manifests.items() if v != 'committed')
    return {'entries': len(entries), 'computed_status': counted, 'demoted': demoted, 'altered': altered, 'manifests': manifests,
            'release': ('engineering preview (not production-ready)' if open_items or demoted or altered or unowned else 'all ledger requirements evidenced')
                       + (f'; {len(unowned)} evidence manifest(s) not committed: their digests are only as trusted as the working tree' if unowned else '')}

def ownership(root, files):
    """Q08: a SHA256SUMS edited together with its evidence is invisible to the digest check; only the version recorded
    in git history is owned. {manifest: committed | modified since commit | untracked | unknown (no git repository)}."""
    git = lambda *a: subprocess.run(['git', '-C', str(root), *a], capture_output=True, text=True)
    if git('rev-parse', '--is-inside-work-tree').returncode != 0: return {str(f.relative_to(root)): 'unknown (no git repository)' for f in files}
    out = {}
    for f in files:
        rel = str(f.relative_to(root))
        out[rel] = 'untracked' if git('ls-files', '--error-unmatch', rel).returncode else 'modified since commit' if git('diff', '--quiet', 'HEAD', '--', rel).returncode else 'committed'
    return out

if __name__ == '__main__':
    r = check(sys.argv[1] if len(sys.argv) > 1 else '.')
    print(json.dumps(r, indent=1))
    sys.exit(1 if r['demoted'] or r['altered'] else 0)
