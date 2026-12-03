"""Command-line developer tools: a second entry point, outside the layers.

May import ``domain``, ``dsp``, ``model``, ``application`` and ``bootstrap``; never ``adapters`` or
``api`` directly. When adapters are needed it calls an assembly function in ``bootstrap``.
WAV reading/writing for analysis tools lives here (review 0.1 A4, import-linter contract).
"""
