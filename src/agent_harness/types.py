from dataclasses import dataclass, field
from typing import Any, Protocol, Callable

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

@dataclass
class Turn:
    calls: list[Call] = field(default_factory=list)
    text: str = ""
    usage: dict = field(default_factory=dict)
    complete: bool = True

class Provider(Protocol):
    name: str
    model: str
    def start(self, task: str, images: list[dict]) -> list[dict]: ...
    async def turn(self, history: list[dict], tools: list[dict], emit: Callable) -> Turn: ...
    def add_results(self, history: list[dict], calls: list[Call], results: list[Result]) -> None: ...
    async def close(self) -> None: ...
