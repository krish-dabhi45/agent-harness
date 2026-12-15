"""Model-independent agent runtime: call/result types and best-effort secret redaction."""
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, Callable

# Structured tool error codes (plan section 8). Empty code means success or a plain non-zero command exit.
ERROR_CODES = frozenset({'INVALID_ARGUMENT','NOT_FOUND','DENIED','CONFLICT','DEPENDENCY_MISSING','INSTALL_REQUIRED','RATE_LIMITED',
    'TIMEOUT','OUTPUT_LIMIT','UNSUPPORTED','NETWORK_BLOCKED','CANCELLED','RECOVERY_REQUIRED','INTERNAL',
    # Dependency provisioning (plan section 11).
    'PACKAGE_UNAVAILABLE','INCOMPATIBLE_PLATFORM','NETWORK_ERROR','VERIFICATION_FAILED',
    # ADR-0016: the device needs the operator (lock screen, system window); repeated, it stops the run as blocked.
    'DEVICE_BLOCKED',
    # ADR-0016 §3: an identical call whose result is already known (not executed, or executed with identical output again).
    'REPEATED'})

@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: dict[str, Any]
    error: str = ""

@dataclass
class Result:
    ok: bool
    text: str
    image: dict[str, str] | None = None
    code: str = ""
    # File effects actually committed: [{'path','before','after'}] with SHA-256 or 'absent'.
    mutations: list[dict] = field(default_factory=list)
    # Typed observation for deduplication, e.g. {'kind':'file_read','path','revision','start','end','output_sha'}.
    observation: dict | None = None
    # SHA-256 of the artifact holding the full output (or original image) when one was stored.
    artifact: str | None = None

@dataclass
class Turn:
    calls: list[Call] = field(default_factory=list)
    text: str = ""
    usage: dict = field(default_factory=dict)
    complete: bool = True
    # Total tokens billed for this call (input incl. cache + output) from provider usage; None = unknown, never 0.
    tokens: int | None = None
    # Size of the request as the model saw it plus output (after any server-side compaction); None = same as tokens.
    context_tokens: int | None = None
    # Request facts for evidence (no content): HTTP status, provider request id, SDK retries, latency, settings sent.
    meta: dict = field(default_factory=dict)

class Provider(Protocol):
    name: str
    model: str
    def start(self, task: str, images: list[dict]) -> list[dict]: ...
    async def turn(self, history: list[dict], tools: list[dict], emit: Callable) -> Turn: ...
    def add_results(self, history: list[dict], calls: list[Call], results: list[Result]) -> None: ...
    async def close(self) -> None: ...

# ── formerly security.py ────────────────────────────────────────
# Best-effort secret redaction for text leaving the tool boundary (model, journal, UI). Not a guarantee.
MARKER = '[REDACTED:'
# shortcut: fixed pattern list, no entropy scoring; extend with operator-configured patterns when the policy file lands.
# (name, pattern, gate, hints). Every match contains its gate and one of its hints (case-sensitive), so the
# prefilter never hides a match. Gates are scanned once per text; hints only when their gate is present.
TOKENS = [(name, re.compile(rx), gate, hints) for name, rx, gate, hints in (
    ('private_key', r'-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)', '-----', ('PRIVATE KEY-----',)),
    ('anthropic_key', r'\bsk-ant-[A-Za-z0-9_\-]{20,}', 'sk-', ('sk-ant-',)),
    ('openai_key', r'\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}', 'sk-', ()),
    ('aws_access_key', r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b', 'A', ('AKIA', 'ASIA')),
    ('github_token', r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})', 'gh', ('ghp_', 'gho_', 'ghu_', 'ghs_', 'ghr_', 'github_pat_')),
    ('slack_token', r'\bxox[abposr]-[A-Za-z0-9\-]{10,}', 'xox', ()),
)]
GATES = tuple(dict.fromkeys(t[2] for t in TOKENS))
# Single-line patterns; group v limits replacement to the value so code structure (key names) stays readable.
SECRET_WORDS = ('key', 'secret', 'token', 'passw')
VALUES = [(name, re.compile(rx), hints) for name, rx, hints in (
    ('bearer', r'(?i)\bbearer\s+(?P<v>[A-Za-z0-9\-._~+/]{20,}=*)', ('bearer',)),
    # Quoted literal assigned to a secret-looking key: api_key = "..." / "token": "..."
    ('assignment', r'(?i)(?:api[_-]?key|secret|token|passw(?:or)?d)[\w\-]*["\']?[ \t]*[:=][ \t]*(["\'])(?P<v>[A-Za-z0-9_\-+/=.:@]{8,})\1', SECRET_WORDS),
    # .env style: SOME_TOKEN=value (uppercase key; optional "N: " / "path:N:" prefix from read_file / search_code)
    ('env_assignment', r'^(?:\d+: |\S+?:\d+:)?\s*(?:export\s+)?[A-Z0-9_]*(?:API_?KEY|SECRET|TOKEN|PASSW(?:OR)?D)[A-Z0-9_]*\s*=\s*(?P<v>[^\s#\'"]{8,})', SECRET_WORDS),
)]

def _value_sub(name):
    def sub(m):
        s = m.start()
        return m.group(0)[:m.start('v') - s] + f'{MARKER}{name}]' + m.group(0)[m.end('v') - s:]
    return sub

def redact(text):
    """Return (redacted_text, count)."""
    total = 0
    present = [g for g in GATES if g in text]
    for name, rx, gate, hints in TOKENS:
        if gate in present and (not hints or any(h in text for h in hints)):
            text, n = rx.subn(f'{MARKER}{name}]', text); total += n
    lower = text.lower()
    if not any(h in lower for h in ('bearer', *SECRET_WORDS)): return text, total
    lines = text.split('\n')
    for i, line in enumerate(lines):
        low = line.lower()
        for name, rx, hints in VALUES:
            if any(h in low for h in hints):
                line, n = rx.subn(_value_sub(name), line); total += n
        lines[i] = line
    return '\n'.join(lines), total
