"""Small ``Protocol`` interfaces the use cases depend on: AudioIO, DspController and others.

May import ``model``, ``dsp`` and ``domain``. Ports are synchronous, blocking and cancellable
(ADR-0016); data crosses them as value objects, never free-form dicts.
"""
