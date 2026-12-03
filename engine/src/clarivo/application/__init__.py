"""Use cases, workflow state and the SafetyGuard.

Depends on ``ports`` Protocols only, never on concrete adapters (ADR-0001). Every code path that
emits sound goes through SafetyGuard (CLAUDE.md §6). Use cases are synchronous and cancellable;
E-STOP uses a thread-safe ``SafetyGuard.trip()`` (ADR-0016). No asyncio here.
"""

from clarivo.application.safety import OutputCeilings, OutputPath, SafetyGuard

__all__ = ["OutputCeilings", "OutputPath", "SafetyGuard"]
