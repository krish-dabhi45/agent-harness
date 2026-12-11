"""Compatibility evidence for candidate design skills (ADR-0012): spec validation, approval digest, progressive-loading
sizes, resource access and what each skill would need to execute. Reads local clones at recorded revisions; installs,
downloads and runs nothing from them. Usage: PYTHONPATH=src .venv/bin/python benchmarks/skills_eval.py <name>=<skill dir>@<repo dir> ..."""
import json, re, subprocess, sys, tempfile
from pathlib import Path
from agent_harness.skills import Skills, approve, parse, validate, SkillError

out, cat = {'candidates': {}}, Path(tempfile.mkdtemp())/'skills.json'
for arg in sys.argv[1:]:
    label, rest = arg.split('=', 1); d, repo = (Path(x) for x in rest.split('@'))
    rev = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    front, body = parse((d/'SKILL.md').read_text(encoding='utf-8'))
    files = [p for p in d.rglob('*') if p.is_file()]
    scripts = sorted(str(p.relative_to(d)) for p in files if p.suffix in ('.py', '.js', '.sh', '.cmd', '') and 'scripts' in p.relative_to(d).parts)
    # what the instructions tell an agent to execute, and whether anything is fetched from the network on use
    runs = sorted(set(re.findall(r'`((?:python3?|node|npx|bash|sh|\S*scripts/\S+)[^`]{0,80})`', body)))[:8]
    net = sorted({str(p.relative_to(d)) for p in files if p.suffix in ('.py', '.js', '.sh', '') and p.stat().st_size < 2_000_000
                  and re.search(r'urlopen|requests\.|fetch\(|curl |wget |https?://[^\s"\']+/(?:download|releases)', p.read_text(errors='ignore'))})
    row = {'revision': rev, 'path': str(d), 'license': front.get('license') or 'see repository LICENSE', 'name': front.get('name'),
           'spec_errors': validate(front, d.name), 'files': len(files), 'bytes': sum(p.stat().st_size for p in files),
           'description_chars': len(front.get('description', '')), 'instructions_chars': len(body), 'instructions_tokens_est': len(body)//4,
           'scripts': scripts[:12], 'instructions_execute': runs, 'network_or_download_code': net[:12]}
    if not row['spec_errors']:
        e = approve(d, cat); row['approval_digest'] = e['digest']
    out['candidates'][label] = row
s = Skills(cat)
out['catalog'] = {'offered': sorted(s.offered), 'refused': s.refused, 'listing_chars': len(s.listing()), 'listing': s.listing()}
for n in s.offered:
    out['candidates'][next(k for k, v in out['candidates'].items() if v['name'] == n)]['first_load_chars'] = len(s.load(n, set()))
print(json.dumps(out, indent=1, ensure_ascii=False))
