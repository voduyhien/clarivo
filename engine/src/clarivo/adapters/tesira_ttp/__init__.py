"""DspController adapter for Biamp Tesira over the Tesira Text Protocol (TTP).

Uses only commands listed in ``docs/spec/device-protocols.md``, kept in one command table.
Handles Telnet IAC negotiation itself; never uses ``telnetlib`` (review 0.1 C22). Keeps a
dedicated safety connection for the E-STOP mute of ``CL_Master`` (ADR-0016).
"""
