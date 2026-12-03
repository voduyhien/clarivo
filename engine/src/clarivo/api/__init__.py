"""WebSocket JSON-RPC server exposing the use cases to the UI.

Uses asyncio; each use case runs in a worker thread and pushes progress events back to the
event loop (ADR-0016). Binds to 127.0.0.1 by default; LAN mode is explicit and paired with a
code (CLAUDE.md §6). Never imports ``adapters`` (independence contract).
"""
