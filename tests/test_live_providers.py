"""LIVE provider smoke tests (plan M07 subset). Opt-in only; real API calls and real token spend.

Enable:  AGENT_HARNESS_LIVE=1
Per provider (openai, anthropic): <P>_API_KEY, optional <P>_BASE_URL, and AGENT_HARNESS_LIVE_<P>_MODEL set to an id
from `agent-harness --list-models --provider <p>`. Ceiling: 1,000,000 tokens per provider per pytest session
(input+output from provider usage; each run's budget is the remainder, so one request's input may overshoot it).
Missing configuration => skip with the exact missing item; a skip is never a pass.
"""
import asyncio, base64, hashlib, os, struct, zlib
import pytest
from agent_harness import models
from agent_harness.execution import Executor
from agent_harness.kernel import Kernel
from agent_harness.state import State
from agent_harness.tools import Tools
from agent_harness.types import Call

pytestmark = pytest.mark.live
CEILING = 1_000_000
PER_RUN = 200_000
spent = {'openai': 0, 'anthropic': 0}

def run(coro): return asyncio.run(coro)

def config(provider):
    if os.environ.get('AGENT_HARNESS_LIVE') != '1': pytest.skip('live tests disabled; set AGENT_HARNESS_LIVE=1')
    if not os.environ.get(models.KEY_ENV[provider]): pytest.skip(f'{models.KEY_ENV[provider]} not set in this environment')
    model = os.environ.get(f'AGENT_HARNESS_LIVE_{provider.upper()}_MODEL')
    if not model:
        offered = run(models.list_models(provider))
        pytest.skip(f'AGENT_HARNESS_LIVE_{provider.upper()}_MODEL not set; {models.endpoint(provider)["base_url"]} offers {len(offered)} models')
    remaining = CEILING - spent[provider]
    if remaining <= 0: pytest.skip(f'{provider} live token ceiling of {CEILING} reached this session')
    return model, min(PER_RUN, remaining)

def png_red_8x8():
    raw = b''.join(b'\x00' + b'\xff\x00\x00' * 8 for _ in range(8))
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')

async def _run(provider, model, budget, tmp_path, task, root, executor=None, images=(), verify=None):
    s = State(tmp_path / 'state.db'); t = Tools(root, executor, blobs=tmp_path / 'blobs'); p = models.provider(provider, model)
    try:
        k = Kernel(p, t, s, max_tokens=budget, max_turns=12)
        status, data = await k.run(k.create(task, images, verify))
        spent[provider] += data.get('tokens_used', 0)
        print(f'\n[live {provider} {model}] status={status} turns={data["turns"]} calls={data["calls"]} tokens={data.get("tokens_used")} reason={data.get("reason")}')
        return status, data, s
    finally: await t.close(); await p.close()

@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_model_is_listed(provider):
    model, _ = config(provider)
    assert model in {m['id'] for m in run(models.list_models(provider))}

@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_multiturn_edit_and_sandboxed_verification(provider, tmp_path):
    model, budget = config(provider)
    root = tmp_path / 'ws'; root.mkdir()
    (root / 'calc.py').write_text('def add(a, b):\n    return a - b\n')
    (tmp_path / 'check.py').write_text('import sys; sys.path.insert(0, "."); from calc import add; assert add(2, 3) == 5 and add(-1, 1) == 0\n')
    executor = Executor(root, 'sandbox', read_paths=[str(tmp_path)])
    if not run(executor.probe())['verified_isolation']: pytest.skip('sandbox unavailable; live verification only runs sandboxed')
    status, data, s = run(_run(provider, model, budget, tmp_path, 'calc.py has a bug: add must return the sum. Read it, fix it with edit_file, then stop.',
                               root, executor, verify=['/usr/bin/python3', str(tmp_path / 'check.py')]))
    try:
        assert status == 'checks_passed', data.get('reason')
        assert data['tokens_used'] > 0 and data.get('tokens_unknown_turns', 0) == 0
        assert any(a['name'] == 'edit_file' and a['status'] == 'RESULT_COMMITTED' for a in s.actions(next(iter(s.db.execute('SELECT id FROM runs')))[0]))
    finally: s.close()

@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_live_native_image_input(provider, tmp_path):
    model, budget = config(provider)
    root = tmp_path / 'ws'; root.mkdir()
    image = {'mime': 'image/png', 'data': base64.b64encode(png_red_8x8()).decode()}
    status, data, s = run(_run(provider, model, budget, tmp_path, 'What single colour fills this image? Answer with one lowercase word.', root, images=[image]))
    s.close()
    if status == 'failed' and 'bad_request' in data['reason']: pytest.skip(f'{model} rejected image input ({data["reason"]}); vision unsupported for this model')
    assert status == 'unverified' and 'red' in data['last_text'].lower(), data.get('last_text')
