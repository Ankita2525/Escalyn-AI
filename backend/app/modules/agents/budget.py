"""Per-turn execution limits. One object is shared by all branches of a turn; asyncio runs
them on one thread, so check-and-increment cannot interleave."""

import time
from dataclasses import dataclass, field


class BudgetExceeded(Exception):
    def __init__(self, limit: str) -> None:
        super().__init__(f"Execution budget exceeded: {limit}")
        self.limit = limit


@dataclass
class Budget:
    max_hops: int
    max_llm_calls: int
    max_tool_calls: int
    max_tokens: int
    deadline_seconds: float
    hops: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    tokens_in: int | None = None  # None until a provider reports usage
    tokens_out: int | None = None
    _deadline: float = field(init=False)

    def __post_init__(self) -> None:
        self._deadline = time.monotonic() + self.deadline_seconds

    def remaining_seconds(self) -> float:
        return self._deadline - time.monotonic()

    def check_time(self) -> None:
        if self.remaining_seconds() <= 0:
            raise BudgetExceeded("deadline")

    def hop(self, count: int = 1) -> None:
        if self.hops + count > self.max_hops:
            raise BudgetExceeded("hops")
        self.hops += count

    def llm_call(self) -> None:
        self.check_time()
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded("llm_calls")
        if (self.tokens_in or 0) + (self.tokens_out or 0) >= self.max_tokens:
            raise BudgetExceeded("tokens")
        self.llm_calls += 1

    def tool_call(self) -> None:
        self.check_time()
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExceeded("tool_calls")
        self.tool_calls += 1

    def add_tokens(self, tokens_in: int | None, tokens_out: int | None) -> None:
        if tokens_in is not None:
            self.tokens_in = (self.tokens_in or 0) + tokens_in
        if tokens_out is not None:
            self.tokens_out = (self.tokens_out or 0) + tokens_out
