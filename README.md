<p align="center"><img src="brand/modconcepts-banner.svg" alt="ModConcepts" width="560"></p>

# Friends

Friends is a Eurorack-inspired paraphonic synth for the MPC, built with Akai's MPC Plugin SDK (MPC OS 3.10.1 or later). It is the second ModConcepts plugin, after [Mates](https://github.com/ModConcepts/Mates).

- **COSC**: two oscillators modelled on the CEM3340 at circuit level, each with a SHAPE knob that morphs sine, triangle, saw and square down to a narrow pulse. Cross-FM is linear, thru-zero or expo, and hard sync makes B follow A. A four-transistor wavefolder takes both, and a flip-flop square sub sits underneath.
- **FLTRVCA**: a four-channel mixer (A, B, FOLD, SUB) where each channel goes through the filter or past it. The filter is a circuit model of the Oberheim SEM state-variable (as in the Doepfer A-106-5) or of the Wasp's CMOS filter. After it comes a circuit model of the YuSynth discrete VCA, with two A-140-2 style ADSRs, one for the filter and one for the VCA.
- **ECHO**: a stereo delay inspired by the Make Noise Mimeophon. It has 8 zones, Rate, Repeats past infinite, Color, Halo, µRate, Hold, Flip and Ping-Pong, and runs free or locked to the MPC. Mutable Instruments Beads' reverb runs alongside it as a parallel send.
- **REPEATER**: prime rhythms inspired by Noise Engineering's Numeric Repetitor. A parent pattern spawns three child rhythms that interlock with it, and each part plays its own scale-quantised melody (Gamut-style). Overlapping parts make chords in key.
- **FG**: four function generators inspired by Make Noise Maths (rise, fall, LOG–EXP slope, cycle, retrig, MPC clock). Each FG has its own destination, plus a four-way routing matrix.
- **LFO-8** (was SIGNS): eight phase-shifted LFOs at one rate, free or locked to the tempo, each sent to any destination. SHAPE morphs them from sine to square, SPREAD sets how far apart they run, and RANDOM deals new destinations to the first 1–8 lanes.
- **MPE and aftertouch**: Press and Slide each play any destination. With MPE on, every note bends, presses and slides on its own; with it off, channel and poly aftertouch and CC74 play the same routes.
- **44 factory presets** in ten categories.

