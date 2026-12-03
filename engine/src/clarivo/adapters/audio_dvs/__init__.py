"""AudioIO adapter for Dante Virtual Soundcard through PortAudio (``sounddevice``).

The only engine package allowed to import ``sounddevice``, and only lazily inside the function
that needs it, so machines without PortAudio can run every other test (review 0.1 C21).
Checks the E-STOP flag on every audio block and outputs silence once tripped (ADR-0016).
"""
