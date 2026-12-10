# REW reference impulse responses (task 2.1, Phase 2 gate)

`tests/integration/test_rew_reference.py` compares `clarivo-analyze` with REW on every
`<name>.wav` here that has a `<name>.json` beside it. The Phase 2 gate needs at least 5.

Rules (CLAUDE.md §5):

- Only IRs from Hiển's bench or rooms he authorises; **never customer data**.
- Keep files small (a mono 32-bit float IR of 2 s at 48 kHz is 384 kB); several MB needs Hiển's OK.
- Record the SHA-256 of each WAV in its JSON.
- Export the IR as mono; in a multichannel file only the first channel is compared.
- Every array in the JSON has one value per entry of `bands_hz`.

## `<name>.json`

Values copied from REW for the **same** WAV file (REW: File → Export → impulse response as WAV,
32-bit float; RT60 tab for the values). Use `null` where REW shows no value.

```json
{
  "wav_sha256": "…",
  "rew_version": "5.31",
  "rew_settings": "octave bands, … (as REW shows them)",
  "bands_hz": [125, 250, 500, 1000, 2000, 4000],
  "edt_s": [0.62, 0.58, 0.55, 0.54, 0.52, 0.47],
  "t30_s": [0.65, 0.60, 0.57, 0.55, 0.53, 0.49],
  "c50_db": [1.2, 2.0, 2.4, 2.9, 3.1, 3.8],
  "sti": 0.62
}
```

`sti` is optional (task 2.2). Take it from REW's STI for the same IR with **male** speech and
**no** background noise or level correction, and copy the exact REW STI settings into
`rew_settings` (which options REW offers is to verify, open question S7). Clarivo computes it
for male speech at 60 dBA without noise.

Tolerances (phase file, tasks 2.1 and 2.2): T30 and EDT ±5 %, C50 ±0.5 dB, STI ±0.02. A mismatch is analysed, never
fixed by widening the tolerance.