Friends is free and open source (MIT). It includes a port of the Beads reverb by Émilie Gillet (Mutable Instruments), used under the MIT licence. If it earns a place in your beats, you can support ModConcepts with a tip on **[Ko-fi](https://ko-fi.com/E2O82BZ5D8)**.

## Install

1. On the MPC, turn on **Enable Enhancements** and **External Plugin Support** under Preferences → Enhancements (Beta).
2. Download the newest `friends-<version>-mpc-sdk.zip` from the [Releases](https://github.com/ModConcepts/Friends/releases) page and unzip it.
3. Copy the folder `ModConcepts - VST - Friends` into a folder named `VST2 Plugins` at the top of a drive the MPC can run plugins from (its internal drive), then restart the MPC.

Friends appears under ModConcepts in the plugin list. Developers can also install it over Wi-Fi with **Install on MPC.command** (see [Onto the MPC](#onto-the-mpc)).

## The pages

The six function keys open COSC, FLTRVCA, ECHO, REPEATER, FG and LFO-8. Press COSC a second time for EXPRESSION, and REPEATER or FG a second time to reach its routing page. Orange lights round the knobs show where modulation is playing them right now. Every control can be touched on the screen. The Q-Link banks below are what the four knobs of the MPC Live III control, and the badge next to each knob on screen shows its bank (Q1–Q4).

| Page | Bank 1 | Bank 2 | Bank 3 | Bank 4 |
| --- | --- | --- | --- | --- |
| COSC | Octave A, Shape A, Tune A, FM B>A | Octave B, Shape B, Fine B, FM A>B | Fold Gain, Blend, Shape, Symmetry | |
| EXPRESSION | Press To, Press Amt, Slide To, Slide Amt | | | |
| FLTRVCA | Mix A, B, Fold, Sub | Cutoff, Res, Notch, Filter Depth | Filter ADSR | VCA ADSR |
| ECHO | Rate, Repeats, Colour, µRate | Halo, Level, Reverb, Mix | | |
| REPEATER | Parent, Child A, Child B, Child C | Scale, Length, Spread, Down/Up | Clock, Gate | |
| ROUTE RP | Out A–D destination | Out A–D depth | | |
| FG | FG1: Rise, Fall, Slope, Depth | FG2 | FG3 | FG4 |
| ROUTE FG | Route 1: FG1–FG4 | Route 2 | Route 3 | Route 4 |
| LFO-8 | Rate, Depth, Shape, Spread | Lane 1–4 destination | Lane 5–8 destination | |

<p align="center">
<img src="docs/screenshots/1_1_COSC.png" width="49%"> <img src="docs/screenshots/2_1_FLTRVCA.png" width="49%">
<img src="docs/screenshots/3_1_ECHO.png" width="49%"> <img src="docs/screenshots/4_1_REPEATER.png" width="49%">
<img src="docs/screenshots/5_1_FG.png" width="49%"> <img src="docs/screenshots/6_1_LFO-8.png" width="49%">
<img src="docs/screenshots/1_2_EXPRESSION.png" width="49%">
</p>

### COSC

There are two oscillators and a wavefolder. Each oscillator has a big octave switch and a SHAPE knob that runs sine → triangle → saw → square, and the last quarter of the knob narrows the pulse to about 5%. The scope draws the wave it is playing. **FM B>A** and **FM A>B** set the cross-FM amount, and the response is LIN, TZ (thru-zero: the core runs backwards through zero, for bell and metal tones) or EXP. **SYNC** resets B from A, so sweeping Tune B gives the classic sync sound.

The **wavefolder** is a model of four Lockhart transistor cells in series. **Blend** fades from A, through both at full, to B. **Shape** sets the knee from round to sharp, while **Gain** and **Symmetry** set how hard it folds and how evenly. **Drift** sets how far the two oscillators wander, as real 3340s do with temperature.

**PARA / MONO**: in PARA the first key you hold plays OSC A, the second OSC B and the third the SUB, so one hand plays three-note chords. In MONO everything follows the last key.

### FLTRVCA

**OSC MIX** has four faders. The FLT / BYPASS switch under each one sends that channel through the filter or around it, for example to keep a clean sub under a filtered sweep.

The filter module's face shows which **MODEL** is on. **SEM** (silver, the default) is clean in the passband: Res sets the damping and never self-oscillates, and Notch fades LP → notch → HP. **WASP** (yellow) is dirtier and more aggressive. Both offer LP or BP and key tracking at 0, 50 or 100%.

The two **ENVELOPES** are RC envelopes after the Doepfer A-140-2. ADSR 1 drives the filter (Filter Depth sets how far) and ADSR 2 drives the VCA. **Env Range** (Short / Med / Long) scales both, and the VCA can be set to Gate, Pluck or Drone.

### ECHO

ECHO is drawn as one wide stompbox. Its display spans the page and shows the repeats.

- **Rate** sets the time within the current **Zone** (8 zones, from flanger-short to many seconds).
- **Repeats** is the feedback, and it goes past infinite.
- **Colour** runs from dark tape to bright early digital.
- **Halo** smears the repeats into a cloud.
- **µRate** adds a slow wobble.
- **Level** sets the delay's level and **Mix** the dry/wet balance.
- **Reverb** is the Beads reverb, fed from the dry signal. It is independent of Level and Mix, so you can have reverb with no echo.

**HOLD** freezes the current loop, **FLIP** plays it backwards, **PING-PONG** bounces it left to right, and **SKEW** offsets the two sides. **SYNC** locks Rate to the MPC's tempo.

### REPEATER

The REPEATER is off until you switch it on, either with the switch at the top right of every page or with the footswitch on its page. It plays only while the MPC's transport runs, and the key you hold sets the root.

- **Parent** picks the lead pattern. Melody 01–16 are hand-written lead rhythms; Rhythm 01–16 are prime-number rhythms.
- **Child A, B and C** each make a second, third or fourth part from the parent. Classic uses the prime products. The Echo and Answer types repeat or reply to the lead, and the Weave types fill its gaps. Children interlock with the parent and with each other.
- **Length** (1–16) locks rhythm and melody into a loop. **Unlocked** lets the melodies keep rewriting themselves.
- **Scale**, **Spread** and **Down/Up** shape the melodies. **CLOCK** runs at /8, /4, x1 or x4 of the MPC's tempo. **GATE** sets how long each note holds, from a short blip (5% of a step) to four steps; 50% is the length 1.0 used.

The grid shows each part's triggers and notes.

On **ROUTE RP** (press REPEATER again), each of the four outputs picks a sequence (SEQ 1–4) and a destination. NOTE A, NOTE B and NOTE C play the oscillators and the sub, with a scale-aware interval (unison, 3rd, 4th, 5th, 6th or octave), so three outputs make paraphonic chords. Any other destination is modulation, scaled by that output's Depth.

### FG

There are four function generators, each drawn with its curve and a moving playhead.

- **Rise**, **Fall** and **Slope** (LOG to EXP) set the shape.
- **TO** picks the FG's destination and **Depth** sets how far it goes.
- **CYCLE** makes the FG loop, and **RETRIG** restarts it on every note.
- While it cycles, nine buttons lock it to the MPC: Free, /8, /4, /3, x1, x2, x3, x4, x8.

**ROUTE FG** (press FG again) adds four more destinations, each mixing FG1–FG4 with its own depth and a Sum, Or or Inv mode.

### EXPRESSION

Press COSC a second time. Both routes start Off, so nothing changes until you pick a destination. **PRESS** (aftertouch, or MPE pressure) and **SLIDE** (CC74, or MPE slide) each go to any destination with a bipolar amount, and the meters show what is coming in. With MPE on (MPE SETTINGS opens the MPC's MPE page for zone, channels and bend range), each note bends on its own and the strongest held note's pressure and the newest note's slide play the routes. With MPE off, channel and poly aftertouch and CC74 play the same routes, so it works with any keyboard. On the MPC's own pads pressure arrives, but pad slide doesn't yet reach VST plugins (an MPC limitation).

### MIDI OUT

The MPC doesn't pass on MIDI that a plugin sends, so Friends opens its own MIDI port, called **Friends**. **MIDI OUT** is on by default (switch on the EXPRESSION page). On the track you want to play (MIDI, CV or another plugin track), set the MIDI input to **Friends** and pick the channel from the table:

| From | Channel | MIDI |
| --- | --- | --- |
| REPEATER SEQ 1 / 2 / 3 / 4 | 1 / 2 / 3 / 4 | Notes while the REPEATER plays (GATE sets their length) |
| LFO-8 lanes 1–8 | 1 | CC 20–27 (64 = centre, the raw shape before DEPTH) |
| FG 1–4 | 1 | CC 28–31 |

Point a CV track at it to play your modular from the REPEATER. If Friends' own track takes MIDI from All, it hears its own port too; Friends ignores those echoes.

### LFO-8 (was SIGNS)

The LFO-8 page has eight lanes at one rate, running free or locked to the MPC. **SHAPE** morphs all eight from sine through triangle and saw to square. **SPREAD** sets how far round the cycle each lane sits from the one before: at 100% the lanes are an eighth of a cycle apart, at 0% they move together. The scope draws the lanes as they are, lane 1 in bold, and the moving line shows where each one is now. LANE and LANE AMT (touch only) set one lane's amount from the module. Each lane goes to any destination with its own amount. The dice **RANDOM** button deals new destinations to the first N lanes (choose 1–8) and leaves the rest as they are.

Destinations are listed in page order (COSC, FLTRVCA, ECHO, REPEATER, LFO-8), and the pop-up lists group them by page.

## Presets

Presets are named "Category: Name" so they sort into groups in the MPC's flat list. The Seq categories switch the REPEATER on, so they need the MPC's transport running.

| Category | Presets |
| --- | --- |
| Arp | TZ Bells, SEM Up, Fold Steps, Penta Glass, Weave Pair |
| Bass | Wasp, SEM Sub, Fold Growl, TZ Rubber |
| Bass Seq | SEM Pulse, Dub, Acid Wasp, Prime, Clean Sub |
| Lead | Fold, Echo Pluck, FG Wobble, Sync Scream |
| Lead Seq | Pattern Morph, Answer, Fold Line, Mono Canon, Sync Sweep |
| Pad | SEM Strings, Shape Choir, Wide Echo, FG Mix Morph, Verb Bloom |
| Pad Seq | Para Chords, Drift Chords, Minor Stack |
| Scape | Signs Drift, Notch Drone, Halo Field, Folding Sea |
| Perc | Karplus Zone, Rhythm Fold, TZ Metal, BP Clicks |
| FX | Riser Wash, Hold Glitch, Zone Laser, Beyond Loop |

The list also includes Init.

## Build

Akai's [MPC Plugin SDK](https://github.com/inmusic-software/mpc-plugin-builder-sdk) sits outside this repo. Set `MPC_SDK` to its folder; the default is `~/Documents/mpc-plugin-builder-sdk-main`. The skin needs Python 3 with Pillow (`pip3 install pillow`).

```sh
./build.sh            # the MPC plugin: build/ModConcepts - VST - Friends (arm32 and arm64)
./build.sh skin       # only the skin, then previews in build/previews/
./build.sh preview "Filter Model=1"   # previews at any setting (normalised values)
./build.sh test       # Akai's host simulator at block sizes 32, 128 and 512
./build.sh zip        # the release zip in dist/ (friends-<version>-mpc-sdk.zip, one folder, as the Open MPC catalog reads it)
```

`./build.sh` has to end with `0 errors`. In `./build.sh test`, the state round-trip check reports the display-only `View …` parameters (the sequencer grid, scopes and lights). Friends writes those itself while it plays, so they are expected not to come back from a saved chunk.

The sound is all in `src/Friends.cpp`, with the reverb in `src/beads_reverb.h`. The skin is drawn by `design/build_skin.py` into `skins/`, which the SDK copies into the plugin folder. It uses Fira Sans from `design/fonts` and the layout constants in `src/ui_layout.h`. Pictures that move, such as scopes, the sequencer grid and FG curves, are film strips that follow display-only parameters written by `Friends.cpp`.

Saved projects find a parameter by its position. Add new parameters just before `kView0`, and never rename or reorder the existing ones. The same applies to the destination list `kDestChoices`, because saved routes store its index.

## Onto the MPC

Copy `build/ModConcepts - VST - Friends` into `VST2 Plugins` on the MPC's internal drive and restart, or use **Install on MPC.command**. It runs the SDK's `mpc_remote.py` in developer mode over Wi-Fi. Set `MPC_IP` and `MPC_DRIVE` if yours differ from the defaults in the script.

## Versions

1.0.0 is the first public release, 1.1.0 adds MPE and aftertouch, LFO-8 SHAPE and SPREAD, MIDI OUT, and live rings. Comments marked 1.1 to 1.4.2 in the source name the development builds before 1.0.0; the 1.1.0 release changes say "1.1.0".

## Thanks

Friends stands on open work. The reverb is Émilie Gillet's Beads reverb (Mutable Instruments, MIT). The oscillator, filter, VCA, wavefolder and envelope models were written from published circuits and papers: the CEM3340 datasheet, the DAFx Wasp virtual-analog paper, Esqueda, Pöntynen, Parker and Bilbao on the Lockhart folder, and Yves Usson's YuSynth schematics. Details are in `VENDORED.md` and the comments in the source.

Friends is an independent project, not affiliated with or endorsed by Make Noise, Noise Engineering, Mutable Instruments, Oberheim, Doepfer, Electronic Dream Plant, YuSynth or Akai Professional / inMusic. Module names are used only to describe what inspired each section, and all trademarks belong to their owners.
