"""Pure acoustic models: four-matrix system model, closed loop, margins, solver, noise model.

May import ``dsp`` and ``domain``. Matrix conventions (rows = destination, columns = source),
``L_z = G·H`` and ``T = D + S·(I - G·H)⁻¹·G·M`` follow ADR-0010; design targets follow ADR-0012.
"""
