"""Clarivo engine: measurement, modelling and control for voice-lift systems.

The package follows Ports & Adapters (ADR-0001, CLAUDE.md §2). Dependency direction:
``bootstrap -> api | adapters -> application -> ports -> model -> dsp -> domain``.
``cli`` is a second entry point outside the layers.
"""

__version__ = "0.0.1"
