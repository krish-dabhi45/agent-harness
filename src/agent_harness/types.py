"""Model-independent agent runtime."""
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
