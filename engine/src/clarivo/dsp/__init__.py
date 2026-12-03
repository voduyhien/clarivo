"""Pure, deterministic signal processing: sweeps, deconvolution, IR analysis, RT60, STI, filters.

May import ``domain`` only. Random generators take a ``seed``; the sample rate is always passed
explicitly as ``fs_hz`` (CLAUDE.md §4). Complex spectra follow the FFT conventions in CLAUDE.md §4.
"""
