"""Composition root: the only place where concrete adapters are wired to use cases (ADR-0001).

Uses constructor injection only; no global state, singletons or service locators (CLAUDE.md §2).
Assembly functions are added here as use cases appear; ``cli`` and ``api`` start the engine
through them.
"""
