# Vendored code

## Beads reverb (src/beads_reverb.h)

A one-header port of the reverb in Mutable Instruments Beads: `beads/dsp/fx/reverb.h`, `fx_engine.h`, `limiter.h` and stmlib's `cosine_oscillator.h`, from [pichenettes/eurorack](https://github.com/pichenettes/eurorack) and [pichenettes/stmlib](https://github.com/pichenettes/stmlib). Copyright 2014 Emilie Gillet, MIT licence; the notice is at the top of the file.

Kept from Beads: the Griesinger / Dattorro topology (four input allpass diffusers, then a loop of two allpasses and a delay on each side), the same delay lengths, the LFO smear on the loop, 16-bit storage of the 32768-word delay memory, the pre-reverb limiter, and the REVERB knob law (mix r² × 0.9, time 0.3 + 0.6 r³, hi-fi low-pass 0.6).

Changed for Friends: parameters are smoothed per sample (Beads interpolates them over each block), the templates are flattened, and a `wetOnly` flag lets Friends run it as a parallel send after ECHO.

## Everything else

The rest of `src/` is Friends' own code (MIT, see LICENSE). The oscillators, wavefolder, filters, VCA, envelopes, echo, function generators and sequencer are independent models written for Friends from published circuit descriptions, papers and the modules' manuals; no manufacturer's code or firmware is included. The sources behind each model are named in comments next to it in `src/Friends.cpp`.

## Fonts

`design/fonts/FiraSans-*.ttf`: Fira Sans, SIL Open Font License 1.1 (`design/fonts/OFL.txt`).
