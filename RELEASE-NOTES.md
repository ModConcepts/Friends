## Friends 1.1.0

**New**
- **MPE and aftertouch.** A new EXPRESSION page (press COSC twice) sends PRESS and SLIDE to any destination with their own amounts. Both start Off, so aftertouch and MPE do nothing until you pick a destination. With MPE on, every note bends on its own (OSC A, OSC B and the sub each follow their own key), and pressure and slide come per note. With MPE off, channel and poly aftertouch and CC74 play the same routes. MPE SETTINGS opens the MPC's MPE page.
- **SIGNS is now LFO-8**, since its lanes can be any shape. **SHAPE** morphs the eight lanes from sine through triangle and saw to square. SPREAD sets how far apart they run (100% is the old eighth-of-a-cycle spacing). The scope now draws the real shape and spread, lane 1 in bold, with a line that shows where every lane is now. LFO-8 bank 1 is now Rate, Depth, Shape, Spread; LANE and LANE AMT stay on screen.
- **REPEATER GATE**: how long each note holds, from 5% of a step to four steps (Q3 bank on the REPEATER page). 50% is the old fixed length.
- **MIDI OUT** (EXPRESSION page, on by default): REPEATER SEQ 1–4 as notes on channels 1–4, LFO-8 lanes as CC 20–27 and FGs as CC 28–31, through a MIDI port called Friends. Set the MIDI input of a MIDI, CV or plugin track to Friends and pick the channel, so the REPEATER can drive your modular through the CV jacks.
- **Live rings.** An orange light round a knob shows where modulation (LFO-8, FG, REPEATER, PRESS, SLIDE) is playing it right now.
- **Browser tile and icon** for the MPC's Sounds browser and Track Edit.

Projects and presets from 1.0.x load as before; the new controls start at their defaults (SHAPE sine, SPREAD 100% and GATE 50%, so everything sounds as it did).

Built with MPC Plugin SDK 1.2.

**Install:** unzip, copy the `ModConcepts - VST - Friends` folder into `VST2 Plugins` at the top of the MPC's internal drive, and restart the MPC (Preferences → Enhancements: External Plugin Support on).

## Friends 1.0.1

**Look**
- ROUTE RP (REPEATER's second page), ROUTE FG (FG's second page) and SIGNS now use the same brushed-silver faceplates as REPEATER and FG, as in Mates 1.3.1. ROUTE RP was still the early mock-up art and is now drawn like the other pages.

Only the look has changed: sound, parameters, presets and saved projects are exactly as in 1.0.0.

**Install:** unzip, copy the `ModConcepts - VST - Friends` folder into `VST2 Plugins` at the top of the MPC's internal drive, and restart the MPC (Preferences → Enhancements: External Plugin Support on).

## Friends 1.0.0

The first public release of Friends, the second ModConcepts plugin for the MPC.

**What's in it**
- **COSC**: two CEM3340 oscillators modelled at circuit level, with SHAPE morphs, linear / thru-zero / expo cross-FM, hard sync, a Lockhart transistor wavefolder and a flip-flop sub. PARA plays three-note chords from your keys; MONO follows the last key.
- **FLTRVCA**: a four-channel mixer with per-channel filter bypass, SEM or Wasp filter models, a YuSynth discrete VCA and two A-140-2 style ADSRs.
- **ECHO**: a Mimeophon-inspired stereo delay with 8 zones, Hold, Flip, Ping-Pong and MPC sync, and the Beads reverb as a parallel send.
- **REPEATER**: prime and hand-written rhythms with three interlocking children, each playing its own in-key melody. Route them to NOTE A / B / C for paraphonic chords, or to any destination.
- **FG**: four Maths-style function generators with MPC clock lock and a routing matrix.
- **SIGNS**: eight phase-shifted sine LFOs with a RANDOM button for the first 1–8 lanes.
- **44 presets** in ten categories: Arp, Bass, Bass Seq, Lead, Lead Seq, Pad, Pad Seq, Scape, Perc, FX.

Tested on MPC Live III, MPC OS 3.10.1.

**Install:** unzip, copy the `ModConcepts - VST - Friends` folder into `VST2 Plugins` at the top of the MPC's internal drive, and restart the MPC (Preferences → Enhancements: External Plugin Support on).
