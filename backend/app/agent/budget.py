"""One shared execution budget per run. Role switches and corrections never reset it."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

ROLE_CALL_CAPS = {"citybrain": 4, "cityops": 3, "citycycle": 5, "fixfirst": 3}


class BudgetExhausted(RuntimeError):
    def __init__(self, what: str):
        super().__init__(what)
        self.what = what


@dataclass
class Budget:
    deadline_s: float = 45.0
    max_model_calls: int = 12
    max_tool_calls: int = 10
    max_solves: int = 2
    max_tasks: int = 4
    max_corrections: int = 1
    role_caps: dict[str, int] = field(default_factory=lambda: dict(ROLE_CALL_CAPS))
    started: float = field(default_factory=time.monotonic)
    model_calls: int = 0
    tool_calls: int = 0
    solves: int = 0
    tasks: int = 0
    corrections: int = 0
    role_calls: dict[str, int] = field(default_factory=dict)
    role_ms: dict[str, int] = field(default_factory=dict)

    @classmethod
    def citizen(cls) -> Budget:
        return cls(deadline_s=10.0, max_model_calls=3, max_tool_calls=4, max_solves=0, max_tasks=2)

    def remaining_s(self) -> float:
        return self.deadline_s - (time.monotonic() - self.started)

    def check_time(self, needed_s: float = 0.0) -> None:
        if self.remaining_s() <= needed_s:
            raise BudgetExhausted("deadline")

    def use_model(self, role: str) -> None:
        self.check_time()
        if self.model_calls >= self.max_model_calls:
            raise BudgetExhausted("model_calls")
        if self.role_calls.get(role, 0) >= self.role_caps.get(role, 0):
            raise BudgetExhausted(f"{role}_calls")
        self.model_calls += 1
        self.role_calls[role] = self.role_calls.get(role, 0) + 1

    def use_tool(self) -> None:
        self.check_time()
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExhausted("tool_calls")
        self.tool_calls += 1

    def use_solve(self) -> None:
        if self.solves >= self.max_solves:
            raise BudgetExhausted("solves")
        self.solves += 1

    def use_task(self) -> None:
        if self.tasks >= self.max_tasks:
            raise BudgetExhausted("tasks")
        self.tasks += 1

    def use_correction(self) -> None:
        if self.corrections >= self.max_corrections:
            raise BudgetExhausted("corrections")
        self.corrections += 1

    def public(self) -> dict:
        return {
            "modelCalls": self.model_calls,
            "toolCalls": self.tool_calls,
            "solves": self.solves,
            "tasks": self.tasks,
            "corrections": self.corrections,
            "elapsedMs": int((time.monotonic() - self.started) * 1000),
            "limits": {
                "deadlineS": self.deadline_s,
                "modelCalls": self.max_model_calls,
                "toolCalls": self.max_tool_calls,
                "solves": self.max_solves,
                "tasks": self.max_tasks,
                "corrections": self.max_corrections,
            },
            "byRole": dict(self.role_calls),
        }
