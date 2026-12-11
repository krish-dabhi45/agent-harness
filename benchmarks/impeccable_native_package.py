"""ADR-0013: build the text-only Impeccable native-design package for operator review, from a local clone at the pinned
revision. Copies three reference files byte-for-byte, the upstream LICENSE and NOTICE.md, and adds SKILL.md, ATTRIBUTION.md
and PROVENANCE.json written for this package. Copies no scripts, hooks, binaries or engine; downloads and runs nothing.
The output is deterministic (fixed modes), so its approval digest is reproducible.
Usage: PYTHONPATH=src .venv/bin/python benchmarks/impeccable_native_package.py <impeccable clone> <output parent dir>
Then the operator reviews the directory and approves it: python -m agent_harness.skills approve <out>/impeccable-native-references"""
import hashlib, json, shutil, subprocess, sys
from pathlib import Path
from agent_harness.skills import parse, validate
from agent_harness.verify import digest

REPO, REV = 'https://github.com/pbakaus/impeccable', 'ea6c368455ab63a77ae59aabe933fa560691c019'
# MIT licence of the work ios.md/android.md derive from (per Impeccable's NOTICE), vendored unmodified (ADR-0014).
MIT_REPO, MIT_REV = 'https://github.com/ehmo/platform-design-skills', '38dad6e1e3c7f0c430a87903b3237f52922e0f4c'
MIT_FILE, MIT_SHA = Path(__file__).parent/'third_party'/'platform-design-skills-LICENSE', '1126322e2cc8d165adc4c792eeb195717de2bcc7b39be1ce77959d78e87ef685'
NAME, SRC = 'impeccable-native-references', 'workspace/custom-skills/impeccable/reference'
FILES = ('android.md', 'ios.md', 'adapt.native.md')
EXCLUDED = {
    f'{SRC}/audit.native.md': 'its report step runs scripts/impeccable (engine binary) and it depends on audit.md',
    'workspace/custom-skills/impeccable/SKILL.md': 'routes to the engine launcher, which downloads an executable with curl',
    'workspace/custom-skills/impeccable/scripts/': 'launcher, engine checksums, browser scripts: executable or network-dependent',
    f'{SRC}/ (other files)': 'web/front-end commands, live browser mode and hooks: not native-design references',
}
SKILL = f"""---
name: {NAME}
description: "Native mobile platform design references: Android (Material Design 3) and iOS (Human Interface Guidelines) layout, navigation, touch, type, colour, motion and accessibility conventions, plus adapting a native design to another device class, orientation or platform. Use when designing or reviewing native Android or iOS screens."
license: Apache-2.0
metadata:
  upstream: {REPO}
  revision: {REV}
---
# Native platform design references (text only)

Three reference files from Impeccable, unchanged. Read the one that matches the target platform before designing or reviewing screens:

- `references/android.md`: Android / Material Design 3 conventions.
- `references/ios.md`: iOS / Human Interface Guidelines conventions.
- `references/adapt.native.md`: adapting an existing native design to another device class, orientation, platform or origin.

This package contains no scripts or tools. Mentions of other Impeccable commands (for example `/impeccable polish`) or files refer to the full upstream skill and are not available here. Attribution and licences: `ATTRIBUTION.md`, `LICENSE`, `NOTICE.md`, `LICENSE-platform-design-skills`.
"""
ATTRIBUTION = f"""# Attribution

`references/android.md`, `references/ios.md` and `references/adapt.native.md` are unmodified copies of
`{SRC}/<file>` from Impeccable ({REPO}) at revision {REV}, Copyright 2025 Paul Bakaus, licensed under the
Apache License 2.0 (`LICENSE`, copied unmodified). `NOTICE.md` is Impeccable's notice file, copied unmodified.

Per that notice, `ios.md` and `android.md` are distilled from ehmo's platform-design-skills
({MIT_REPO}, MIT licence). That project's licence, unmodified, from commit {MIT_REV}, is
`LICENSE-platform-design-skills`; its copyright line reads "Copyright (c) 2026" with no holder name.

`SKILL.md`, `ATTRIBUTION.md` and `PROVENANCE.json` were written for this package (agent-harness ADR-0013) and are not
part of Impeccable.
"""

def main(clone, out_parent):
    clone = Path(clone)
    head = subprocess.run(['git', '-C', str(clone), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    dirty = subprocess.run(['git', '-C', str(clone), 'status', '--porcelain'], capture_output=True, text=True, check=True).stdout
    if head != REV or dirty: sys.exit(f'clone must be clean at {REV} (HEAD {head}, {len(dirty.splitlines())} changed paths)')
    out = Path(out_parent)/NAME
    if out.exists(): shutil.rmtree(out)
    (out/'references').mkdir(parents=True)
    sources = {}
    for f in FILES:
        b = (clone/SRC/f).read_bytes(); (out/'references'/f).write_bytes(b); sources[f'references/{f}'] = {'source': f'{SRC}/{f}', 'sha256': hashlib.sha256(b).hexdigest()}
    for f in ('LICENSE', 'NOTICE.md'):
        b = (clone/f).read_bytes(); (out/f).write_bytes(b); sources[f] = {'source': f, 'sha256': hashlib.sha256(b).hexdigest()}
    b = MIT_FILE.read_bytes()
    if hashlib.sha256(b).hexdigest() != MIT_SHA: sys.exit('vendored MIT licence differs from the reviewed file')
    (out/'LICENSE-platform-design-skills').write_bytes(b); sources['LICENSE-platform-design-skills'] = {'source': f'{MIT_REPO} @ {MIT_REV}: LICENSE', 'sha256': MIT_SHA}
    (out/'SKILL.md').write_text(SKILL, encoding='utf-8'); (out/'ATTRIBUTION.md').write_text(ATTRIBUTION, encoding='utf-8')
    (out/'PROVENANCE.json').write_text(json.dumps({'upstream': REPO, 'revision': REV, 'license': 'Apache-2.0', 'copied_unmodified': sources,
        'written_for_this_package': ['SKILL.md', 'ATTRIBUTION.md', 'PROVENANCE.json'], 'excluded': EXCLUDED}, indent=1)+'\n', encoding='utf-8')
    for p in [out, *out.rglob('*')]: p.chmod(0o755 if p.is_dir() else 0o644)
    front, _ = parse(SKILL); errs = validate(front, out.name)
    if errs: sys.exit('; '.join(errs))
    print(json.dumps({'package': str(out), 'digest': digest(out), 'files': sorted(str(p.relative_to(out)) for p in out.rglob('*') if p.is_file())}, indent=1))

if __name__ == '__main__': main(*sys.argv[1:3])
