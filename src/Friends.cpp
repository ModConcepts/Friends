// Friends.cpp - ModConcepts Friends, a Eurorack-inspired instrument for the MPC.
//
// SPDX-License-Identifier: MIT
// https://github.com/ModConcepts/Friends
//
// Signal path:
//   COSC     two CEM3340-style oscillators modelled at circuit level, each with a SHAPE
//            morph (sine > triangle > saw > square > narrow pulse), an octave switch,
//            linear / thru-zero / expo cross-FM and hard sync (B follows A); a
//            four-transistor Lockhart wavefolder fed from both; a flip-flop square sub.
//   FLTRVCA  a four-channel mixer (A, B, FOLD, SUB; each to the filter or past it), then
//            an Oberheim SEM / Doepfer A-106-5 style state-variable filter or a Wasp-style
//            CMOS filter, then a YuSynth discrete VCA. Two A-140-2 style ADSRs (filter, VCA).
//   ECHO     a stereo repeater after the behaviour of the Make Noise Mimeophon (8 zones,
//            Rate, Repeats past infinite, Color, Halo, uRate, Hold, Flip, Ping-Pong), with
//            Mutable Instruments Beads' reverb (src/beads_reverb.h) as a parallel send.
//            An independent model, not Make Noise code.
// Modulation:
//   REPEATER prime rhythms (after Noise Engineering's Numeric Repetitor) with three child
//            rhythms that interlock with the parent, each part playing its own scale-quantised
//            melody (Gamut-style). Outputs A-D go to NOTE A / B / C or any destination.
//   FG       four Maths-style function generators (rise, fall, slope, loop, MPC clock).
//   SIGNS    eight phase-shifted sines at one rate, each lane to any destination.
//
// Notes: in PARA the 1st held key plays OSC A, the 2nd OSC B, the 3rd the SUB; in MONO
// everything follows the last key. When a REPEATER output plays NOTE A/B/C and the
// REPEATER runs, the keys set the root the melodies play above.
//
// Saved projects find a parameter by its position: add new parameters just before kView0,
// never in the middle, and never rename or reorder the existing ones.

#include "mpc_plugin.h"
#include "dsp/math.h"
#include "dsp/smoother.h"
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <algorithm>
#include <vector>
#include <string>
#include "beads_reverb.h"
#include "dsp/mpe.h"
#include "midi_port.h"

namespace {

constexpr float kPi = 3.14159265358979f;
constexpr float kTwoPi = 6.28318530717959f;

inline float clampf(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }
inline float lerpf(float a, float b, float t) { return a + (b - a) * t; }
inline float semis(float s) { return std::exp2(s * (1.0f / 12.0f)); }

// Fast sine for phase in [0,1).
inline float fsin(float ph)
{
    float x = ph * kTwoPi;
    if (x > kPi) x -= kTwoPi;
    float y = 1.27323954f * x - 0.405284735f * x * std::fabs(x);
    return 0.225f * (y * std::fabs(y) - y) + y;
}

// 1.1.0 SIGNS shape: sine > triangle > saw > square (0..1), each crossing zero upwards at phase 0,
// so the morph never cancels and the lanes stay lined up with the picture.
inline float signWave(float ph, float sh)
{
    const float si = fsin(ph);
    const float tr = ph < 0.25f ? 4.0f * ph : (ph < 0.75f ? 2.0f - 4.0f * ph : 4.0f * ph - 4.0f);
    float sw = ph + 0.5f; sw -= std::floor(sw); sw = 2.0f * sw - 1.0f;
    const float sq = ph < 0.5f ? 1.0f : -1.0f;
    if (sh < 1.0f / 3.0f) return lerpf(si, tr, sh * 3.0f);
    if (sh < 2.0f / 3.0f) return lerpf(tr, sw, sh * 3.0f - 1.0f);
    return lerpf(sw, sq, std::min(1.0f, sh * 3.0f - 2.0f));
}

inline float polyBlep(float t, float dt)
{
    if (t < dt) { t /= dt; return t + t - t * t - 1.0f; }
    if (t > 1.0f - dt) { t = (t - 1.0f) / dt; return t * t + t + t + 1.0f; }
    return 0.0f;
}

inline float softclip(float x) { return x / (1.0f + std::fabs(x)); }
// Output stage: clean up to 0.8, then a soft knee into 1.0 (1.1.9; the old x/(1+|x|) bent every level)
inline float outClip(float x)
{
    const float a = std::fabs(x);
    if (a <= 0.8f) return x;
    const float t = (a - 0.8f) / 0.2f, y = 0.8f + 0.2f * (t / (1.0f + t));
    return x < 0.0f ? -y : y;
}
inline float tanhApprox(float x)
{
    if (x > 3.0f) return 1.0f;
    if (x < -3.0f) return -1.0f;
    const float x2 = x * x;
    return x * (27.0f + x2) / (27.0f + 9.0f * x2);
}

struct Rng
{
    uint32_t s = 0x1234567u;
    uint32_t next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
    float uni() { return (float)(next() >> 8) * (1.0f / 16777216.0f); }
    float bi() { return uni() * 2.0f - 1.0f; }
};

struct Biquad
{
    float b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0, z1 = 0, z2 = 0;
    void lowpass(float fc, float fs, float q)
    {
        const float w = kTwoPi * fc / fs, c = std::cos(w), s = std::sin(w), alpha = s / (2.0f * q);
        const float a0 = 1.0f + alpha;
        b0 = (1.0f - c) * 0.5f / a0; b1 = (1.0f - c) / a0; b2 = b0; a1 = -2.0f * c / a0; a2 = (1.0f - alpha) / a0;
    }
    float process(float x)
    {
        const float y = b0 * x + z1;
        z1 = b1 * x - a1 * y + z2;
        z2 = b2 * x - a2 * y;
        return y;
    }
    void reset() { z1 = z2 = 0; }
};

// ---------------------------------------------------------------------------
// Tables
// ---------------------------------------------------------------------------

const std::vector<std::string> kWaves = {"Sin", "Tri", "Saw", "Sqr"};

enum Dest
{
    D_OFF, D_PITCH_A, D_PITCH_B, D_TUNE_A, D_TUNE_B, D_FOLD_A, D_FOLD_B, D_FM_BA, D_FM_AB,
    D_MIX_A, D_MIX_B, D_MIX_FOLD, D_MIX_SUB, D_FOLD_GAIN, D_SYMMETRY,
    D_CUTOFF, D_RES, D_NOTCH, D_FLT_MIX,
    D_ECHO_RATE, D_REPEATS, D_COLOR, D_ECHO_MIX, D_URATE, D_HALO,
    D_SIGNS_RATE, D_SIGNS_DEPTH, D_SPREAD, D_DOWNUP, D_LEVEL,
    // 1.1.6
    D_FINE_B, D_FLT_DEPTH, D_VCA_DEPTH, D_FLT_ATK, D_FLT_DEC, D_FLT_SUS, D_FLT_REL,
    D_VCA_ATK, D_VCA_DEC, D_VCA_SUS, D_VCA_REL,
    // 1.1.9
    D_KEY_TRACK,
    // 1.2.0
    D_SHAPE_A, D_SHAPE_B,
    // 1.3.1 REPEATER's rhythm section
    D_PATTERN, D_CHILD1, D_CHILD2, D_REP_CLOCK,
    // 1.3.3 ECHO's Beads reverb (replaces Level on the page and in the lists)
    D_REVERB,
    D_COUNT
};
const std::vector<std::string> kDestNames = {
    "Off", "Pitch A", "Pitch B", "Tune A", "Tune B", "Fold Blend", "Fold Shape", "FM B>A", "FM A>B",
    "Mix A", "Mix B", "Mix Fold", "Mix Sub", "Fold Gain", "Symmetry",
    "Cutoff", "Res", "Notch", "Flt Mix",
    "Echo Rate", "Repeats", "Color", "Echo Mix", "uRate", "Halo",
    "LFO Rate", "LFO Depth", "Spread", "Down/Up", "Level",
    "Fine B", "Filter Depth", "VCA Depth", "Flt Attack", "Flt Decay", "Flt Sustain", "Flt Release",
    "VCA Attack", "VCA Decay", "VCA Sustain", "VCA Release", "Key Track", "Shape A", "Shape B",
    "Pattern", "Child 1", "Child 2", "Rep Clock", "Reverb"};

// The destinations offered in the ROUTE / SIGNS / REPEATER lists. The filter is always fully wet
// since 1.1.1, so Flt Mix is left out; the Dest enum keeps it so nothing else moves.
// 1.2.7: listed in the order the controls appear on the pages; 1.3.1: COSC, FLTRVCA, ECHO, REPEATER, SIGNS
// (the page order), with REPEATER's rhythm controls added.
// Flt Mix (fixed since 1.1.1) and VCA Depth (fixed at full since 1.2.7) are left out.
const std::vector<int> kDestChoices = {
    D_OFF,
    D_PITCH_A, D_TUNE_A, D_SHAPE_A, D_FM_BA,
    D_PITCH_B, D_TUNE_B, D_SHAPE_B, D_FINE_B, D_FM_AB,
    D_FOLD_A, D_FOLD_B, D_FOLD_GAIN, D_SYMMETRY,
    D_MIX_A, D_MIX_B, D_MIX_FOLD, D_MIX_SUB,
    D_CUTOFF, D_RES, D_NOTCH, D_FLT_DEPTH, D_KEY_TRACK,
    D_FLT_ATK, D_FLT_DEC, D_FLT_SUS, D_FLT_REL,
    D_VCA_ATK, D_VCA_DEC, D_VCA_SUS, D_VCA_REL,
    D_ECHO_RATE, D_REPEATS, D_COLOR, D_ECHO_MIX, D_URATE, D_HALO, D_REVERB,
    D_PATTERN, D_CHILD1, D_CHILD2, D_REP_CLOCK, D_SPREAD, D_DOWNUP,
    D_SIGNS_RATE, D_SIGNS_DEPTH};
static_assert(D_COUNT == 49, "update kDestChoices when adding a destination");

int destOf(int choice) { return choice >= 0 && choice < (int)kDestChoices.size() ? kDestChoices[(size_t)choice] : D_OFF; }

float choiceOf(int dest)
{
    for (size_t i = 0; i < kDestChoices.size(); ++i) if (kDestChoices[i] == dest) return (float)i;
    return 0.0f;
}

std::vector<std::string> destChoiceNames()
{
    std::vector<std::string> v;
    for (int d : kDestChoices) v.push_back(kDestNames[(size_t)d]);
    return v;
}

std::vector<std::string> outDestNames()
{
    std::vector<std::string> v = {"Off", "Note A", "Note B", "Note C"};
    for (size_t i = 1; i < kDestChoices.size(); ++i) v.push_back(kDestNames[(size_t)kDestChoices[i]]);
    return v;
}

// 32 prime rhythms in the Numeric Repetitor's spirit: 16 steps, a beat on step 1, never two
// beats in a row, fewer than 8 beats; ordered by numeric value (bit 0 = step 1), bank A first.
const uint16_t kPrimes[32] = {
    0x0421, 0x08a9, 0x0a49, 0x0a51, 0x1111, 0x1245, 0x1249, 0x1415, 0x1441, 0x1449, 0x1451, 0x1489,
    0x1491, 0x1555, 0x2241, 0x2449, 0x2509, 0x2525, 0x2541, 0x2929, 0x2a95, 0x4149, 0x4489, 0x4891,
    0x4a25, 0x4a95, 0x5125, 0x5129, 0x5145, 0x5289, 0x54a5, 0x5511};

// The three products: (prime AND mask) x factor, wrapped circularly into 16 steps.
const uint16_t kProdMask[4] = {0xFFFF, 0xFFFF, 0x0F0F, 0xF003};
const uint32_t kProdFactor[4] = {1, 3, 5, 7};

// 1.2.7+: the Pattern dial's left half (1-16) holds melodic phrases, written as a lead line's rhythm
// (bit 0 = step 1). Few start on step 1: melodies lean on pickups, syncopation and rests at phrase
// ends. The other three sequences are derived from the lead so the parts answer and harmonise it:
// Seq 2 answers in the lead's gaps, Seq 3 doubles the lead on strong steps (chords), Seq 4 is a pedal.
const uint16_t kMelodic[16] = {
    0x5454, 0x2449, 0x2948, 0x4d4d, 0xa8aa, 0x9191, 0x4c4c, 0x1555, 0x4d50, 0x2929, 0x9696, 0x4141, 0x4924, 0x94a5, 0x5858, 0x5d5d};
const uint16_t kPedal[4] = {0x0101, 0x1041, 0x1001, 0x1101};
inline uint16_t rot16(uint16_t v, int n) { n &= 15; return (uint16_t)((v << n) | (v >> ((16 - n) & 15))); }
inline uint16_t melodicPart(int idx, int o)
{
    const uint16_t lead = kMelodic[idx & 15];
    switch (o)
    {
        case 0: return lead;
        case 1: { const uint16_t gaps = (uint16_t)~lead & (uint16_t)~rot16(lead, 1);   // rests not right after a note
                  return gaps & 0x5555 ? (uint16_t)(gaps & 0x5555) : gaps; }           // on the 8ths: a call-and-response line
        case 2: { const uint16_t masks[3] = {0x1111, 0x5555, 0x2222};          // the lead's strongest steps
                  for (uint16_t m : masks) if (lead & m) return (uint16_t)(lead & m);
                  return lead; }
        default: return kPedal[idx & 3];
    }
}

inline uint16_t product(uint16_t prime, int o)
{
    uint32_t p = (uint32_t)(prime & kProdMask[o]) * kProdFactor[o];
    uint16_t r = 0;
    while (p) { r |= (uint16_t)(p & 0xFFFF); p >>= 16; }
    return r;
}

// 1.4.1: CHILD A / B / C spawn a companion rhythm for Seq 2 / 3 / 4 from the parent's lead line.
// 0 keeps the classic part (answer, chord doubles, pedal / the x3 x5 x7 products). The others are
// built from the lead and only use steps the lead (and the earlier children) leave free, so a
// pair always interlocks: denser, but the parts never trample each other. Echoes replay the
// lead's own notes later (a canon); Answer, Pickups and the Weaves bring their own notes.
const char* const kChildNames[16] = {"Classic", "Echo +1", "Echo +2", "Echo +3", "Echo Beat", "Echo 1.5",
                                     "Answer", "Pickups", "Weave 1", "Weave 2", "Weave 3", "Weave 4",
                                     "Weave 5", "Weave 6", "Weave 7", "Weave 8"};
inline int childEcho(int n) { static const int k[16] = {0, 1, 2, 3, 4, 6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}; return k[n & 15]; }
inline uint16_t childSpawn(uint16_t lead, int n, uint16_t used, int idx)
{
    const uint16_t freeS = (uint16_t)~used;
    uint16_t r = 0;
    if (childEcho(n)) r = rot16(lead, childEcho(n)) & freeS;
    else if (n == 6) { r = freeS & 0x5555 & (uint16_t)~rot16(lead, 1); if (!r) r = freeS & 0x5555; }   // answers on the 8ths
    else if (n == 7) r = rot16(lead, 15) & freeS;                                                      // a step before each lead note
    else
    {
        // weave: another phrase of the set, threaded through the free steps
        const int other = (idx + 3 + (n - 8) * 5) & 15;
        r = kMelodic[other == (idx & 15) ? (other + 1) & 15 : other] & freeS;
    }
    if (__builtin_popcount(r) < 2) r |= freeS & 0x1111 & (uint16_t)~rot16(lead, 15);   // never let a child go silent
    return r;
}

const std::vector<std::string> kScaleNames = {"Octave", "Major", "Minor", "Penta", "Blues", "Dorian", "Chrom"};
const uint16_t kScaleMask[7] = {
    0b000000000001, 0b101010110101, 0b010110101101, 0b001010010101, 0b010011101001, 0b011010101101, 0b111111111111};

// Mimeophon zone ranges (seconds), nested and overlapping.
const float kZoneLo[8] = {0.0013f, 0.0204f, 0.0816f, 0.1633f, 0.3265f, 0.6531f, 1.306f, 2.612f};
const float kZoneHi[8] = {0.0204f, 0.0816f, 0.3265f, 0.6531f, 1.306f, 2.612f, 5.225f, 41.796f};
constexpr float kMaxDelaySec = 42.5f;

const std::vector<std::string> kClockDivNames = {"/8", "/6", "/4", "/3", "/2", "x1", "x2", "x3", "x4"};
const float kClockDivMul[9] = {1.0f / 8, 1.0f / 6, 1.0f / 4, 1.0f / 3, 1.0f / 2, 1, 2, 3, 4};

// 1.2.9: FG CLOCK is Mates' nine buttons. Free, then /8 /4 /3 (one cycle every 8, 4 or 3 beats)
// and x1 x2 x3 x4 x8 (that many cycles a beat). Only a looping generator follows it.
const std::vector<std::string> kFgClockNames = {"Free", "/8", "/4", "/3", "x1", "x2", "x3", "x4", "x8"};
const float kFgClockRatio[9] = {0.0f, 1.0f / 8, 1.0f / 4, 1.0f / 3, 1, 2, 3, 4, 8};   // cycles per beat
inline float fgClockRatio(int i) { return kFgClockRatio[i < 0 ? 0 : (i > 8 ? 8 : i)]; }

std::string num(const char* a, int n, const char* b = "") { return std::string(a) + std::to_string(n) + b; }

} // namespace

// ===========================================================================

class Friends : public mpc::Plugin
{
public:
    enum Params
    {
        kOctA, kTuneA, kFoldA, kFmBA, kOctB, kTuneB, kFoldB, kFmAB, kWaveAFold, kWaveBFold, kFmMode,
        kMixA, kMixB, kMixFold, kMixSub, kWaveAMix, kWaveBMix, kSubSrc, kSubOct,
        kFoldGain, kSymmetry, kAttack, kDecay, kVcaMode, kPlayMode, kDrift,
        kCutoff, kRes, kNotch, kFltMix, kFltMode, kKeyTrack, kFltOn,
        kEchoRate, kRepeats, kColor, kEchoMix, kURate, kHalo, kZone,
        kSkew, kPingPong, kHold, kFlip, kEchoSync, kEchoOn,
        kSignRate, kSignDepth, kSignSync,
        kLaneDest0, kLaneAmt0 = kLaneDest0 + 8,
        kFg0 = kLaneAmt0 + 8,
        kParent = kFg0 + 20, kChild1, kChild2, kRepClock, kScale, kLength, kSpread, kDownUp, kRepSync, kFreeBpm,
        kRoute0,
        kOut0 = kRoute0 + 24,
        kLevel = kOut0 + 20,
        kFltAtk, kFltDec, kFltSR, kFltEnvAmt,     // FLTR envelope, pre-routed to the cutoff
        kLaneSel, kLaneAmtSel,                    // SIGNS: the selected lane and its amount (MPC skin)
        kSyncA, kFmModeB, kFineB, kVcaDepth,      // 1.1.4 COSC modules: hard sync, per-osc FM response, fine, VCA depth
        kFltSus, kFltRel, kSustain, kRelease,     // 1.1.6 two full ADSRs (filter, VCA)
        kSignsRandom,                             // 1.1.6 SIGNS: momentary, deals the 8 lanes random destinations
        kShapeA, kShapeB, kRepOn,                 // 1.2.0 Kobol-style shape + PWM per osc; REPEATER on/off
        kEnvRange,                                // 1.2.2 A-140-2 style time range (both ADSRs)
        kFgRetrig0,                               // 1.2.9 FG1-FG4 Retrig (a looping FG restarts on each note)
        kFltModel = kFgRetrig0 + 4,               // 1.3.0 filter circuit: Wasp or SEM (same controls)
        kReverb,                                  // 1.3.3 Beads reverb amount (ECHO page, in place of Level)
        kSyncB,                                   // 1.3.7 hard sync A -> B (B follows A; Fine B becomes a 0..+24 st sweep)
        kSignsRandN,                              // 1.3.7 SIGNS RANDOM deals only the first N lanes (1-8)
        kFltRoute0,                               // 1.4.1 OSC MIX A / B / Fold / Sub: through the filter (on) or straight to the VCA
        kEchoLevel = kFltRoute0 + 4,              // 1.4.1 ECHO LEVEL: the delay's own level (Mix sets dry/wet for delay + reverb)
        kChild3,                                  // 1.4.1 REPEATER Child C (Seq 4)
        kSignShape, kSignSpread,                  // 1.1.0 SIGNS: one shape for the 8 lanes (sine > tri > saw > square), lane phase spread
        kPressDest, kPressAmt, kSlideDest, kSlideAmt, kRepGate, kMidiOut,   // 1.1.0 expression: pressure (MPE press / aftertouch) and slide (MPE slide / CC74)
        kView0,                                   // display-only values the MPC skin draws
        kViewCell0 = kView0,                      // 4 x 16 REPEATER cells
        kViewRepPos = kViewCell0 + 64,
        kViewFgPh0, kViewFgShape0 = kViewFgPh0 + 4,   // 1.2.9 the playhead along the drawn cycle (was the level)
        kViewFold = kViewFgShape0 + 4,
        kViewFlt0,                                // FLTR response bars
        kViewShapeA = kViewFlt0 + 32, kViewShapeB,   // 1.2.0 COSC scopes follow SHAPE
        kViewEnv1, kViewEnv2,                     // 1.2.2 envelope LEDs
        kViewFgLed0, kViewFgLedEnd = kViewFgLed0 + 4,   // 1.2.9 FG EOR / EOC lights
        kViewSignWave = kViewFgLedEnd, kViewSignPos,      // 1.1.0 SIGNS scope: shape x spread picture, and where "now" is
        kViewMpe, kViewPress, kViewSlide,                 // 1.1.0 MPE lamp, press and slide meters
        kViewRing0,                                       // 1.1.0 live rings: one per modulation destination (D_COUNT)
        kNumParams = kViewRing0 + D_COUNT
    };
    // which parameter each modulation destination moves (-1: none of its own)
    static constexpr int kDestMap[D_COUNT] = {-1, -1, -1, kTuneA, kTuneB, kFoldA, kFoldB, kFmBA, kFmAB,
                                             kMixA, kMixB, kMixFold, kMixSub, kFoldGain, kSymmetry,
                                             kCutoff, kRes, kNotch, kFltMix,
                                             kEchoRate, kRepeats, kColor, kEchoMix, kURate, kHalo,
                                             kSignRate, kSignDepth, kSpread, kDownUp, kLevel,
                                             kFineB, kFltEnvAmt, kVcaDepth, kFltAtk, kFltDec, kFltSus, kFltRel,
                                             kAttack, kDecay, kSustain, kRelease, kKeyTrack, kShapeA, kShapeB,
                                             kParent, kChild1, kChild2, kRepClock, kReverb};

    static mpc::PluginInfo makeInfo()
    {
        mpc::PluginInfo i;
        i.name = "Friends";
        i.vendor = "ModConcepts";
        i.uniqueId = MPC_FOURCC('F', 'r', 'n', 'D');
        i.version = 1100;
        i.isInstrument = true;
        i.numInputs = 0;
        i.numOutputs = 2;
        return i;
    }

    Friends() : mpc::Plugin(makeInfo())
    {
        using namespace mpc;
        // ---- COSC page 1
        addParam(intParam  ("octa",   "Octave A", -2, 2, 0));
        addParam(floatParam("tunea",  "Tune A", -7.0f, 7.0f, 0.0f, "st", 2));
        addParam(floatParam("folda",  "Fold Blend", 0.0f, 100.0f, 50.0f, "%", 0));    // 1.2.1: A <-> B into the folder
        addParam(floatParam("fmba",   "FM B>A", 0.0f, 100.0f, 0.0f, "%", 0));     // 1.2.5: plain attenuator
        addParam(intParam  ("octb",   "Octave B", -2, 2, 0));
        addParam(floatParam("tuneb",  "Tune B", -7.0f, 7.0f, 0.0f, "st", 2));
        addParam(floatParam("foldb",  "Fold Shape", 0.0f, 100.0f, 50.0f, "%", 0));    // 1.2.1: fold knee, round .. sharp
        addParam(floatParam("fmab",   "FM A>B", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(choiceParam("wafold", "A>Fold Wave", kWaves, 2));
        addParam(choiceParam("wbfold", "B>Fold Wave", kWaves, 1));
        addParam(choiceParam("fmmode", "FM Mode", {"Linear", "Thru-Zero", "Expo"}, 0));   // 1.2.6: TZ in the middle so saved Lin/Expo keep their values
        // ---- COSC page 2
        addParam(floatParam("mixa",   "Mix A", 0.0f, 100.0f, 50.0f, "%", 0));
        addParam(floatParam("mixb",   "Mix B", 0.0f, 100.0f, 30.0f, "%", 0));
        addParam(floatParam("mixfold","Mix Fold", 0.0f, 100.0f, 50.0f, "%", 0));
        addParam(floatParam("mixsub", "Mix Sub", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(choiceParam("wamix", "A>Mix Wave", kWaves, 2));
        addParam(choiceParam("wbmix", "B>Mix Wave", kWaves, 3));
        addParam(choiceParam("subsrc", "Sub Source", {"Osc A", "Osc B"}, 0));
        addParam(choiceParam("suboct", "Sub Octave", {"-1", "-2"}, 0));
        addParam(floatParam("fgain",  "Fold Gain", 1.0f, 8.0f, 2.0f, "x", 1));
        addParam(floatParam("fsym",   "Symmetry", -100.0f, 100.0f, 0.0f, "%", 0));
        addParam(logParam  ("atk",    "Attack", 1.0f, 5000.0f, 1.0f, "ms", 0));
        addParam(logParam  ("dec",    "Decay", 5.0f, 8000.0f, 400.0f, "ms", 0));
        addParam(choiceParam("vca",   "VCA", {"Gate", "Pluck", "Drone"}, 0));
        addParam(choiceParam("play",  "Play Mode", {"Para", "Mono"}, 0));
        addParam(floatParam("drift",  "Drift", 0.0f, 100.0f, 10.0f, "%", 0));
        // ---- FLTR
        addParam(logParam  ("cutoff", "Cutoff", 20.0f, 20000.0f, 2500.0f, "Hz", 0));
        addParam(floatParam("res",    "Res", 0.0f, 100.0f, 20.0f, "%", 0));
        addParam(floatParam("notch",  "Notch", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(floatParam("fltmix", "Flt Mix", 0.0f, 100.0f, 100.0f, "%", 0));
        addParam(choiceParam("fltmode","Flt Mode", {"LP", "BP"}, 0));
        addParam(choiceParam("keytrk", "Key Track", {"0%", "50%", "100%"}, 1));   // 1.2.7: back to three steps (touch buttons)
        addParam(boolParam ("flton",  "Filter On", true));
        // ---- ECHO
        addParam(floatParam("erate",  "Echo Rate", 0.0f, 100.0f, 52.0f, "%", 0));
        addParam(floatParam("repeats","Repeats", 0.0f, 100.0f, 45.0f, "%", 0));
        addParam(floatParam("color",  "Color", 0.0f, 100.0f, 75.0f, "%", 0));
        addParam(floatParam("emix",   "Echo Mix", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(floatParam("urate",  "uRate", -100.0f, 100.0f, 0.0f, "%", 0));
        addParam(floatParam("halo",   "Halo", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(intParam  ("zone",   "Zone", 0, 7, 3));
        addParam(boolParam ("skew",   "Skew", false));
        addParam(boolParam ("pingpong","Ping-Pong", false));
        addParam(boolParam ("hold",   "Hold", false));
        addParam(boolParam ("flip",   "Flip", false));
        addParam(choiceParam("esync", "Echo Sync", {"Free", "MPC"}, 0));
        addParam(boolParam ("echoon", "Echo On", true));
        // ---- SIGNS
        addParam(logParam  ("srate",  "LFO Rate", 0.01f, 20.0f, 0.5f, "Hz", 2));
        addParam(floatParam("sdepth", "LFO Depth", 0.0f, 100.0f, 50.0f, "%", 0));
        addParam(choiceParam("ssync", "LFO Sync", {"Free", "MPC"}, 0));
        for (int l = 1; l <= 8; ++l) addParam(choiceParam(keep(num("ldest", l)), keep(num("Lane ", l, " Dest")), destChoiceNames(), 0));
        for (int l = 1; l <= 8; ++l) addParam(floatParam(keep(num("lamt", l)), keep(num("Lane ", l, " Amt")), -100.0f, 100.0f, 100.0f, "%", 0));
        // ---- FG
        for (int g = 1; g <= 4; ++g)
        {
            addParam(logParam  (keep(num("fgrise", g)), keep(num("FG", g, " Rise")), 1.0f, 8000.0f, 1.0f, "ms", 0));   // 1.3.9: Rise defaults to its minimum (user)
            addParam(logParam  (keep(num("fgfall", g)), keep(num("FG", g, " Fall")), 1.0f, 8000.0f, 500.0f, "ms", 0));
            addParam(floatParam(keep(num("fgslope", g)), keep(num("FG", g, " Slope")), -100.0f, 100.0f, 0.0f, "%", 0));
            addParam(choiceParam(keep(num("fgclock", g)), keep(num("FG", g, " Clock")), kFgClockNames, 0));
            addParam(boolParam (keep(num("fgloop", g)), keep(num("FG", g, " Loop")), false));
        }
        // ---- REPEATER
        addParam(intParam  ("parent", "Parent", 1, 32, 1));
        addParam(intParam  ("child1", "Child 1", 0, 15, 0));
        addParam(intParam  ("child2", "Child 2", 0, 15, 0));
        addParam(choiceParam("rclock","Rep Clock", kClockDivNames, 5));
        addParam(choiceParam("scale", "Scale", kScaleNames, 2));
        addParam(intParam  ("length", "Length", 1, 17, 16));
        addParam(floatParam("spread", "Spread", 0.0f, 3.0f, 1.0f, "oct", 2));
        addParam(floatParam("downup", "Down/Up", -100.0f, 100.0f, 0.0f, "%", 0));
        addParam(choiceParam("rsync", "Rep Sync", {"MPC", "Free"}, 0));
        addParam(floatParam("freebpm","Free BPM", 40.0f, 240.0f, 120.0f, "bpm", 0));
        // ---- ROUTE FG
        for (int s = 1; s <= 4; ++s)
        {
            // 1.3.9 (user): FG 1-4 default to the OSC MIX levels A, B, Fold and Sub (depth 0, so silent until turned up)
            static const int kFgDefDest[4] = {D_MIX_A, D_MIX_B, D_MIX_FOLD, D_MIX_SUB};
            addParam(choiceParam(keep(num("rdest", s)), keep(num("Route ", s, " Dest")), destChoiceNames(), (int)choiceOf(kFgDefDest[s - 1])));
            addParam(choiceParam(keep(num("rmode", s)), keep(num("Route ", s, " Mode")), {"Sum", "Or", "Inv"}, 0));
            for (int g = 1; g <= 4; ++g)
                addParam(floatParam(keep(num("r", s) + num("fg", g)), keep(num("R", s) + num(" FG", g)), -100.0f, 100.0f, 0.0f, "%", 0));
        }
        // ---- ROUTE REPEATER outputs A-D
        const char* L[4] = {"A", "B", "C", "D"};
        for (int o = 0; o < 4; ++o)
        {
            const std::string n = L[o];
            // Default: Seq 1 plays OSC A, Seq 2 OSC B, Seq 3 the SUB (NOTE C); Output D is unassigned.
            addParam(choiceParam(keep("osrc" + n), keep("Out " + n + " Src"), {"Seq 1", "Seq 2", "Seq 3", "Seq 4"}, o));
            addParam(choiceParam(keep("odest" + n), keep("Out " + n + " Dest"), outDestNames(), o < 3 ? o + 1 : 0));
            addParam(floatParam(keep("odepth" + n), keep("Out " + n + " Depth"), -100.0f, 100.0f, 50.0f, "%", 0));
            addParam(choiceParam(keep("oshape" + n), keep("Out " + n + " Shape"), {"Stepped", "Smooth"}, 0));
            addParam(choiceParam(keep("oint" + n), keep("Out " + n + " Interval"), {"Unison", "3rd", "4th", "5th", "6th", "Oct"}, 0));
        }
        addParam(floatParam("level", "Level", -40.0f, 6.0f, -6.0f, "dB", 1));
        // ---- FLTR envelope (1.1): Attack, Decay, Sustain/Release on one knob, Depth into Cutoff
        addParam(logParam  ("fatk",   "Flt Attack", 1.0f, 5000.0f, 1.0f, "ms", 0));
        addParam(logParam  ("fdec",   "Flt Decay", 5.0f, 8000.0f, 300.0f, "ms", 0));
        addParam(floatParam("fsr",    "Flt Sus/Rel", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(floatParam("fenv",   "Flt Env Depth", -100.0f, 100.0f, 25.0f, "%", 0));
        // ---- SIGNS lane select (the MPC skin's LANE and LANE AMT knobs)
        addParam(intParam  ("lanesel", "Lane", 1, 8, 1));
        addParam(floatParam("laneamt", "Lane Amt", -100.0f, 100.0f, 100.0f, "%", 0));
        // ---- 1.1.4: COSC as three modules (OSC A, OSC B, Wavefolder) and Mix + AD/VCA
        addParam(boolParam ("synca",  "Sync A", false));
        addParam(choiceParam("fmmodeb","FM Mode B", {"Linear", "Thru-Zero", "Expo"}, 0));
        addParam(floatParam("fineb",  "Fine B", -50.0f, 50.0f, 0.0f, "", 0));     // unit drawn by formatValue (ct, or st when synced)
        addParam(floatParam("vcadep", "VCA Depth", 0.0f, 100.0f, 100.0f, "%", 0));
        // ---- 1.1.6: FLTRVCA page, two ADSRs; SIGNS random
        addParam(floatParam("fsus",   "Flt Sustain", 0.0f, 100.0f, 100.0f, "%", 0));   // 1.4.1: full by default, like the VCA
        addParam(logParam  ("frel",   "Flt Release", 5.0f, 8000.0f, 300.0f, "ms", 0));
        addParam(floatParam("sus",    "Sustain", 0.0f, 100.0f, 100.0f, "%", 0));
        addParam(logParam  ("rel",    "Release", 5.0f, 8000.0f, 400.0f, "ms", 0));
        addParam(boolParam ("srand",  "LFO Random", false));
        // ---- 1.2.0: one SHAPE per osc (sine > tri > saw > square > skinny pulse); REPEATER on/off
        addParam(floatParam("shapea", "Shape A", 0.0f, 100.0f, 50.0f, "%", 0));
        addParam(floatParam("shapeb", "Shape B", 0.0f, 100.0f, 75.0f, "%", 0));
        addParam(boolParam ("repon",  "Repeater On", false));
        addParam(choiceParam("envrng", "Env Range", {"Short", "Medium", "Long"}, 1));
        for (int g = 1; g <= 4; ++g) addParam(boolParam(keep(num("fgretrig", g)), keep(num("FG", g, " Retrig")), false));
        addParam(choiceParam("fltmodel", "Filter Model", {"Wasp", "SEM"}, 1));   // 1.3.1: SEM by default
        addParam(floatParam("reverb", "Reverb", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(boolParam ("syncb",  "Sync B", false));                     // 1.3.7 replaces Sync A (now unused)
        addParam(choiceParam("srandn", "LFO Rand Lanes", {"1", "2", "3", "4", "5", "6", "7", "8"}, 7));
        addParam(boolParam ("froutea", "Flt Route A", true));
        addParam(boolParam ("frouteb", "Flt Route B", true));
        addParam(boolParam ("froutef", "Flt Route Fold", true));
        addParam(boolParam ("froutes", "Flt Route Sub", true));
        addParam(floatParam("echolvl", "Echo Level", 0.0f, 100.0f, 100.0f, "%", 0));
        addParam(intParam  ("child3", "Child 3", 0, 15, 0));
        addParam(floatParam("sgshape", "LFO Shape", 0.0f, 100.0f, 0.0f, "%", 0));
        addParam(floatParam("sgspread", "LFO Spread", 0.0f, 100.0f, 100.0f, "%", 0));
        addParam(choiceParam("pressto", "Press To", destChoiceNames(), 0));   // Off until you pick one
        addParam(floatParam("pressamt", "Press Amt", -100.0f, 100.0f, 40.0f, "%", 0));
        addParam(choiceParam("slideto", "Slide To", destChoiceNames(), 0));
        addParam(floatParam("slideamt", "Slide Amt", -100.0f, 100.0f, 40.0f, "%", 0));
        // 1.1.0 REPEATER GATE: how long each note holds, in steps (50% was the fixed length before)
        addParam(floatParam("rgate", "Rep Gate", 5.0f, 400.0f, 50.0f, "%", 0));
        // 1.1.0 MIDI OUT: REPEATER SEQ 1-4, LFO lanes and FGs out of an ALSA port the MPC lists as "Friends"
        addParam(boolParam ("midiout", "MIDI Out", false));
        // ---- display-only values for the MPC skin (not automatable)
        for (int o = 1; o <= 4; ++o)
            for (int st = 1; st <= 16; ++st)
                addView(keep("vcell" + std::to_string(o) + "_" + std::to_string(st)), keep(num("View Seq", o, " ") + std::to_string(st)));
        addView("vreppos", "View Rep Pos");
        for (int g = 1; g <= 4; ++g) addView(keep(num("vfgph", g)), keep(num("View FG", g, " Phase")));
        for (int g = 1; g <= 4; ++g) addView(keep(num("vfgshape", g)), keep(num("View FG", g, " Shape")));
        addView("vfold", "View Fold");
        for (int b = 1; b <= 32; ++b) addView(keep(num("vflt", b)), keep(num("View Flt ", b)));
        addView("vshapea", "View Shape A");
        addView("vshapeb", "View Shape B");
        addView("venv1", "View Env 1");
        addView("venv2", "View Env 2");
        for (int g = 1; g <= 4; ++g) addView(keep(num("vfgled", g)), keep(num("View FG", g, " LEDs")));
        addView("vsgwave", "View Signs Wave");
        addView("vsgpos", "View Signs Pos");
        addView("vmpe", "View MPE");
        addView("vpress", "View Press");
        addView("vslide", "View Slide");
        // the map (below) gives each destination its parameter; a ring is named after its knob's parameter
        {
            for (int d = 0; d < D_COUNT; ++d)
                addView(keep("vring" + std::to_string(d)),
                        keep(kDestMap[d] >= 0 ? "View Ring " + param(kDestMap[d]).name : "View Ring -" + std::to_string(d)));
        }

        if (numParams() != kNumParams) mpc::log("Friends: parameter count mismatch (%d vs %d)", numParams(), (int)kNumParams);
        // 1.1.0: MPE, last of all (the SDK appends its parameters). Press and Slide go where
        // Friends' own Press To / Slide To say (below parameter 256, where the skin can set them),
        // so the SDK's Press and Slide are plain on/off switches.
        enableMpe(mpc::MpeOptions());
        midi_.open("Friends", "MIDI Out");   // the port exists from the start, so a saved MPC setup finds it

        for (int d = 0; d < D_COUNT; ++d) destParam_[d] = kDestMap[d];
        for (int o = 0; o < 4; ++o) for (int i = 0; i < 16; ++i) mel_[o][i] = rng_.uni();

        initCores();
        addPrograms();
    }

    void addView(const char* id, const char* name)
    {
        mpc::Param p = mpc::floatParam(id, name, 0.0f, 1.0f, 0.0f, "", 3);
        p.automatable = false;
        addParam(p);
    }

    // ------------------------------------------------------------------ editor read-outs
    float uiFgLevel(int g) const { return fg_[g & 3].level; }
    long long uiRepStep() const { return repLastStep_; }
    int uiRepLoopLen() const { return repLoopLen(); }
    int uiRepPos() const { return repLastStep_ < 0 ? -1 : repLoopPos(repLastStep_); }
    bool uiRepFires(int o, int st) const { return repFires(o & 3, st & 15); }
    int uiRepNote(int o, int st) { return (int)std::lround(root_) + repSemi(o & 3, st & 15); }

    // ------------------------------------------------------------------ host
    bool formatValue(int index, float v, std::string& out) override
    {
        char buf[48];
        if (index == kFineB)
        {
            if (getInt(kSyncB) != 0) std::snprintf(buf, sizeof buf, "+%.1f st", syncSweep(v));
            else std::snprintf(buf, sizeof buf, "%+.0f ct", v);
            out = (std::strcmp(buf, "+0 ct") == 0 || std::strcmp(buf, "-0 ct") == 0) ? "0 ct" : buf;
            return true;
        }
        if (index == kFmBA || index == kFmAB)
        {
            if (std::fabs(v) < 0.5f) out = "Off";
            else { std::snprintf(buf, sizeof buf, "%.0f%%", v); out = buf; }
            return true;
        }
        if (index == kShapeA || index == kShapeB)
        {
            static const char* nm[5] = {"Sine", "Tri", "Saw", "Square", "Skinny"};
            const float s = clampf(v * 0.04f, 0.0f, 4.0f);
            const int i0 = (int)std::floor(s + 1e-4f), i1 = std::min(4, i0 + 1);
            const float f = s - (float)i0;
            if (f < 0.04f || i0 >= 4) out = nm[std::min(4, i0)];
            else if (i0 == 3) { std::snprintf(buf, sizeof buf, "PW %.0f%%", shapeWidth(s) * 100.0f); out = buf; }
            else { std::snprintf(buf, sizeof buf, "%s>%s", nm[i0], nm[i1]); out = buf; }
            return true;
        }
        if (index == kParent)
        {
            const int p = (int)std::lround(v);
            if (p <= 16) std::snprintf(buf, sizeof buf, "Melody %02d", p); else std::snprintf(buf, sizeof buf, "Rhythm %02d", p - 16);
            out = buf; return true;
        }
        if (index == kLaneSel)
        {
            const int l = std::max(1, std::min(8, (int)std::lround(v)));
            out = std::to_string(l) + " · " + kDestNames[(size_t)destOf(getInt(kLaneDest0 + l - 1))];
            return true;
        }
        if (index == kLength)
        {
            const int n = (int)std::lround(v);
            if (n >= 17) out = "Unlocked"; else { std::snprintf(buf, sizeof buf, "%d steps", n); out = buf; }
            return true;
        }
        if (index == kChild1 || index == kChild2 || index == kChild3)
        {
            out = kChildNames[std::max(0, std::min(15, (int)std::lround(v)))]; return true;
        }
        if (index == kEchoRate)
        {
            const float t = zoneTime(getInt(kZone), v * 0.01f);
            if (t < 1.0f) std::snprintf(buf, sizeof buf, "%.1f ms", t * 1000.0f); else std::snprintf(buf, sizeof buf, "%.2f s", t);
            out = buf; return true;
        }
        if (index == kColor)
        {
            const char* names[5] = {"Oil Can", "BBD", "Tape", "Clean", "Early Dig"};
            std::snprintf(buf, sizeof buf, "%s %.0f%%", names[(int)std::lround(v / 25.0f)], v); out = buf; return true;
        }
        if (index == kRepeats && v >= 92.0f) { out = v >= 99.5f ? "Beyond" : "Infinite"; return true; }
        if (index >= kFg0 && index < kFg0 + 20 && (index - kFg0) % 5 == 2)
        {
            if (std::fabs(v) < 3.0f) out = "Linear";
            else { std::snprintf(buf, sizeof buf, v < 0 ? "Log %.0f%%" : "Exp %.0f%%", std::fabs(v)); out = buf; }
            return true;
        }
        return false;
    }

    void prepare(double sampleRate, int) override
    {
        sr_ = (float)sampleRate;
        dec1_.lowpass(0.45f * sr_, 2.0f * sr_, 0.5412f);
        dec2_.lowpass(0.45f * sr_, 2.0f * sr_, 1.3066f);
        const size_t n = (size_t)(kMaxDelaySec * sr_) + 8;
        bufL_.assign(n, 0);
        bufR_.assign(n, 0);
        level_.setTime(20.0f, sampleRate);
    }

    void reset() override
    {
        std::fill(bufL_.begin(), bufL_.end(), (int16_t)0);
        std::fill(bufR_.begin(), bufR_.end(), (int16_t)0);
        wpos_ = 0;
        phA_ = phB_ = phSub_ = 0.0f;
        coreA_.ph = coreB_.ph = 0.0f; coreA_.jitter = coreB_.jitter = 0.0f; subFF_ = false; subCount_ = 0; acA_ = 0.0f; acB_ = 0.0f;
        boardTemp_ = boardTempT_ = 0.0f;
        dec1_.reset(); dec2_.reset(); vcaS_ = 0.0f;
        wasp_ = Wasp();
        sem_ = Sem();
        env_ = 0.0f; envStage_ = 0; gate_ = false; lastGate_ = false;
        nHeld_ = 0;
        for (auto& g : fg_) g = FG();
        signPhase_ = 0.0;
        repLastStep_ = -1;
        for (int i = 0; i < 4; ++i) { outVal_[i] = outTarget_[i] = 0.0f; }
        noteGateSamples_ = 0;
        tapL_ = tapR_ = -1.0f; xfade_ = 1.0f;
        for (auto& a : ap_) a = AP();
        for (auto& c : col_) c = ColorState();
        level_.snap(mpc::dsp::dbToGain(get(kLevel)));
        reverb_.reset((float)sr_); reverb_.wetOnly = true;
        holdPkDecay = std::exp(-1.0f / (3.0f * (float)sr_)); holdGlide = 1.0f - std::exp(-1.0f / (0.04f * (float)sr_)); holdPk_ = 0.0f; holdG_ = 1.0f;
        fenv_ = 0.0f; fenvStage_ = 0; fenvTrig_ = false;
        repRunning_ = false; laneSeen_ = -1; dispWait_ = 0;
    }

    void process(mpc::ProcessContext& ctx) override
    {
        transport_ = ctx.transport;
        mpeIn_.setSettings(mpe());
        int pos = 0;
        for (int e = 0; e < ctx.numMidiEvents; ++e)
        {
            const mpc::MidiEvent& ev = ctx.midi[e];
            if (ev.sampleOffset > pos) { render(ctx, pos, ev.sampleOffset); pos = ev.sampleOffset; }
            handleMidi(ev);
        }
        render(ctx, pos, ctx.numFrames);
    }

private:
    static constexpr int kCtrl = 16;
    float sr_ = 44100.0f;

    // Parameter names and ids must outlive the Param objects that point at them.
    std::vector<std::string*> strings_;
    const char* keep(const std::string& s) { strings_.push_back(new std::string(s)); return strings_.back()->c_str(); }
public:
    ~Friends() override { for (auto* s : strings_) delete s; }
private:

    // ---- modulation
    float modNorm_[D_COUNT] = {0};
    int destParam_[D_COUNT];
    int effI(int dest) const { return (int)std::lround(eff(dest)); }   // stepped parameters
    // 1.3.7: with Sync B on, the Fine B range (-50..+50 ct) becomes a 0..+24 semitone sweep of the follower
    static float syncSweep(float fine) { return clampf((fine + 50.0f) * 0.24f, 0.0f, 24.0f); }
    float eff(int dest) const
    {
        const int p = destParam_[dest];
        return param(p).toPlain(clampf(getNormalised(p) + modNorm_[dest], 0.0f, 1.0f));
    }

    static float zoneTime(int zone, float r)
    {
        zone = std::max(0, std::min(7, zone));
        return kZoneLo[zone] * std::pow(kZoneHi[zone] / kZoneLo[zone], clampf(r, 0.0f, 1.0f));
    }

    // ---- notes
    int held_[16]; int nHeld_ = 0;
    float vel_ = 1.0f, vcaS_ = 0.0f;
    float bend_ = 0.0f;
    float noteA_ = 48, noteB_ = 48, noteC_ = 48;
    bool cAssigned_ = false;
    float root_ = 48;
    bool gate_ = false, lastGate_ = false;
    int noteGateSamples_ = 0;
    mpc::Transport transport_;

    // 1.1.0 expression. MPE on: per-note bend on each oscillator's own note, and the strongest
    // pressure / the newest note's slide. MPE off: channel or poly aftertouch and CC74 do the same.
    // ---- 1.1.0 MIDI OUT (the MPC ignores a plugin's VST MIDI output, so the notes leave through an ALSA port):
    // SEQ 1-4 as notes on channels 1-4, LFO lanes 1-8 as CC 20-27 and FG 1-4 as CC 28-31 on channel 1
    MidiPort midi_;
    bool midiOn_ = false;
    int mSeqNote_[4] = {-1, -1, -1, -1}, mSeqGate_[4] = {0, 0, 0, 0};
    int mCc_[12] = {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1};
    int mCcWait_ = 0;
    // the MPC hands the port's own notes back to this track when its MIDI input is All: drop those echoes,
    // or each note becomes the next root and the melody climbs to the top
    long long mClock_ = 0, mOnAt_[4][128] = {}, mOffAt_[4][128] = {};
    bool midiEcho(const mpc::MidiEvent& ev) const
    {
        if (!midiOn_) return false;
        const int ch = ev.channel();
        if (ev.isController()) { const int k = ev.controller() - 20; return ch == 0 && k >= 0 && k < 12; }
        if (ch > 3 || !(ev.isNoteOn() || ev.isNoteOff())) return false;
        const long long at = ev.isNoteOn() ? mOnAt_[ch][ev.note() & 127] : mOffAt_[ch][ev.note() & 127];
        return at > 0 && mClock_ - at < (long long)(sr_ * 0.3f);
    }
    void midiSeqOff(int o) { if (mSeqNote_[o] >= 0) { midi_.noteOff(o, mSeqNote_[o]); mOffAt_[o][mSeqNote_[o]] = mClock_ + 1; mSeqNote_[o] = -1; } mSeqGate_[o] = 0; }
    void midiAllOff() { for (int o = 0; o < 4; ++o) midiSeqOff(o); }
    mpc::dsp::MpeInput mpeIn_;
    int heldCh_[16] = {0};
    float chanPress_ = 0.0f, polyPress_[128] = {0}, cc74_ = 64.0f / 127.0f;
    float press_ = 0.0f, slide_ = 0.0f;          // smoothed: 0..1, and -1..1 round the centre

    int chOf(float note) const
    {
        for (int i = nHeld_ - 1; i >= 0; --i) if ((float)held_[i] == note) return heldCh_[i];
        return 0;
    }
    float noteBend(int ch) const { return mpeIn_.enabled() ? mpeIn_.bendSemitones(ch) : 0.0f; }

    void handleMidi(const mpc::MidiEvent& ev)
    {
        if (midiEcho(ev)) return;               // MIDI OUT: our own notes, sent back by the MPC
        if (mpeIn_.handle(ev)) return;           // MPE on: per-channel bend, pressure and CC74
        if (ev.isAftertouch()) { chanPress_ = ev.data[1] / 127.0f; return; }
        if (ev.status() == 0xA0) { polyPress_[ev.data[1] & 127] = ev.data[2] / 127.0f; return; }
        if (ev.isController() && ev.controller() == 74) { cc74_ = ev.controllerValue() / 127.0f; return; }
        if (ev.isNoteOn())
        {
            const int n = ev.note();
            removeHeld(n);
            if (nHeld_ < 16) { heldCh_[nHeld_] = ev.channel(); held_[nHeld_++] = n; }
            polyPress_[n & 127] = 0.0f;
            vel_ = 0.35f + 0.65f * (ev.velocity() / 127.0f);
            root_ = (float)n;
            if (!notesRouted()) { assignKeys(); gate_ = true; trigEnv(); }
        }
        else if (ev.isNoteOff())
        {
            removeHeld(ev.note());
            polyPress_[ev.note() & 127] = 0.0f;
            if (!notesRouted())
            {
                if (nHeld_ == 0) { gate_ = false; if (envStage_ == 1 || envStage_ == 2) envStage_ = 3; }
                else assignKeys();
            }
        }
        else if (ev.isAllNotesOff()) { nHeld_ = 0; gate_ = false; envStage_ = 3; chanPress_ = 0.0f; for (auto& v : polyPress_) v = 0.0f; }
        else if (ev.isPitchBend()) bend_ = (float)ev.pitchBend() * (2.0f / 8192.0f);
    }

    void removeHeld(int n)
    {
        int j = 0;
        for (int i = 0; i < nHeld_; ++i) if (held_[i] != n) { heldCh_[j] = heldCh_[i]; held_[j++] = held_[i]; }
        nHeld_ = j;
    }

    void assignKeys()
    {
        if (nHeld_ == 0) return;
        if (getInt(kPlayMode) == 1) { noteA_ = noteB_ = noteC_ = (float)held_[nHeld_ - 1]; cAssigned_ = false; return; }
        const int first = nHeld_ > 3 ? nHeld_ - 3 : 0;
        const int cnt = nHeld_ - first;
        noteA_ = (float)held_[first];
        noteB_ = cnt > 1 ? (float)held_[first + 1] : noteA_;
        cAssigned_ = cnt > 2;
        noteC_ = cnt > 2 ? (float)held_[first + 2] : noteA_;
    }

    bool notesRouted() const
    {
        if (!repRunning_) return false;   // stopped: the keys play the oscillators directly
        for (int o = 0; o < 4; ++o) { const int d = getInt(kOut0 + o * 5 + 1); if (d >= 1 && d <= 3) return true; }
        return false;
    }
    bool anyDest(int d) const
    {
        for (int o = 0; o < 4; ++o) if (getInt(kOut0 + o * 5 + 1) == d) return true;
        return false;
    }

    // ---- shared VCA envelope
    float env_ = 0.0f; int envStage_ = 0;
    bool fenvTrig_ = false;
    void trigEnv() { envStage_ = 1; fenvTrig_ = true; }

    // ---- ADSR 1: the FLTR envelope (control rate), routed to the cutoff by Filter Depth
    float fenv_ = 0.0f; int fenvStage_ = 0;
    void tickFltEnv(float dt)
    {
        if (fenvTrig_) { fenvTrig_ = false; fenvStage_ = 1; }
        if (!gate_ && (fenvStage_ == 1 || fenvStage_ == 2)) fenvStage_ = 3;
        const float sus = eff(D_FLT_SUS) * 0.01f;
        const float rng = envRange();
        const float dec = std::max(0.0005f, eff(D_FLT_DEC) * 0.001f * rng), rel = std::max(0.0005f, eff(D_FLT_REL) * 0.001f * rng);
        const float atk = std::max(0.00025f, eff(D_FLT_ATK) * 0.001f * rng);
        switch (fenvStage_)
        {
            // same RC model as the VCA's ADSR (see tickEnv), at control rate
            case 1: fenv_ += (kAtkTarget - fenv_) * (1.0f - std::exp(-kAtkK * dt / atk)); if (fenv_ >= 1.0f) { fenv_ = 1.0f; fenvStage_ = 2; } break;
            case 2: fenv_ = sus + (fenv_ - sus) * std::exp(-6.9f * dt / dec); break;
            case 3:
                fenv_ *= std::exp(-6.9f * dt / rel);
                if (fenv_ < 1e-4f) { fenv_ = 0.0f; fenvStage_ = 0; }
                break;
            default: break;
        }
    }

    // ---- SIGNS random: deal the 8 lanes new destinations (musical ones: no Off, pitch, level or SIGNS itself)
    bool randSeen_ = false;
    void signsRandom()
    {
        const bool on = getInt(kSignsRandom) != 0;
        if (on && !randSeen_)
        {
            // 1.3.7: only the first N lanes are dealt; the rest keep theirs (and stay out of the pool)
            const int nLanes = std::max(1, std::min(8, getInt(kSignsRandN) + 1));
            std::vector<int> pool;
            for (int d : kDestChoices)
            {
                if (d == D_OFF || d == D_PITCH_A || d == D_PITCH_B || d == D_FLT_MIX || d == D_LEVEL || d == D_SIGNS_RATE || d == D_SIGNS_DEPTH || d == D_VCA_DEPTH || d == D_REP_CLOCK)
                    continue;
                bool kept = false;
                for (int l = nLanes; l < 8; ++l) kept = kept || getInt(kLaneDest0 + l) == choiceOf(d);
                if (!kept) pool.push_back(d);
            }
            for (int l = 0; l < nLanes && !pool.empty(); ++l)
            {
                const int k = (int)(rng_.uni() * (float)pool.size()) % (int)pool.size();
                set(kLaneDest0 + l, choiceOf(pool[(size_t)k]));
                notifyHostParameterChanged(kLaneDest0 + l);     // 1.1.9: so the 8 slots show the new picks
                pool.erase(pool.begin() + k);
            }
            laneSeen_ = -1;
            set(kSignsRandom, 0.0f);     // momentary: the button pops back up
            notifyHostParameterChanged(kSignsRandom);
            randSeen_ = false;
            return;
        }
        randSeen_ = on;
    }

    // ---- SIGNS lane select: LANE picks a lane, LANE AMT edits that lane's amount.
    int laneSeen_ = -1; float laneAmtSeen_ = 0.0f;
    void syncLane()
    {
        const int sel = std::max(0, std::min(7, getInt(kLaneSel) - 1));
        const float proxy = get(kLaneAmtSel), real = get(kLaneAmt0 + sel);
        if (sel != laneSeen_ || (real != laneAmtSeen_ && proxy == laneAmtSeen_))
        {
            laneSeen_ = sel; laneAmtSeen_ = real;
            if (proxy != real) { set(kLaneAmtSel, real); notifyHostParameterChanged(kLaneAmtSel); }
        }
        else if (proxy != laneAmtSeen_)
        {
            laneAmtSeen_ = proxy;
            set(kLaneAmt0 + sel, proxy); notifyHostParameterChanged(kLaneAmt0 + sel);
        }
    }

    // ---- display values for the MPC skin, refreshed every 100 ms when they change
    int dispWait_ = 0;
    void setView(int i, float v)
    {
        if (std::fabs(get(i) - v) < 1e-5f) return;
        set(i, v); notifyHostParameterChanged(i);
    }
    void writeDisplays()
    {
        // REPEATER cells: 0 past Length, 1 rest, 2.. the note it plays (MIDI 24-107).
        const int L = repLoopLen();
        for (int o = 0; o < 4; ++o)
            for (int st = 0; st < 16; ++st)
            {
                int f = 0;
                if (st < L) f = repFires(o, st) ? 2 + std::max(0, std::min(83, (int)std::lround(root_) + repSemi(o, st) - 24)) : 1;
                setView(kViewCell0 + o * 16 + st, f / 85.0f);
            }
        setView(kViewRepPos, (repLastStep_ < 0 || !repRunning_ ? 0 : 1 + repLoopPos(repLastStep_)) / 16.0f);
        for (int g = 0; g < 4; ++g)
        {
            int rb, fb, sb;
            fgBins(g, rb, fb, sb);
            setView(kViewFgShape0 + g, ((rb * kShFill + fb) * kShSl + sb) / (float)(kShRf * kShFill * kShSl - 1));
        }
        {
            const int ai = (int)std::lround(clampf((eff(D_FOLD_GAIN) - 1.0f) / 7.0f, 0.0f, 1.0f) * 15.0f);
            const int si = (int)std::lround((eff(D_SYMMETRY) + 100.0f) / 200.0f * 4.0f);
            setView(kViewFold, (ai * 5 + si) / 79.0f);
        }
        // FLTR response: 32 bands from 20 Hz to 20 kHz, -42..+18 dB in 24 steps.
        const float fc = eff(D_CUTOFF), res = eff(D_RES) * 0.01f, notch = eff(D_NOTCH) * 0.01f, mix = 1.0f;     // always fully wet since 1.1.1
        const bool bp = getInt(kFltMode) == 1, on = true, sem = getInt(kFltModel) == 1;
        const float k = sem ? semDamping(res) : 2.0f - 1.97f * res, nn = notch <= 0.001f ? 0.0f : std::exp2(-6.0f + 12.0f * notch);
        for (int i = 0; i < 32; ++i)
        {
            const float f = 20.0f * std::pow(1000.0f, (i + 0.5f) / 32.0f), wn = f / fc;
            const float dr = 1 - wn * wn, di = k * wn;
            float hr = bp ? 0.0f : (sem ? (1 - notch) - notch * wn * wn : 1 - nn * wn * wn), hi = bp ? (sem ? 2.0f : 1.4f) * wn : 0.0f;
            const float den = dr * dr + di * di;
            float yr = (hr * dr + hi * di) / den, yi = (hi * dr - hr * di) / den;
            if (!on) { yr = 1; yi = 0; }
            yr = 1 - mix + mix * yr; yi = mix * yi;
            const float db = clampf(20.0f * std::log10(std::max(1e-4f, std::hypot(yr, yi))), -42.0f, 18.0f);
            setView(kViewFlt0 + i, std::lround((db + 42.0f) / 60.0f * 24.0f) / 24.0f);
        }
        {
            const int si = (int)std::lround(get(kSignShape) / 100.0f * 8.0f), pi = (int)std::lround(get(kSignSpread) / 100.0f * 4.0f);
            setView(kViewSignWave, (si * 5 + pi) / 44.0f);
        }
        setView(kViewShapeA, std::lround(clampf(eff(D_SHAPE_A), 0.0f, 100.0f) / 100.0f * 32.0f) / 32.0f);
        setView(kViewShapeB, std::lround(clampf(eff(D_SHAPE_B), 0.0f, 100.0f) / 100.0f * 32.0f) / 32.0f);
    }
    float atkInc_ = 0.01f, decCoef_ = 0.999f, relCoef_ = 0.999f, susLvl_ = 1.0f;
    static constexpr float kAtkTarget = 1.2f;                 // +12 V rail / 10 V comparator
    static constexpr float kAtkK = 1.7918f;                   // ln(1.2 / 0.2): RC time constants per attack time
    float envRange() const { const int r = getInt(kEnvRange); return r == 0 ? 0.25f : (r == 2 ? 4.0f : 1.0f); }
    int ledWait_ = 0;
    float tickEnv(int mode)
    {
        if (mode == 2) { env_ += (1.0f - env_) * 0.001f; return env_; }
        switch (envStage_)
        {
            // (1.2.2) A-140-2 style RC envelope: the timing cap charges towards the +12 V rail and a
            // comparator ends the attack at 10 V (so the rise is a slightly convex RC curve, not a line);
            // decay and release discharge it exponentially towards the sustain pot and 0 V. A new gate
            // restarts the attack from wherever the cap is, as on the module.
            case 1: env_ += (kAtkTarget - env_) * atkInc_; if (env_ >= 1.0f) { env_ = 1.0f; envStage_ = (mode == 1) ? 3 : 2; } break;
            case 2: if (mode == 1) envStage_ = 3; else env_ += (susLvl_ - env_) * (1.0f - decCoef_); break;
            case 3: env_ *= (mode == 1 ? decCoef_ : relCoef_); if (env_ < 1e-5f) { env_ = 0.0f; envStage_ = 0; } break;
            default: break;
        }
        return env_;
    }

    // ---- COSC
    float phA_ = 0, phB_ = 0, phSub_ = 0;
    float lastA_ = 0, lastB_ = 0;
    float rndA_ = 0, rndB_ = 0, rndTA_ = 0, rndTB_ = 0;
    float driftA_ = 0, driftB_ = 0, driftTA_ = 0, driftTB_ = 0;
    int rndCount_ = 0;
    Biquad dec1_, dec2_;
    Rng rng_;

    struct OscWaves { float sin, tri, saw, sqr; };
    static inline float pick(const OscWaves& w, int i) { return i == 0 ? w.sin : i == 1 ? w.tri : i == 2 ? w.saw : w.sqr; }
    // 1.2.0 Kobol-style SHAPE, 0..4: sine > triangle > saw > square, then the square narrows (PWM)
    static inline float shapeOut(const OscWaves& w, float s)
    {
        if (s < 1.0f) return w.sin + (w.tri - w.sin) * s;
        if (s < 2.0f) return w.tri + (w.saw - w.tri) * (s - 1.0f);
        if (s < 3.0f) return w.saw + (w.sqr - w.saw) * (s - 2.0f);
        return w.sqr;
    }
    static inline float shapeWidth(float s) { return s <= 3.0f ? 0.5f : 0.5f - 0.45f * std::min(1.0f, s - 3.0f); }
    float shA_ = 2.0f, shB_ = 3.0f;

    // ---- CEM3340-style oscillator, modelled stage by stage after the chip's circuit:
    //  * exponential converter: a transistor pair whose collector current is Iref * 2^(CV), with
    //    a residual temperature coefficient (both cores sit on one "board", so they drift
    //    together but by slightly different amounts), emitter bulk resistance that flattens the
    //    top octaves a little, and a per-chip scale / offset tolerance;
    //  * the core: that current charges the timing capacitor (the ramp) until a comparator
    //    fires the reset. The current source's finite output impedance bends the ramp slightly,
    //    and noise on the comparator threshold jitters each cycle's length;
    //  * waveshapers taken from the ramp, as on the chip: the sawtooth is the buffered ramp; the
    //    triangle is the ramp full-wave rectified (soft corners, a small rectifier offset); the
    //    pulse is a comparator against the pulse-width voltage (with its offset); the sine is the
    //    triangle through a differential-pair shaper (tanh), as 3340 synths make it;
    //  * the SUB is a flip-flop clocked by the core's resets, so it is phase-locked to it.
    // The steps (reset, pulse edges, flip-flop) are band-limited at their exact sub-sample time.
    struct Core3340
    {
        // tolerances (fixed per oscillator, like two real chips)
        float scale = 1.0f;      // expo converter scale error
        float tempco = 1.0f;     // how strongly temperature moves this chip
        float bend = 0.06f;      // ramp curvature (current-source output impedance)
        float triOff = 0.0f;     // rectifier offset: moves the triangle's peak off centre
        float pw = 0.5f;         // comparator offset: pulse width not exactly 50%
        float sinOff = 0.0f;     // diff-pair offset: a little 2nd harmonic in the sine
        float sinK = 1.55f;      // diff-pair drive
        // state
        float ph = 0.0f;         // ramp, 0..1
        float jitter = 0.0f;     // this cycle's threshold noise (fraction of the period)
        bool wrapped = false;
    };
    Core3340 coreA_, coreB_;
    float boardTemp_ = 0.0f, boardTempT_ = 0.0f;   // slow shared temperature wander (cents)
    bool subFF_ = false; int subCount_ = 0;        // the sub's flip-flop
    float acA_ = 0.0f, acB_ = 0.0f;                // output coupling capacitors (one-pole high-pass): filter bus, bypass bus
    static constexpr float kBypassGain = 1.32f;    // the bypass bus meets the VCA at the filter's open-passband level

    void initCores()
    {
        // two "chips": deterministic, so a preset sounds the same every time it loads
        coreA_.scale = 1.0004f; coreA_.tempco = 1.00f; coreA_.bend = 0.055f; coreA_.triOff = 0.012f;
        coreA_.pw = 0.494f; coreA_.sinOff = 0.035f; coreA_.sinK = 1.58f;
        coreB_.scale = 0.9997f; coreB_.tempco = 0.83f; coreB_.bend = 0.068f; coreB_.triOff = -0.009f;
        coreB_.pw = 0.507f; coreB_.sinOff = -0.028f; coreB_.sinK = 1.52f;
    }

    // Expo converter: CV (semitones) -> core frequency, with the chip's errors.
    float expoHz(const Core3340& c, float semis, float driftCents)
    {
        float hz = mpc::noteToHz(semis) * c.scale * std::exp2((boardTemp_ * c.tempco + driftCents) / 1200.0f);
        return hz / (1.0f + hz * (1.0f / 180000.0f));   // bulk emitter resistance: high notes sag slightly
    }

    // One step of the core at the oversampled rate; inc = frequency / rate.
    OscWaves stepCore(Core3340& c, float inc, float jitAmt, float width = 0.5f)
    {
        const float dt = inc * (1.0f + c.jitter);
        c.ph += dt;
        c.wrapped = false;
        if (c.ph >= 1.0f)
        {
            c.ph -= 1.0f; c.wrapped = true;
            c.jitter = rng_.bi() * jitAmt;   // the comparator threshold for the next cycle
        }
        else if (c.ph < 0.0f)
        {
            // (1.2.6) thru-zero: the core runs backwards and wraps the other way. A 3340 can't do
            // this (its ramp only charges up); TZ mode treats the core as a reversible integrator.
            c.ph += 1.0f; c.wrapped = true;
            c.jitter = rng_.bi() * jitAmt;
        }
        const float ph = c.ph;
        const float adt = std::fabs(dt);      // the band-limiting steps sit at the same phase either way
        OscWaves w;
        // ramp with the current source's curvature (end points stay at 0 and 1)
        const float r = ph + c.bend * ph * (1.0f - ph) * (1.0f - 2.0f * ph);
        w.saw = 2.0f * r - 1.0f - polyBlep(ph, adt);
        // full-wave rectifier with soft corners (and its offset)
        const float x = 2.0f * r - 1.0f + c.triOff;   // from the naive ramp: the rectified wave is continuous at the reset
        w.tri = 2.0f * std::sqrt(x * x + 0.0004f) - 1.0f;
        // comparator against the pulse-width voltage
        // (1.2.0) the pulse is high for the last `width` of the cycle, so it lines up with the saw's
        // peak for the SHAPE morph, and PWM narrows it to a skinny spike at the saw's reset
        const float pw = 1.0f - (c.pw - 0.5f + width);   // the chip's comparator offset rides on the PWM voltage
        float p2 = ph + (1.0f - pw); if (p2 >= 1.0f) p2 -= 1.0f;
        w.sqr = -((ph < pw ? 1.0f : -1.0f) + polyBlep(ph, adt) - polyBlep(p2, adt));
        // differential-pair sine shaper on the triangle (shifted so the sine's peaks line up)
        // (1.2.0) the shaper takes the triangle itself, so sine and triangle peak together for SHAPE
        const float tt = 4.0f * std::fabs(ph - 0.5f) - 1.0f;
        w.sin = tanhApprox(c.sinK * (tt + c.sinOff)) / tanhApprox(c.sinK);
        return w;
    }
    // ---- WAVEFOLDER (1.2.1): four transistor folding cells in series, the West Coast way
    // (Lockhart-cell topology, as in the Pittsburgh-designed folders of the West Pest and Capt'n Big-O;
    // after Esqueda, Poentynen, Parker & Bilbao, "Virtual analog models of the Lockhart and Serge
    // wavefolders", 2017). Each cell is a matched transistor pair: below its threshold it just inverts,
    // above it the junction turns on and the signal folds back. The junction current is exponential, so
    // the cell's transfer comes out in closed form through the Lambert W function (Wright omega here).
    // SHAPE sets the junctions' effective emission voltage n*Vt (emitter degeneration): wide = round,
    // sine-like folds, narrow = sharp triangle folds. The output goes through an overdriven gain stage,
    // as on the Big-O, which is where much of the weight comes from.
    struct FoldK { float nvt, inG, sym, outG; };
    static inline float wrightOmega(float z)
    {
        if (z < -9.0f) return std::exp(z);
        float w = z > 1.0f ? z - std::log(z) : 0.9f * std::log1p(std::exp(z)) + 1e-6f;
        for (int i = 0; i < 2; ++i) w -= (w + std::log(w) - z) / (1.0f + 1.0f / w);
        return w;
    }
    static inline float foldCell(float x, float nvt)
    {
        const float inv = 1.0f / nvt;
        return 2.0f * nvt * (wrightOmega((x - 1.0f) * inv) - wrightOmega((-x - 1.0f) * inv)) - x;
    }
    static inline float folder(float x, const FoldK& k)
    {
        float v = (x + k.sym) * k.inG;
        for (int c = 0; c < 4; ++c) v = foldCell(v, k.nvt);
        v *= k.outG;
        return tanhApprox(1.2f * v) * (1.0f / 0.834f);    // Big-O style output drive (tanh(1.2) = 0.834)
    }
    static inline float fold(float x)
    {
        float p = x * 0.25f + 0.25f;   // sine fold: unity slope at zero, folds back past +-1
        p -= std::floor(p);
        return fsin(p);
    }

    // ---- FLTR: circuit model of the EDP Wasp VCF
    // The Wasp is a 2-pole state-variable filter on a single 5 V rail. A CD4069UB inverter, run
    // as an op-amp, sums the input with the LP and BP feedback (HP out). Each of the two
    // integrators is a CA3080 OTA (behind a 100k/1k divider) driving a CD4069UB inverter with a
    // 330 pF cap in its feedback loop (BP out, then LP out). Resonance feeds the BP back to the summer.
    // What makes it sound like a Wasp, and what is modelled:
    //  - the unbuffered inverters have low open-loop gain (~25): their integrators leak, which caps Q,
    //    and their closed-loop gain bends gradually (2nd-order, from N/P mismatch) long before clipping
    //  - inverter outputs saturate softly and asymmetrically at the rails (bias sits off mid-rail)
    //  - the OTAs' tanh transconductance (mild, thanks to the divider) and their input offsets
    //  - AC coupling at the input (~20 Hz) and the output
    // Voltages are in volts around the bias point; 1.0 digital = 1.2 V at the filter input.
    struct Wasp { float s1 = 0, s2 = 0, hp = 0, bp = 0, ac = 0, dc = 0; };
    Wasp wasp_;
    static constexpr float kWaspVin = 1.2f;      // volts per digital unit
    static constexpr float kWaspVp = 2.30f, kWaspVn = 2.05f;   // headroom to the upper / lower rail
    static constexpr float kWaspA = 25.0f;        // 4069UB open-loop gain at 5 V
    static constexpr float kOtaVx = 5.4f;         // 2*Vt/(beta*divider) for the CA3080 behind 100k/1k
    // An inverter stage's output: gradual bend (2nd order), then soft asymmetric rails
    static inline float cmosOut(float v)
    {
        // stays nearly linear to ~60% of the headroom, then bends hard into the rail (p = 4 knee)
        const float r = v * (v >= 0.0f ? 1.0f / kWaspVp : 1.0f / kWaspVn), r2 = r * r;
        const float y = v / std::sqrt(std::sqrt(1.0f + r2 * r2));
        return y - 0.03f * y * y;
    }
    // OTA transconductance relative to small-signal: tanh(z)/z
    static inline float otaGain(float v)
    {
        const float z = v * (1.0f / kOtaVx), z2 = z * z;
        return z2 > 9.0f ? 1.0f / std::fabs(z) : (27.0f + z2) / (27.0f + 9.0f * z2);
    }
    struct WaspK { float g, k, leak, acC, dcC, notchN; bool bp; };
    float waspStep(float x, const WaspK& c)
    {
        Wasp& w = wasp_;
        // input coupling cap
        float u = x * kWaspVin;
        w.ac += (u - w.ac) * c.acC; u -= w.ac;
        // OTA gains from the last sample's input voltages (CA3080 offsets ~0.4 mV x 101)
        const float o1 = 0.04f, o2 = -0.03f;
        const float g1 = c.g * otaGain(w.hp + o1), g2 = c.g * otaGain(w.bp + o2);
        // zero-delay solve of the summer node (linear in this sample's OTA gains)
        const float den = 1.0f + c.k * g1 + g1 * g2;
        const float hpLin = (u - c.k * (w.s1 + g1 * o1) - w.s2 - g2 * (w.s1 + g1 * o1) - g2 * o2) / den;
        const float hp = cmosOut(hpLin);
        float bp = w.s1 + g1 * (hp + o1);
        bp = cmosOut(bp);
        float lp = w.s2 + g2 * (bp + o2);
        lp = cmosOut(lp);
        // integrator caps, with the leak of the inverters' finite gain, held inside the rails
        w.s1 = clampf((bp + g1 * (hp + o1)) * c.leak, -kWaspVn * 1.2f, kWaspVp * 1.2f);
        w.s2 = clampf((lp + g2 * (bp + o2)) * c.leak, -kWaspVn * 1.2f, kWaspVp * 1.2f);
        if (std::fabs(w.s1) < 1e-15f) w.s1 = 0.0f;
        if (std::fabs(w.s2) < 1e-15f) w.s2 = 0.0f;
        w.hp = hp; w.bp = bp;
        float y = c.bp ? bp * 1.4f : lp + c.notchN * hp;
        // output coupling cap
        w.dc += (y - w.dc) * c.dcC; y -= w.dc;
        return y * (1.0f / kWaspVin);
    }

    // ---- FLTR, 1.3.0: circuit model of the Oberheim SEM VCF (as in the Doepfer A-106-5)
    // A 2-pole state-variable filter on +/-15 V. An op-amp sums the input with the LP and the
    // damped BP (HP out). Each integrator is a CA3080 OTA, fed through a resistive divider,
    // charging a cap that a FET-input op-amp buffers (BP out, then LP out): unlike the Wasp's
    // CMOS inverters these integrators don't leak and the op-amps have headroom to spare, so
    // the SEM stays clean and round. What is modelled:
    //  - the OTAs' tanh transconductance behind the divider (soft, starts to show around the
    //    middle of the input level with a full VCO, as Doepfer describes) and their input offsets
    //  - the resonance path: the Res pot sets the BP feedback (damping), and the SEM's
    //    anti-parallel diode network (D11/D12 with their resistors) in that path adds damping as
    //    the BP swing grows, so the peak stays smooth and the filter never self-oscillates
    //  - small integrator mismatch (cap / OTA tolerance) and the summer op-amp's rails
    //  - the LP / notch / HP mix pot: a passive crossfade from the LP to the HP output
    //    (equal parts give the notch); BP has its own output
    // Volts: 1.0 digital = 5 V, the A-100's VCO level.
    struct Sem { float s1 = 0, s2 = 0, hp = 0, bp = 0, dc = 0; };
    Sem sem_;
    static constexpr float kSemVin = 5.0f;
    static constexpr float kSemOtaVx = 6.0f;      // tanh knee of a CA3080 behind the input divider, in volts at the summer
    static constexpr float kSemDiodeV = 2.4f;     // where the diode pair starts to conduct, at the BP output
    static constexpr float kSemDiodeK = 0.45f;    // the diode branch's extra damping once it conducts
    static constexpr float kSemRail = 13.0f;      // TL07x swing on +/-15 V
    static float semDamping(float res)            // Res pot: Q 0.5 .. ~10 (it can't reach oscillation)
    {
        return 0.1f + 1.9f * std::pow(1.0f - clampf(res, 0.0f, 1.0f), 1.5f);
    }
    static inline float semOta(float v)            // tanh(z)/z, the OTA's gain relative to small-signal
    {
        const float z = v * (1.0f / kSemOtaVx), z2 = z * z;
        return z2 > 9.0f ? 1.0f / std::fabs(z) : (27.0f + z2) / (27.0f + 9.0f * z2);
    }
    static inline float semDiode(float v)          // diode branch conductance relative to its resistor: (v - Vd tanh(v/Vd)) / v
    {
        const float z = v * (1.0f / kSemDiodeV), z2 = z * z;
        if (z2 < 1e-6f) return z2 * (1.0f / 3.0f);
        const float t = z2 > 9.0f ? (z > 0 ? 1.0f : -1.0f) : z * (27.0f + z2) / (27.0f + 9.0f * z2);
        return 1.0f - t / z;
    }
    static inline float semRail(float v)
    {
        const float r = v * (1.0f / kSemRail), r2 = r * r;
        return v / std::sqrt(std::sqrt(1.0f + r2 * r2));          // linear until near the rails, then a firm knee
    }
    // ---- 1.3.7 VCA: YuSynth discrete VCA (Yves Usson), modelled at circuit level.
    // U1a sums the input and feeds the bases of the Q1/Q2 differential pair through 100k / 470R,
    // so 5 V at the input is ~23 mV across the pair. Q3 + R17 turn the (inverted) CV into the pair's
    // tail current, linear above the transistor's turn-on. U1b takes the collectors' difference,
    // unity gain at full CV. Character from the parts:
    //  - the pair's tanh: linear to ~10 Vpp, then a progressive odd-harmonic squash (left uncorrected
    //    by design); the symmetry trim leaves a ~0.25 mV Vbe residual, so a trace of 2nd harmonic
    //  - the tail current's soft turn-on at the bottom of the CV range (tails fade, not snap)
    //  - CV feedthrough from the 1% collector resistors and the Vbe residual: a small thump that
    //    follows the envelope (DC version, no coupling caps)
    //  - TL072 output rails at about +/-13.5 V
    static constexpr float kVcaVin = 5.0f * 470.0f / 100470.0f;          // volts at the pair per digital unit
    static constexpr float kVca2Vt = 2.0f * 0.02585f;
    static constexpr float kVcaOff = 0.00025f;                           // residual Vbe mismatch after trim
    static constexpr float kVcaBleed = 0.004f;                           // CV feedthrough, fraction of full scale
    float vcaStep(float x, float cv) const
    {
        const float kn = 0.012f;                                         // Q3 turn-on knee (fraction of full CV)
        const float c = std::max(0.0f, cv);
        const float it = 0.5f * (c + std::sqrt(c * c + kn * kn)) - 0.5f * kn;   // tail current, 0 at no CV
        const float vd = x * kVcaVin + kVcaOff;
        float y = it * (tanhApprox(vd / kVca2Vt) - tanhApprox(kVcaOff / kVca2Vt)) * (kVca2Vt / kVcaVin)
                  + it * kVcaBleed;
        // U1b: +/-13.5 V rails = 2.7 digital units, soft knee from ~2.3
        const float a = std::fabs(y);
        if (a > 2.3f) y = std::copysign(2.3f + 0.4f * tanhApprox((a - 2.3f) * 2.5f), y);
        return y;
    }
    struct SemK { float g, k, mix, dcC; bool bp; };
    float semStep(float x, const SemK& c)
    {
        Sem& m = sem_;
        const float u = x * kSemVin;
        const float o1 = 0.012f, o2 = -0.009f;                       // CA3080 offsets through the divider
        const float g1 = c.g * 1.012f * semOta(m.hp + o1), g2 = c.g * 0.991f * semOta(m.bp + o2);
        const float k = c.k + kSemDiodeK * semDiode(m.bp);           // Res pot plus the diode limiter
        // zero-delay solve of the summer node (linear in this sample's OTA and diode gains)
        const float b0 = m.s1 + g1 * o1, l0 = m.s2 + g2 * o2;
        float hp = (u - k * b0 - l0 - g2 * b0) / (1.0f + k * g1 + g1 * g2);
        hp = semRail(hp);
        const float bp = b0 + g1 * hp;
        const float lp = l0 + g2 * bp;
        m.s1 = bp + g1 * (hp + o1);
        m.s2 = lp + g2 * (bp + o2);
        if (std::fabs(m.s1) < 1e-15f) m.s1 = 0.0f;
        if (std::fabs(m.s2) < 1e-15f) m.s2 = 0.0f;
        m.hp = hp; m.bp = bp;
        float y = c.bp ? bp * 2.0f : (1.0f - c.mix) * lp + c.mix * hp;   // BP output stage: x2 makeup (unity peak with no resonance)
        m.dc += (y - m.dc) * c.dcC; y -= m.dc;
        return y * (1.0f / kSemVin);
    }

    // ---- REVERB (1.3.3): Mutable Instruments Beads' reverb, after the ECHO
    beadsrev::Reverb reverb_;

    // ---- ECHO
    std::vector<int16_t> bufL_, bufR_;
    int wpos_ = 0;
    float tapL_ = -1, tapR_ = -1;          // current delay (samples), slewed in free mode
    float oldTapL_ = 0, oldTapR_ = 0, xfade_ = 1.0f;   // synced changes crossfade
    float lastSyncL_ = -1, lastSyncR_ = -1;
    float flipPh_ = 0;
    bool skewWasOn_ = false;
    float skewR0_ = 0.0f, skewOffset_ = 0.0f;
    struct AP { float buf[6][1024] = {}; int idx = 0; };
    AP ap_[2];
    struct ColorState { float lp = 0, lp2 = 0, hp = 0, hold = 0; int crush = 0; };
    ColorState col_[2];
    mpc::dsp::Smoother level_;

    static constexpr float kQ = 8191.0f;   // int16 scale: +-4 full scale
    float rd(const std::vector<int16_t>& b, float delay) const
    {
        const int n = (int)b.size();
        float rp = (float)wpos_ - delay;
        while (rp < 0) rp += (float)n;
        int i0 = (int)rp;
        if (i0 >= n) i0 -= n;
        const float fr = rp - (float)i0;
        const int i1 = (i0 + 1 == n) ? 0 : i0 + 1;
        return ((float)b[(size_t)i0] + ((float)b[(size_t)i1] - (float)b[(size_t)i0]) * fr) * (1.0f / kQ);
    }
    int holdLenL_ = 2, holdLenR_ = 2; bool holdWas_ = false;
    float holdPk_ = 0.0f, holdG_ = 1.0f, holdPkDecay = 0.99999f, holdGlide = 0.0005f;
    static float loopLimit(float x)
    {
        const float a = std::fabs(x);
        if (a <= 0.55f) return x;          // 1.4.2: knee 0.55, ceiling 0.8 (was 0.8 / 1.1) for headroom at high Repeats
        return std::copysign(0.55f + 0.25f * tanhApprox((a - 0.55f) / 0.25f), x);
    }
    static int16_t q16(float x) { return (int16_t)(clampf(x, -4.0f, 4.0f) * kQ); }   // truncates: no LSB limit cycles

    // Color: 0 oil can, .25 BBD, .5 tape, .75 clean (unity), 1 early digital.
    float colorize(ColorState& c, float x, float color, float lpA, float hpA, float drive, int crushHold, float bits)
    {
        c.lp += (x - c.lp) * lpA;
        c.lp2 += (c.lp - c.lp2) * lpA;
        float y = c.lp2;
        c.hp += (y - c.hp) * hpA;
        y -= c.hp;
        if (drive > 0.0f) y = tanhApprox(y * (1.0f + drive)) / (1.0f + drive);   // unity small-signal gain
        if (bits > 0.0f)
        {
            if (++c.crush >= crushHold) { c.crush = 0; c.hold = std::trunc(y * bits) / bits; }   // truncation: no limit cycles
            y = c.hold;
        }
        (void)color;
        return y;
    }

    float allpass(AP& a, int stage, float x, int len, float g)
    {
        float* buf = a.buf[stage];
        const int r = (a.idx + 1024 - len) & 1023;
        const float d = buf[r];
        const float y = -g * x + d;
        buf[a.idx & 1023] = x + g * y;
        return y;
    }

    // ---- SIGNS
    double signPhase_ = 0;

    // ---- FG
    struct FG { float level = 0; int stage = 0; double ph = 0; double clockPh = 0; bool eor = false, eoc = false; float thrHi = 1.0f; };
    int fgEorHold_[4] = {}, fgEocHold_[4] = {};

    // 1.2.9 FG display, as Mates: the picture is rise share x length x slope (5 x 3 x 3 frames),
    // the playhead 0 (idle) or 1..32 along the drawn cycle. Must match design/build_skin.py.
    static constexpr int kShRf = 5, kShFill = 3, kShSl = 3, kPhN = 33;
    static int qbin(float v, int bins) { return std::max(0, std::min(bins - 1, (int)std::lround(clampf(v, 0.0f, 1.0f) * (bins - 1)))); }
    void fgBins(int g, int& rb, int& fb, int& sb) const
    {
        const int b = kFg0 + g * 5;
        const float rise = get(b), fall = get(b + 1);
        rb = qbin(rise / (rise + fall), kShRf);
        // how much of the display one rise and fall takes: log scale, 2 ms (a spike) to 16 s (the whole width)
        fb = qbin(std::log((rise + fall) / 2.0f) / std::log(8000.0f), kShFill);
        sb = qbin((get(b + 2) + 100.0f) / 200.0f, kShSl);
    }
    float fgPhaseView(int g) const
    {
        const FG& f = fg_[g];
        if (f.stage == 0) return 0.0f;
        int rb, fb, sb;
        fgBins(g, rb, fb, sb);
        const float rf = rb / (float)(kShRf - 1);
        const float fill = 0.06f + 0.94f * fb / (float)(kShFill - 1);
        const float x = (float)f.ph;   // linear in time in both stages
        const float p = (f.stage == 1 ? x * rf : rf + (1.0f - x) * (1.0f - rf)) * fill;
        return (1 + (int)std::lround(clampf(p, 0.0f, 1.0f) * (kPhN - 2))) / (float)(kPhN - 1);
    }
    FG fg_[4];
    bool fgNoteTrig_[4] = {false, false, false, false};

    // ---- REPEATER
    long long repLastStep_ = -1;
    bool repRunning_ = false;
    double freePpq_ = 0;
    float mel_[4][16] = {};
    float cvSemi_[4] = {0, 0, 0, 0};
    float outVal_[4] = {0};
    float outTarget_[4] = {0};
    float stepSamples_ = 5512.0f;

    static int quantise(float semi, int scale)
    {
        const uint16_t mask = kScaleMask[scale];
        const int base = (int)std::floor(semi);
        int best = 0; float bestD = 1e9f;
        for (int d = -12; d <= 12; ++d)
        {
            const int s = base + d;
            const int pc = ((s % 12) + 12) % 12;
            if (mask & (1 << pc)) { const float dd = std::fabs((float)s - semi); if (dd < bestD) { bestD = dd; best = s; } }
        }
        return best;
    }

    static float intervalSemis(int baseSemi, int interval, int scale)
    {
        if (interval == 0) return (float)baseSemi;
        if (interval == 5) return (float)(baseSemi + 12);
        const int degrees[6] = {0, 2, 3, 4, 5, 7};
        const int fallback[6] = {0, 4, 5, 7, 9, 12};
        const uint16_t mask = kScaleMask[scale];
        int count = 0; for (int i = 0; i < 12; ++i) if (mask & (1 << i)) ++count;
        if (count < 5) return (float)(baseSemi + fallback[interval]);
        int s = baseSemi, steps = degrees[interval];
        while (steps > 0) { ++s; const int pc = ((s % 12) + 12) % 12; if (mask & (1 << pc)) --steps; }
        return (float)s;
    }

    // REPEATER: four rhythm parts (the parent prime and its x3, x5, x7 products, the middle two
    // shifted by the child offsets). Each part has its own melodic sequence: one value per step,
    // updated when that part fires. Length (1-16) loops rhythm and melody together, so the four
    // sequences repeat exactly; Length 17 (Unlocked) keeps rewriting each value as it plays.
    int repLoopLen() const { const int l = getInt(kLength); return l >= 17 ? 16 : l; }
    int repLoopPos(long long step) const { const int L = repLoopLen(); return (int)(((step % L) + L) % L); }
    int repChild(int o) const
    {
        const int c = o == 1 ? effI(D_CHILD1) : (o == 2 ? effI(D_CHILD2) : (o == 3 ? getInt(kChild3) : 0));
        return std::max(0, std::min(15, c));
    }
    uint16_t repMask(int o) const
    {
        // 1-16: melodic phrases; 17-32: Numeric Repetitor-style prime rhythms and their x3/x5/x7 products
        const int p = std::max(0, std::min(31, effI(D_PATTERN) - 1));
        const uint16_t lead = p < 16 ? kMelodic[p] : kPrimes[(p - 16) * 2];
        const int ch = repChild(o);
        if (o == 0 || ch == 0) return p < 16 ? melodicPart(p, o) : product(kPrimes[(p - 16) * 2], o);
        uint16_t used = lead;
        for (int k = 1; k < o; ++k) if (repChild(k) != 0) used |= repMask(k);   // children interlock with each other too
        return childSpawn(lead, ch, used, p);
    }
    bool repFires(int o, int s) const { return (repMask(o) >> (s & 15)) & 1; }
    int repSemi(int o, int s)
    {
        const float range = eff(D_SPREAD) * 12.0f;
        const float du = eff(D_DOWNUP) * 0.01f;
        // an Echo child replays the lead's note from that many steps before (a canon)
        const int e = o > 0 ? childEcho(repChild(o)) : 0;
        const float v = e ? mel_[0][(s - e + 32) % repLoopLen()] : mel_[o][s];
        return quantise(v * range + du * range, getInt(kScale));
    }

    void stepRepeater(long long step)
    {
        const int s = repLoopPos(step);
        const bool unlocked = getInt(kLength) >= 17;
        bool fired[4];
        for (int o = 0; o < 4; ++o)
        {
            fired[o] = repFires(o, s);
            if (fired[o])
            {
                if (unlocked) mel_[o][s] = rng_.uni();
                cvSemi_[o] = (float)repSemi(o, s);
            }
        }

        const int scale = getInt(kScale);
        if (midiOn_)
            for (int o = 0; o < 4; ++o)
                if (fired[o])
                {
                    midiSeqOff(o);
                    const int n = std::max(0, std::min(127, (int)std::lround(root_ + intervalSemis((int)cvSemi_[o], 0, scale))));
                    midi_.noteOn(o, n, 100);
                    mOnAt_[o][n] = mClock_ + 1;
                    mSeqNote_[o] = n;
                    mSeqGate_[o] = std::max(1, (int)(stepSamples_ * get(kRepGate) * 0.01f));
                }
        const bool mono = getInt(kPlayMode) == 1;      // 1.4.1 MONO: one note at a time for all oscillators
        bool strike = false, monoTaken = false;
        for (int o = 0; o < 4; ++o)
        {
            const int b = kOut0 + o * 5;
            const int src = std::min(3, getInt(b)), dest = getInt(b + 1);
            if (dest >= 1 && dest <= 3)
            {
                if (fired[src])
                {
                    const float pitch = root_ + intervalSemis((int)cvSemi_[src], getInt(b + 4), scale);
                    if (mono)
                    {
                        // the routed sequences merge into one line; when two land on the same step,
                        // the earlier output (A before B before C) wins
                        if (!monoTaken) { noteA_ = noteB_ = noteC_ = pitch; monoTaken = true; }
                    }
                    else if (dest == 1) noteA_ = pitch; else if (dest == 2) noteB_ = pitch; else noteC_ = pitch;
                    strike = true;
                }
            }
            else if (dest > 3)
            {
                const float range = std::max(1.0f, eff(D_SPREAD) * 12.0f);
                outTarget_[o] = clampf(cvSemi_[src] / range, -1.0f, 1.0f);
            }
        }
        if (notesRouted())
        {
            if (mono) cAssigned_ = false;               // the SUB follows its oscillator in MONO
            else
            {
                if (!anyDest(2)) noteB_ = noteA_;
                cAssigned_ = anyDest(3);
            }
        }
        if (strike) { gate_ = true; trigEnv(); noteGateSamples_ = std::max(1, (int)(stepSamples_ * get(kRepGate) * 0.01f)); }
    }

    // ------------------------------------------------------------------ control rate
    void control(int frames)
    {
        const float dt = (float)frames / sr_;
        const bool playing = transport_.playing && transport_.ppqValid;
        const double bpm = (transport_.tempoValid && transport_.bpm > 1.0) ? transport_.bpm : 120.0;

        // SIGNS
        {
            const double rate = eff(D_SIGNS_RATE);
            if (getInt(kSignSync) == 1)
            {
                double beats = (bpm / 60.0) / rate;
                beats = std::exp2(std::round(std::log2(clampf((float)beats, 0.25f, 64.0f))));
                if (playing) signPhase_ = std::fmod(transport_.ppqPos / beats, 1.0);
                else signPhase_ += dt * (bpm / 60.0) / beats;
            }
            else signPhase_ += dt * rate;
            signPhase_ -= std::floor(signPhase_);
        }
        for (int g = 0; g < 4; ++g) tickFg(g, dt, bpm, playing);

        // REPEATER clock: 16th notes x the clock divider.
        {
            const float mul = kClockDivMul[std::max(0, std::min(8, effI(D_REP_CLOCK)))];
            const bool freeRun = false;          // 1.4.1: always follows the MPC clock (Rep Sync / Free BPM retired)
            const double bpmR = freeRun ? (double)get(kFreeBpm) : bpm;
            stepSamples_ = (float)(sr_ * 60.0 / bpmR / 4.0 / mul);
            double ppq = 0; bool run = true;
            const bool repOn = getBool(kRepOn);
            if (freeRun) { freePpq_ += dt * bpmR / 60.0; ppq = freePpq_; }
            else { run = playing; ppq = transport_.ppqPos; }
            run = run && repOn;            // 1.2.0: the REPEATER only plays when switched on
            if (run != repRunning_)
            {
                repRunning_ = run;
                if (!run)
                {
                    // Stopped: hand the oscillators back to the keys.
                    midiAllOff();
                    noteGateSamples_ = 0;
                    if (nHeld_ > 0) assignKeys();
                    else { gate_ = false; if (envStage_ == 1 || envStage_ == 2) envStage_ = 3; }
                }
            }
            if (run)
            {
                const long long step = (long long)std::floor(ppq * 4.0 * mul + 1e-6);
                if (step != repLastStep_) { repLastStep_ = step; stepRepeater(step); }
            }
            else repLastStep_ = -1;
        }
        mClock_ += frames;
        {
            const bool on = getBool(kMidiOut);
            if (on != midiOn_) { if (!on) midiAllOff(); midiOn_ = on; for (int& c : mCc_) c = -1; }
        }
        for (int o = 0; o < 4; ++o)
            if (mSeqGate_[o] > 0 && (mSeqGate_[o] -= frames) <= 0) midiSeqOff(o);
        if (midiOn_ && (mCcWait_ -= frames) <= 0)
        {
            mCcWait_ = (int)(sr_ * 0.004f);      // at most 250 updates a second for each CC
            const float sh = get(kSignShape) * 0.01f, sp = get(kSignSpread) * 0.01f * 0.125f;
            for (int k = 0; k < 12; ++k)
            {
                float v;
                if (k < 8) { float ph = (float)signPhase_ + (float)k * sp; ph -= std::floor(ph); v = signWave(ph, sh) * 0.5f + 0.5f; }
                else v = fg_[k - 8].level;
                const int c = std::max(0, std::min(127, (int)std::lround(v * 127.0f)));
                if (c != mCc_[k]) { midi_.cc(0, 20 + k, c); mCc_[k] = c; }
            }
        }
        if (noteGateSamples_ > 0)
        {
            noteGateSamples_ -= frames;
            if (noteGateSamples_ <= 0 && notesRouted()) { gate_ = false; if (envStage_ == 1 || envStage_ == 2) envStage_ = 3; }
        }
        for (int o = 0; o < 4; ++o)
        {
            const int b = kOut0 + o * 5;
            const float coef = getInt(b + 3) == 1 ? clampf(dt * 8.0f, 0.0f, 1.0f) : 1.0f;
            outVal_[o] += (outTarget_[o] - outVal_[o]) * coef;
        }

        // Gather modulation.
        float m[D_COUNT] = {0};
        const float depth = get(kSignDepth) * 0.01f;
        const float sgShape = get(kSignShape) * 0.01f, sgSpread = get(kSignSpread) * 0.01f * 0.125f;
        for (int l = 0; l < 8; ++l)
        {
            const int d = destOf(getInt(kLaneDest0 + l));
            if (d == D_OFF || d == D_FLT_MIX) continue;
            float ph = (float)signPhase_ + (float)l * sgSpread; ph -= std::floor(ph);
            m[d] += signWave(ph, sgShape) * depth * get(kLaneAmt0 + l) * 0.01f;
        }
        // 1.1.0 expression: Press To / Slide To
        {
            float pr = 0.0f, sl = 0.0f;
            if (mpeIn_.enabled())
            {
                for (int i = 0; i < nHeld_; ++i) pr = std::max(pr, mpeIn_.pressure(heldCh_[i]));
                pr = std::max(pr, mpeIn_.masterPressure());
                sl = nHeld_ > 0 ? mpeIn_.slide(heldCh_[nHeld_ - 1]) * 2.0f - 1.0f : 0.0f;
            }
            else
            {
                pr = chanPress_;
                for (int i = 0; i < nHeld_; ++i) pr = std::max(pr, polyPress_[held_[i] & 127]);
                sl = cc74_ * 2.0f - 1.0f;
            }
            if (mpeIn_.enabled())
            {
                const mpc::MpePerformance perf = mpePerformance();   // the MPE page's Press / Slide switches
                if (!perf.pressOn) pr = 0.0f;
                if (!perf.slideOn) sl = 0.0f;
            }
            const float k = clampf(dt * 30.0f, 0.0f, 1.0f);   // they arrive as steps
            press_ += (pr - press_) * k;
            slide_ += (sl - slide_) * k;
            const int pd = destOf(getInt(kPressDest)), sd = destOf(getInt(kSlideDest));
            if (pd != D_OFF && pd != D_FLT_MIX) m[pd] += press_ * get(kPressAmt) * 0.01f;
            if (sd != D_OFF && sd != D_FLT_MIX) m[sd] += slide_ * get(kSlideAmt) * 0.01f;
        }
        for (int s = 0; s < 4; ++s)
        {
            const int b = kRoute0 + s * 6;
            const int d = destOf(getInt(b));
            if (d == D_OFF || d == D_FLT_MIX) continue;
            const int mode = getInt(b + 1);
            float sum = 0, mx = 0;
            for (int g = 0; g < 4; ++g) { const float v = fg_[g].level * get(b + 2 + g) * 0.01f; sum += v; if (v > mx) mx = v; }
            m[d] += mode == 0 ? sum : (mode == 1 ? mx : -sum);
        }
        for (int o = 0; o < 4; ++o)
        {
            const int b = kOut0 + o * 5;
            const int d = getInt(b + 1);
            if (d <= 3) continue;
            const int dd = destOf(d - 3);
            if (dd == D_OFF || dd == D_FLT_MIX) continue;
            m[dd] += outVal_[o] * get(b + 2) * 0.01f;
        }
        // ADSR 1 -> cutoff by Filter Depth (Flt Env Depth); ADSR 2 is the VCA's (separate again since 1.1.6)
        for (int d = 0; d < D_COUNT; ++d) modNorm_[d] = m[d];     // so the envelopes read their own modulated values
        tickFltEnv(dt);
        m[D_CUTOFF] += fenv_ * eff(D_FLT_DEPTH) * 0.01f;
        for (int d = 0; d < D_COUNT; ++d) modNorm_[d] = m[d];
        syncLane();
        if ((dispWait_ -= frames) <= 0) { dispWait_ = (int)(0.1f * sr_); writeDisplays(); }

        const float rng = envRange();
        atkInc_ = 1.0f - std::exp(-kAtkK / std::max(1.0f, eff(D_VCA_ATK) * 0.001f * rng * sr_));
        decCoef_ = std::exp(-6.9f / std::max(1.0f, eff(D_VCA_DEC) * 0.001f * rng * sr_));
        relCoef_ = std::exp(-6.9f / std::max(1.0f, eff(D_VCA_REL) * 0.001f * rng * sr_));
        if ((ledWait_ -= frames) <= 0)
        {
            ledWait_ = (int)(sr_ / 30.0f);       // the LEDs follow the outputs at 30 Hz
            setView(kViewEnv1, std::lround(clampf(fenv_, 0.0f, 1.0f) * 16.0f) / 16.0f);
            setView(kViewEnv2, std::lround(clampf(env_, 0.0f, 1.0f) * 16.0f) / 16.0f);
            setView(kViewSignPos, std::floor(clampf((float)signPhase_, 0.0f, 0.9999f) * 32.0f) / 31.0f);
            setView(kViewMpe, mpe().enabled ? 1.0f : 0.0f);
            setView(kViewPress, std::lround(clampf(press_, 0.0f, 1.0f) * 16.0f) / 16.0f);
            setView(kViewSlide, std::lround(clampf(slide_ * 0.5f + 0.5f, 0.0f, 1.0f) * 16.0f) / 16.0f);
            for (int d = 0; d < D_COUNT; ++d)
            {
                // live rings: frame 0 while nothing moves the knob, else where it plays now (1..48)
                const int p = destParam_[d];
                float f = 0.0f;
                if (p >= 0 && std::fabs(modNorm_[d]) > 0.002f)
                    f = (1.0f + std::lround(clampf(getNormalised(p) + modNorm_[d], 0.0f, 1.0f) * 47.0f)) / 48.0f;
                setView(kViewRing0 + d, f);
            }
            const int hold = (int)(0.08f * sr_);
            for (int g = 0; g < 4; ++g)
            {
                FG& f = fg_[g];
                if (f.eor) { fgEorHold_[g] = hold; f.eor = false; } else if (fgEorHold_[g] > 0) fgEorHold_[g] -= (int)(sr_ / 30.0f);
                if (f.eoc) { fgEocHold_[g] = hold; f.eoc = false; } else if (fgEocHold_[g] > 0) fgEocHold_[g] -= (int)(sr_ / 30.0f);
                setView(kViewFgLed0 + g, ((fgEorHold_[g] > 0 ? 1 : 0) | (fgEocHold_[g] > 0 ? 2 : 0)) / 3.0f);
                setView(kViewFgPh0 + g, fgPhaseView(g));
            }
        }
        susLvl_ = eff(D_VCA_SUS) * 0.01f;
        signsRandom();
        if (!notesRouted() && nHeld_ > 0 && !gate_) { assignKeys(); gate_ = true; trigEnv(); }
    }

    // 1.4.0: the FGs are modelled as the analogue function-generator circuit (Maths / Serge DUSG style):
    // a capacitor integrator that a comparator with two thresholds flips between a rise current and a
    // fall current. The cap voltage IS the output; there is no phase ramp being shaped afterwards.
    //  - Response (Slope) is a property of the charge current, the same in both stages, as Vari-Response:
    //      LIN  constant current source                     |dv/dt| = 1
    //      LOG  RC charge toward a rail above the threshold  |dv/dt| = (Vt - v)   (fast at the bottom, eases into the top)
    //      EXP  regenerative current (proportional to v)     |dv/dt| = (v + v0)   (slow at the bottom, snaps at the top)
    //    and is solved in closed form, so a 1 ms rise is exact at any block size.
    //  - Rise/Fall set the time for one full 0..10 V traverse (the curve's constant is normalised to it).
    //  - A trigger during the fall starts the rise from wherever the cap is (no jump back to 0 V);
    //    a trigger during the rise is ignored, as the hardware's comparator is already latched high.
    //  - EOR/EOC come from the comparator. Each FG has its own timing-cap/threshold tolerance, and a
    //    little cycle-to-cycle threshold noise, both scaled by the Drift knob (free-running only).
    static float fgCurve(float slope) { const float a = std::fabs(slope); return a < 0.002f ? 0.0f : 0.04f / (a * a); }   // v0 (Vt-1): 0.04 at full
    // Normalised traverse time from 0 to v (0..1) for this response: also the display's playhead position.
    static float fgTimeTo(float v, float slope)
    {
        v = clampf(v, 0.0f, 1.0f);
        const float c = fgCurve(slope);
        if (c == 0.0f || c > 400.0f) return v;
        if (slope > 0) return std::log((v + c) / c) / std::log((1.0f + c) / c);
        return std::log((1.0f + c) / (1.0f + c - v)) / std::log((1.0f + c) / c);
    }
    // Move the cap from v for time t (in traverse units, 1 = one full stage) up (dir +1) or down (-1).
    static float fgMove(float v, float t, float slope, int dir)
    {
        const float c = fgCurve(slope);
        if (c == 0.0f || c > 400.0f) return v + dir * t;
        const float N = std::log((1.0f + c) / c), k = t * N;
        if (slope > 0) { const float u = v + c; return (dir > 0 ? u * std::exp(k) : u * std::exp(-k)) - c; }
        const float u = 1.0f + c - v; return 1.0f + c - (dir > 0 ? u * std::exp(-k) : u * std::exp(k));
    }

    void tickFg(int g, float dt, double bpm, bool playing)
    {
        FG& f = fg_[g];
        const int b = kFg0 + g * 5;
        float rise = get(b) * 0.001f, fall = get(b + 1) * 0.001f;
        const bool loop = getBool(b + 4);
        const float ratio = loop ? fgClockRatio(getInt(b + 3)) : 0.0f;   // CLOCK: looping generators only (as Mates 1.2)
        const float slope = get(b + 2) * 0.01f;
        const bool clocked = ratio > 0.0f;
        bool trig = false;
        if (clocked)
        {
            const double cyc = 1.0 / ratio;
            const double newPh = playing ? transport_.ppqPos / cyc : f.clockPh + dt * (bpm / 60.0) / cyc;
            if (std::floor(newPh) != std::floor(f.clockPh)) trig = true;
            f.clockPh = newPh;
            // the cycle fits just inside one clock period, then the comparator waits at 0 V for the next edge
            const float period = 0.995f * (float)(cyc * 60.0 / bpm);
            const float sum = rise + fall;
            rise = period * rise / sum; fall = period * fall / sum;
        }
        else
        {
            // component tolerance of this generator's timing caps (fixed), scaled by Drift
            const float dr = get(kDrift) * 0.01f;
            static const float kTol[4][2] = {{0.021f, -0.013f}, {-0.017f, 0.026f}, {0.008f, 0.019f}, {-0.024f, -0.006f}};
            rise *= 1.0f + kTol[g][0] * (0.25f + dr); fall *= 1.0f + kTol[g][1] * (0.25f + dr);
        }
        if (fgNoteTrig_[g])
        {
            fgNoteTrig_[g] = false;
            if (!loop || getBool(kFgRetrig0 + g)) trig = true;   // RETRIG: a looping FG rises again from where it is
        }
        if (loop && !clocked && f.stage == 0) f.stage = 1;      // CYCLE: the comparator feeds back to the trigger
        if (trig && f.stage != 1) f.stage = 1;                  // rising: ignored; falling or idle: rise from here

        float v = f.level, t = dt;
        for (int guard = 0; guard < 8 && t > 0.0f && f.stage != 0; ++guard)
        {
            const int dir = f.stage == 1 ? 1 : -1;
            const float T = std::max(0.0005f, dir > 0 ? rise : fall);
            const float thr = dir > 0 ? f.thrHi : 0.0f;
            // time (s) left to reach the comparator threshold from here, along this response
            const float left = T * std::fabs(fgTimeTo(std::min(thr, 1.0f), slope) - fgTimeTo(std::min(v, 1.0f), slope))
                               + (dir > 0 ? std::max(0.0f, thr - 1.0f) * T : 0.0f);
            if (t < left) { v = fgMove(v, t / T, slope, dir); t = 0.0f; break; }
            t -= left;
            v = thr;
            if (dir > 0) { f.stage = 2; f.eor = true; }
            else
            {
                f.eoc = true;
                f.stage = (loop && !clocked) ? 1 : 0;
                // a little comparator noise on the next top threshold when free-running
                const float dr = get(kDrift) * 0.01f;
                f.thrHi = 1.0f - std::fabs(rng_.bi()) * 0.003f * (0.2f + dr);
            }
        }
        f.level = clampf(v, 0.0f, 1.0f);
        f.ph = fgTimeTo(f.level, slope);     // the display's playhead: time-linear position along the curve
    }

    // ------------------------------------------------------------------ render
    void render(mpc::ProcessContext& ctx, int from, int to)
    {
        float* outL = ctx.outputs[0];
        float* outR = ctx.numOutputs > 1 ? ctx.outputs[1] : nullptr;
        while (from < to)
        {
            const int n = std::min(kCtrl, to - from);
            if (gate_ && !lastGate_) for (int g = 0; g < 4; ++g) fgNoteTrig_[g] = true;
            lastGate_ = gate_;
            control(n);
            renderChunk(outL + from, outR ? outR + from : nullptr, n);
            from += n;
        }
    }

    void renderChunk(float* L, float* R, int n)
    {
        const float sr2 = 2.0f * sr_;
        // ---- COSC constants
        const int octA = getInt(kOctA), octB = getInt(kOctB);
        const float tuneA = eff(D_TUNE_A), tuneB = eff(D_TUNE_B);
        const float pitchModA = modNorm_[D_PITCH_A] * 24.0f, pitchModB = modNorm_[D_PITCH_B] * 24.0f;
        const float fmBA = eff(D_FM_BA) * 0.01f, fmAB = eff(D_FM_AB) * 0.01f;
        const int fmModeA = getInt(kFmMode), fmModeB = getInt(kFmModeB);
        const bool expoA = fmModeA == 2, expoB = fmModeB == 2, tzA = fmModeA == 1, tzB = fmModeB == 1;
        const bool syncB = getInt(kSyncB) != 0;      // 1.3.7: B follows A (Sync A is retired)
        const float vcaDepth = 1.0f;     // 1.2.7: the VCA always opens fully (GATE / PLUCK / DRONE cover it)
        const float blend = clampf(eff(D_FOLD_A) * 0.01f, 0.0f, 1.0f);
        const float foldA = std::min(1.0f, 2.0f * (1.0f - blend)), foldB = std::min(1.0f, 2.0f * blend);   // centre: both at full
        const float fshape = clampf(eff(D_FOLD_B) * 0.01f, 0.0f, 1.0f);
        const float fgain = eff(D_FOLD_GAIN), sym = eff(D_SYMMETRY) * 0.01f;
        FoldK fk;
        fk.nvt = 0.03f * std::pow(5.0f, 1.0f - fshape);                  // junction knee: 0.15 round .. 0.03 sharp
        fk.inG = 0.9f + (fgain - 1.0f) * 1.25f;
        fk.sym = sym;
        const float pk = 0.67f + 0.26f * std::pow(fshape, 0.7f);       // the cascade's peak, for level
        fk.outG = 1.0f / pk;
        // one wave per oscillator since 1.1.4: it feeds both the mix and the wavefolder (the Fold Wave params are kept, unused)
        const float shTA = clampf(eff(D_SHAPE_A) * 0.04f, 0.0f, 4.0f), shTB = clampf(eff(D_SHAPE_B) * 0.04f, 0.0f, 4.0f);
        const float mixA = eff(D_MIX_A) * 0.01f, mixB = eff(D_MIX_B) * 0.01f, mixF = eff(D_MIX_FOLD) * 0.01f, mixS = eff(D_MIX_SUB) * 0.01f;
        // 1.4.1: each OSC MIX channel goes through the filter (on) or straight to the VCA (off)
        const float rA = getBool(kFltRoute0) ? 1.0f : 0.0f, rB = getBool(kFltRoute0 + 1) ? 1.0f : 0.0f;
        const float rF = getBool(kFltRoute0 + 2) ? 1.0f : 0.0f, rS = getBool(kFltRoute0 + 3) ? 1.0f : 0.0f;
        const bool anyBypass = rA * rB * rF * rS < 0.5f;
        const int subSrc = getInt(kSubSrc);
        const float subDiv = getInt(kSubOct) == 0 ? 0.5f : 0.25f;
        const int vcaMode = getInt(kVcaMode);

        const float dr = get(kDrift) * 0.01f;          // Drift: 10% is a warmed-up analogue synth
        if (++rndCount_ >= 8)
        {
            rndCount_ = 0;
            rndTA_ = rng_.bi(); rndTB_ = rng_.bi();
            driftTA_ = rng_.bi() * dr; driftTB_ = rng_.bi() * dr;
            if (rng_.uni() < 0.01f) boardTempT_ = rng_.bi() * (1.5f + 30.0f * dr);   // cents
        }
        rndA_ += (rndTA_ - rndA_) * 0.15f; rndB_ += (rndTB_ - rndB_) * 0.15f;
        driftA_ += (driftTA_ - driftA_) * 0.01f; driftB_ += (driftTB_ - driftB_) * 0.01f;
        boardTemp_ += (boardTempT_ - boardTemp_) * 0.0005f;
        const float jit = 0.0002f + 0.004f * dr;         // per-cycle period jitter (fraction)

        const bool keysPlay = !notesRouted();
        const float bA = keysPlay ? noteBend(chOf(noteA_)) : 0.0f, bB = keysPlay ? noteBend(chOf(noteB_)) : 0.0f;
        const float bC = keysPlay && cAssigned_ ? noteBend(chOf(noteC_)) : bA;
        const float mBend = mpeIn_.enabled() ? mpeIn_.masterBend() * 2.0f : bend_;
        float semA = noteA_ + 12.0f * (float)octA + tuneA + mBend + bA + pitchModA;
        float semB = noteB_ + 12.0f * (float)octB + tuneB + (syncB ? syncSweep(eff(D_FINE_B)) : eff(D_FINE_B) * 0.01f) + mBend + bB + pitchModB;
        const float fA0 = expoHz(coreA_, semA, driftA_ * 15.0f), fB0 = expoHz(coreB_, semB, driftB_ * 15.0f);
        const float fSub = cAssigned_ ? mpc::noteToHz(noteC_ + mBend + bC) * subDiv : 0.0f;
        const float incSub = clampf(fSub / sr2, 0.0f, 0.45f);
        const int subDivN = getInt(kSubOct) == 0 ? 1 : 2;   // resets per flip-flop toggle
        const float acCoef = 1.0f - std::exp(-kTwoPi * 8.0f / sr2);   // output coupling caps, ~8 Hz

        // ---- FLTR constants
        const float kt = clampf(eff(D_KEY_TRACK) * 0.5f, 0.0f, 1.0f);    // 0 / 50 / 100%
        const float fc = clampf(eff(D_CUTOFF) * semis(kt * (noteA_ - 60.0f)), 20.0f, 0.45f * sr_);
        const float res = eff(D_RES) * 0.01f;
        WaspK wk;
        wk.g = std::tan(kPi * std::min(fc, 0.42f * sr2) / sr2);
        // Res pot: damping from Q ~0.6 down to where the leaky integrators and the rails take over
        wk.k = 0.02f + 1.65f * std::pow(1.0f - res, 1.6f);
        wk.leak = 1.0f - 2.0f * wk.g / kWaspA / (1.0f + wk.g);
        wk.acC = 1.0f - std::exp(-kTwoPi * 20.0f / sr2);
        wk.dcC = 1.0f - std::exp(-kTwoPi * 6.0f / sr2);
        const float notchK = eff(D_NOTCH) * 0.01f;
        wk.notchN = notchK <= 0.001f ? 0.0f : std::exp2(-6.0f + 12.0f * notchK);
        wk.bp = getInt(kFltMode) == 1;
        const bool semOn = getInt(kFltModel) == 1;
        SemK sk;
        sk.g = wk.g;
        sk.k = semDamping(res);
        sk.mix = clampf(eff(D_NOTCH) * 0.01f, 0.0f, 1.0f);
        sk.dcC = 1.0f - std::exp(-kTwoPi * 5.0f / sr2);
        sk.bp = wk.bp;

        // ---- ECHO constants (Mimeophon behaviour)
        const bool echoOn = true;    // Echo On is kept as a parameter but ignored: Echo Mix 0 is dry
        const int zone = getInt(kZone);
        const float rateN = clampf(eff(D_ECHO_RATE) * 0.01f, 0.0f, 1.0f);
        // Skew: while on, Rate moves left and right in opposite directions; off keeps the skew.
        const bool skewOn = getBool(kSkew);
        if (skewOn && !skewWasOn_) skewR0_ = rateN - skewOffset_ * 0.5f;    // continue from the kept skew
        if (skewOn) skewOffset_ = 2.0f * (skewR0_ - rateN) + skewOffset_ * 0.0f;
        skewWasOn_ = skewOn;
        float rateR = clampf(rateN + skewOffset_, 0.0f, 1.0f);
        if (skewOn) rateR = clampf(2.0f * skewR0_ - rateN, 0.0f, 1.0f);
        float tl = zoneTime(zone, rateN), tr = zoneTime(zone, rateR);
        // uRate: zone 0 responds exponentially (1V/oct, ignores skew); others linearly, inverted on R by skew.
        const float ur = eff(D_URATE) * 0.01f;
        if (zone == 0) { tl *= std::exp2(-ur * 3.0f); tr *= std::exp2(-ur * 3.0f); }
        else
        {
            tl = std::max(0.0013f, tl * (1.0f - 0.6f * ur));
            tr = std::max(0.0013f, tr * (1.0f - 0.6f * ur * (skewOn || skewOffset_ != 0.0f ? -1.0f : 1.0f)));
        }
        const bool synced = getInt(kEchoSync) == 1;
        if (synced)
        {
            const double bpm = (transport_.tempoValid && transport_.bpm > 1.0) ? transport_.bpm : 120.0;
            const float beat = (float)(60.0 / bpm);
            auto snap = [&](float t) { return beat * std::exp2(std::round(std::log2(std::max(t, 0.0013f) / beat))); };
            tl = snap(tl); tr = snap(tr);
        }
        tl = std::min(tl, kMaxDelaySec - 0.1f) * sr_;
        tr = std::min(tr, kMaxDelaySec - 0.1f) * sr_;
        if (tapL_ < 0) { tapL_ = tl; tapR_ = tr; lastSyncL_ = tl; lastSyncR_ = tr; }
        if (synced && (tl != lastSyncL_ || tr != lastSyncR_) && xfade_ >= 1.0f)
        {
            // Clocked: a slew-less crossfade to the new multiple / division.
            oldTapL_ = tapL_; oldTapR_ = tapR_; tapL_ = tl; tapR_ = tr; xfade_ = 0.0f;
            lastSyncL_ = tl; lastSyncR_ = tr;
        }
        const float xfInc = 1.0f / (0.03f * sr_);
        const float slew = 1.0f - std::exp(-1.0f / (0.08f * sr_));   // Doppler glide in free mode

        const float rep = eff(D_REPEATS) * 0.01f;
        const float fb = 1.06f * std::pow(rep, 0.75f);                  // 1.0 (infinite) near 92%, beyond after
        const bool hold = getBool(kHold), flip = getBool(kFlip), ping = getBool(kPingPong);
        const float color = eff(D_COLOR) * 0.01f;
        // Colour model across the knob.
        const float lpHz = color < 0.25f ? lerpf(700.0f, 2800.0f, color / 0.25f)
                         : color < 0.5f ? lerpf(2800.0f, 6500.0f, (color - 0.25f) / 0.25f)
                         : color < 0.75f ? lerpf(6500.0f, 19000.0f, (color - 0.5f) / 0.25f)
                         : lerpf(19000.0f, 11000.0f, (color - 0.75f) / 0.25f);
        const float hpHz = color < 0.25f ? lerpf(220.0f, 60.0f, color / 0.25f)
                         : color < 0.75f ? lerpf(60.0f, 15.0f, (color - 0.25f) / 0.5f)
                         : lerpf(15.0f, 420.0f, (color - 0.75f) / 0.25f);
        const float drive = color < 0.75f ? lerpf(1.6f, 0.0f, color / 0.75f) : 0.0f;
        const float bits = color > 0.8f ? lerpf(2048.0f, 96.0f, (color - 0.8f) / 0.2f) : 0.0f;
        const int crushHold = color > 0.8f ? 1 + (int)((color - 0.8f) / 0.2f * 3.0f) : 1;
        const float lpA = 1.0f - std::exp(-kTwoPi * std::min(lpHz, 0.45f * sr_) / sr_);
        const float hpA = 1.0f - std::exp(-kTwoPi * hpHz / sr_);
        const float halo = eff(D_HALO) * 0.01f;
        const float emix = eff(D_ECHO_MIX) * 0.01f;
        const float dryG = std::cos(emix * kPi * 0.5f), wetG = std::sin(emix * kPi * 0.5f);
        const bool smallZone = zone <= 1;
        level_.setTarget(mpc::dsp::dbToGain(eff(D_LEVEL)));
        reverb_.setAmount(clampf(eff(D_REVERB) * 0.01f, 0.0f, 1.0f));
        const bool revOn = reverb_.active();
        const float echoLvl = clampf(get(kEchoLevel) * 0.01f, 0.0f, 1.0f);

        const int nbuf = (int)bufL_.size();
        static const int apLen[6] = {142, 107, 379, 277, 211, 331};
        const int haloStages = halo > 0.001f ? 2 + (int)(halo * 4.0f) : 0;

        for (int i = 0; i < n; ++i)
        {
            // ======== COSC at 2x
            float coscOut = 0.0f;
            const float vcaG = (1.0f - vcaDepth + vcaDepth * tickEnv(vcaMode)) * vel_;
            shA_ += (shTA - shA_) * 0.004f; shB_ += (shTB - shB_) * 0.004f;   // ~6 ms glide, no zipper
            for (int os = 0; os < 2; ++os)
            {
                float fA = fA0, fB = fB0;
                if (fmBA > 0) fA = expoA ? fA0 * std::exp2(fmBA * 3.0f * lastB_) : fA0 * (1.0f + fmBA * 2.0f * lastB_);
                if (fmAB > 0) fB = expoB ? fB0 * std::exp2(fmAB * 3.0f * lastA_) : fB0 * (1.0f + fmAB * 2.0f * lastA_);
                // LIN / EXP: a negative frequency folds back (the 3340 can only charge one way). TZ: the core reverses.
                const float incA = tzA ? clampf(fA / sr2, -0.45f, 0.45f) : clampf(std::fabs(fA) / sr2, 0.0f, 0.45f);
                const float incB = tzB ? clampf(fB / sr2, -0.45f, 0.45f) : clampf(std::fabs(fB) / sr2, 0.0f, 0.45f);
                const OscWaves wa = stepCore(coreA_, incA, jit, shapeWidth(shA_)), wb = stepCore(coreB_, incB, jit, shapeWidth(shB_));
                // 1.3.7 hard sync A -> B: A's reset restarts B's ramp at the same sub-sample point
                if (syncB && coreA_.wrapped && incA > 0.0f) coreB_.ph = std::min(0.999f, coreA_.ph * std::fabs(incB) / incA);
                else if (syncB && coreA_.wrapped && incA < 0.0f) coreB_.ph = 0.0f;     // TZ: A reset while running backwards
                lastA_ = wa.tri; lastB_ = wb.tri;
                float sub;
                if (cAssigned_)
                {
                    // NOTE C: the sub runs its own core at the routed note
                    phSub_ += incSub; if (phSub_ >= 1.0f) phSub_ -= 1.0f;
                    sub = (phSub_ < 0.5f ? 1.0f : -1.0f);
                    float p2 = phSub_ + 0.5f; if (p2 >= 1.0f) p2 -= 1.0f; sub += polyBlep(phSub_, incSub) - polyBlep(p2, incSub);
                }
                else
                {
                    // flip-flop clocked by the source core's reset, band-limited at the reset time
                    const Core3340& src = subSrc == 0 ? coreA_ : coreB_;
                    const float sinc = std::fabs(subSrc == 0 ? incA : incB);
                    if (src.wrapped && ++subCount_ >= subDivN) { subCount_ = 0; subFF_ = !subFF_; }
                    sub = subFF_ ? 1.0f : -1.0f;
                    if (src.ph < sinc && src.wrapped && subCount_ == 0) sub += (subFF_ ? 1.0f : -1.0f) * polyBlep(src.ph, sinc);
                    else if (src.ph > 1.0f - sinc && subCount_ == subDivN - 1) sub += (subFF_ ? -1.0f : 1.0f) * polyBlep(src.ph, sinc);
                }
                const float oa = shapeOut(wa, shA_), ob = shapeOut(wb, shB_);
                const float fin = oa * foldA + ob * foldB;
                const float fo = mixF > 0.0001f ? folder(fin, fk) * mixF : 0.0f;
                float s = (oa * mixA * rA + ob * mixB * rB + fo * rF + sub * mixS * rS) * 0.46f;
                // coupling capacitors, then the mixer's transistor stage: unity gain for small signals,
                // and it only rounds off when several full-level sources line up (1.1.9 headroom)
                acA_ += (s - acA_) * acCoef; s -= acA_;
                // (1.2.1) a DC-coupled single-transistor stage, as on 3340 voice boards: its exponential
                // V-I curve squashes one side of the wave before the other (2nd harmonic, the "weight"),
                // then the stage compresses softly as more faders come up
                s = s - 0.16f * s * s;
                s = tanhApprox(s * 1.25f) * (1.0f / 1.25f);
                // 1.4.1 the bypass bus: the channels switched off the filter get their own copy of the
                // mixer stage and meet the filtered signal at the VCA's input
                float sb = 0.0f;
                if (anyBypass)
                {
                    sb = (oa * mixA * (1.0f - rA) + ob * mixB * (1.0f - rB) + fo * (1.0f - rF) + sub * mixS * (1.0f - rS)) * 0.46f;
                    acB_ += (sb - acB_) * acCoef; sb -= acB_;
                    sb = sb - 0.16f * sb * sb;
                    sb = tanhApprox(sb * 1.25f) * (1.0f / 1.25f);
                }
                // OSC MIX -> FLTR -> VCA, at 2x so the filter's nonlinearities stay clean
                vcaS_ += (vcaG - vcaS_) * 0.02f;      // VCA CV smoothing: no steps when velocity jumps between notes
                s = vcaStep((semOn ? semStep(s, sk) : waspStep(s, wk)) * 1.32f + sb * kBypassGain, vcaS_);   // 1.3.7 YuSynth VCA
                coscOut = dec2_.process(dec1_.process(s));
            }

            // ======== VCA
            // ======== VCA and FLTR run inside the 2x loop above
            float x = coscOut;

            // ======== ECHO
            float yl = x, yr = x;
            if (echoOn)
            {
                if (!synced) { tapL_ += (tl - tapL_) * slew; tapR_ += (tr - tapR_) * slew; }
                float dl, dr;
                if (flip)
                {
                    // Reverse: in zones 0-1 the buffer flips about every 70 samples; above, two
                    // read heads sweep backwards over the repeat time, crossfaded. No Doppler.
                    const float win = smallZone ? 70.0f : std::max(64.0f, tapL_);
                    flipPh_ += 1.0f / win; if (flipPh_ >= 1.0f) flipPh_ -= 1.0f;
                    float p2 = flipPh_ + 0.5f; if (p2 >= 1.0f) p2 -= 1.0f;
                    const float g1 = 1.0f - std::fabs(2.0f * flipPh_ - 1.0f), g2 = 1.0f - std::fabs(2.0f * p2 - 1.0f);
                    const float baseL = std::max(2.0f, tapL_ - win), baseR = std::max(2.0f, tapR_ - win);
                    dl = rd(bufL_, baseL + 2.0f * flipPh_ * win) * g1 + rd(bufL_, baseL + 2.0f * p2 * win) * g2;
                    dr = rd(bufR_, baseR + 2.0f * flipPh_ * win) * g1 + rd(bufR_, baseR + 2.0f * p2 * win) * g2;
                }
                else
                {
                    dl = rd(bufL_, std::max(2.0f, tapL_));
                    dr = rd(bufR_, std::max(2.0f, tapR_));
                    if (xfade_ < 1.0f)
                    {
                        const float ol = rd(bufL_, std::max(2.0f, oldTapL_)), orr = rd(bufR_, std::max(2.0f, oldTapR_));
                        dl = ol + (dl - ol) * xfade_;
                        dr = orr + (dr - orr) * xfade_;
                        xfade_ += xfInc;
                    }
                }
                float wl = 0.0f, wr = 0.0f;
                if (hold)
                {
                    // Nothing enters or leaves the loop: the repeats keep cycling untouched.
                    // 1.3.7: a sample-exact copy over the loop length caught when Hold went on. Reading
                    // through the interpolator (as before) lost a little treble and level on every pass,
                    // so short zones faded out within seconds, and Rate / uRate moves piled up pass after pass.
                    if (!holdWas_)
                    {
                        holdLenL_ = std::max(2, std::min(nbuf - 1, (int)std::lround(tapL_)));
                        holdLenR_ = std::max(2, std::min(nbuf - 1, (int)std::lround(tapR_)));
                    }
                    int il = wpos_ - holdLenL_; if (il < 0) il += nbuf;
                    int ir = wpos_ - holdLenR_; if (ir < 0) ir += nbuf;
                    bufL_[(size_t)wpos_] = bufL_[(size_t)il];
                    bufR_[(size_t)wpos_] = bufR_[(size_t)ir];
                }
                else
                {
                    float fl = colorize(col_[0], dl, color, lpA, hpA, drive, crushHold, bits);
                    float fr = colorize(col_[1], dr, color, lpA, hpA, drive, crushHold, bits);
                    if (haloStages)
                    {
                        // Halo: lossless allpass diffusion in the loop plus an L/R rotation, so the
                        // repeats smear and spread without changing the loop gain.
                        const float g = 0.35f + 0.4f * halo;
                        for (int s = 0; s < haloStages; ++s)
                        {
                            fl = allpass(ap_[0], s, fl, apLen[s], g);
                            fr = allpass(ap_[1], s, fr, apLen[(s + 3) % 6], g);
                        }
                        ap_[0].idx = (ap_[0].idx + 1) & 1023; ap_[1].idx = (ap_[1].idx + 1) & 1023;
                        const float a = halo * 0.6f, c = std::cos(a), sn = std::sin(a);
                        const float l2 = c * fl + sn * fr, r2 = c * fr - sn * fl;
                        fl = l2; fr = r2;
                    }
                    if (fb > 1.0f) { fl = tanhApprox(fl * fb) ; fr = tanhApprox(fr * fb); }
                    else { fl *= fb; fr *= fb; }
                    // Ping-Pong swaps the left and right feedback paths.
                    if (ping) { const float t = fl; fl = fr; fr = t; }
                    // With Ping-Pong the input enters the left side only, so the repeats bounce.
                    if (ping) { wl = x * 1.4142f + fl; wr = fr; } else { wl = x + fl; wr = x + fr; }
                    // 1.3.7: the loop's write stage limits softly above 0.8 (ceiling 1.1), so playing into
                    // high or Beyond repeats saturates like tape instead of piling up towards the +-4 clip
                    wl = loopLimit(wl); wr = loopLimit(wr);
                    bufL_[(size_t)wpos_] = q16(wl);
                    bufR_[(size_t)wpos_] = q16(wr);
                }
                holdWas_ = hold;
                // 1.4.2: a held loop that was filled to the limiter's ceiling used to sit at full scale and
                // squash everything played over it. While HOLD is on, the loop's output level is levelled
                // to a -6 dB peak (slow peak follower, ~40 ms gain glide); the loop itself is untouched.
                if (hold)
                {
                    holdPk_ = std::max(std::max(std::fabs(dl), std::fabs(dr)), holdPk_ * holdPkDecay);
                    const float tgt = holdPk_ > 0.5f ? 0.5f / holdPk_ : 1.0f;
                    holdG_ += (tgt - holdG_) * holdGlide;
                }
                else { holdPk_ = 0.0f; holdG_ += (1.0f - holdG_) * holdGlide; }
                dl *= holdG_; dr *= holdG_;
                if (++wpos_ >= nbuf) wpos_ = 0;
                // 1.4.1: LEVEL sets the delay's own level; the reverb runs in parallel from the
                // dry signal (so LEVEL never changes it); MIX sets dry against wet for both
                float rl = 0.0f, rr = 0.0f;
                if (revOn) { rl = x; rr = x; reverb_.process(rl, rr); }
                yl = x * dryG + (dl * echoLvl + rl) * wetG;
                yr = x * dryG + (dr * echoLvl + rr) * wetG;
            }
            const float g = level_.process();
            if (std::fabs(yl) < 1e-20f) yl = 0.0f;      // flush decaying tails before they turn denormal
            if (std::fabs(yr) < 1e-20f) yr = 0.0f;
            L[i] = outClip(yl * g * 0.95f);
            if (R) R[i] = outClip(yr * g * 0.95f);
        }
    }

    // ------------------------------------------------------------------ presets
    void addPrograms()
    {
        // 1.4.1: keep the earlier presets sounding as tuned. Filter Sustain now defaults to full,
        // so a preset that never set it keeps 0. The reverb is now a parallel send inside ECHO's
        // MIX, so a preset that used Reverb gets enough MIX for it, with LEVEL trimmed so its
        // repeats stay where they were (or 0 if it had no echo).
        auto legacy = [](std::vector<float>& v, std::initializer_list<std::pair<int, float>> o)
        {
            bool sus = false, lvl = false;
            for (const auto& p : o) { sus |= p.first == kFltSus; lvl |= p.first == kEchoLevel; }
            if (!sus) v[(size_t)kFltSus] = 0.0f;
            if (lvl || v[(size_t)kReverb] <= 0.0f) return;
            const float m0 = v[(size_t)kEchoMix], m1 = std::max(m0, std::min(50.0f, 20.0f + 0.4f * v[(size_t)kReverb]));
            v[(size_t)kEchoMix] = m1;
            v[(size_t)kEchoLevel] = m0 <= 0.0f ? 0.0f : 100.0f * std::sin(m0 * 0.0157080f) / std::sin(m1 * 0.0157080f);
        };
        auto program = [this](const char* name, std::initializer_list<std::pair<int, float>> o)
        {
            std::vector<float> v((size_t)numParams());
            for (int i = 0; i < numParams(); ++i) v[(size_t)i] = param(i).def;
            for (const auto& p : o) v[(size_t)p.first] = p.second;
            addProgram(name, std::move(v));
        };
        // The key-played sounds keep the REPEATER's outputs unassigned.
        auto keys = [&](const char* name, std::initializer_list<std::pair<int, float>> o)
        {
            std::vector<float> v((size_t)numParams());
            for (int i = 0; i < numParams(); ++i) v[(size_t)i] = param(i).def;
            for (int r = 0; r < 4; ++r) v[(size_t)(kOut0 + r * 5 + 1)] = 0.0f;
            for (const auto& p : o) v[(size_t)p.first] = p.second;
            for (const auto& p : o) if (p.first == kDecay) v[(size_t)kRelease] = p.second;   // Decay was the release before 1.1.6
            legacy(v, o);
            addProgram(name, std::move(v));
        };
        // 1.3.2: presets in categories. The MPC lists programs as one flat list (VST2 has no
        // folders), so each name starts with its category and the list runs category by category.
        // Names stay within the MPC's 24 characters. "seq" presets turn the REPEATER on and use
        // its outputs (A Note A, B Note B, C Note C unless changed); "keys" presets leave them off.
        auto seq = [&](const char* name, std::initializer_list<std::pair<int, float>> o)
        {
            std::vector<float> v((size_t)numParams());
            for (int i = 0; i < numParams(); ++i) v[(size_t)i] = param(i).def;
            v[(size_t)kRepOn] = 1.0f;
            for (const auto& p : o) v[(size_t)p.first] = p.second;
            for (const auto& p : o) if (p.first == kDecay) { bool rel = false; for (const auto& q : o) rel |= q.first == kRelease; if (!rel) v[(size_t)kRelease] = p.second; }
            legacy(v, o);
            addProgram(name, std::move(v));
        };
        auto od = [](int d) { return 3.0f + choiceOf(d); };      // an Out Dest value for a modulation destination
        const int oB = kOut0 + 5, oC = kOut0 + 10, oD = kOut0 + 15;   // + 0 Src, 1 Dest, 2 Depth, 3 Shape, 4 Interval
        program("Init", {});

        // ---- ARP: one sequence on OSC A, quick notes
        seq("Arp: TZ Bells", {{kParent, 9}, {kScale, 1}, {kSpread, 1.25f}, {oB + 4, 1}, {oC + 4, 3},
                              {kShapeA, 0}, {kShapeB, 0}, {kOctB, 1}, {kFmModeB, 1}, {kFmAB, 45}, {kFmMode, 1}, {kFmBA, 18},
                              {kMixA, 45}, {kMixB, 55}, {kMixFold, 0}, {kVcaMode, 1}, {kDecay, 1400},
                              {kCutoff, 6000}, {kRes, 10}, {kEchoMix, 32}, {kZone, 5}, {kHalo, 50}, {kEchoSync, 1}, {kReverb, 35},
                              {kLaneDest0, choiceOf(D_FM_AB)}, {kLaneAmt0, 30}, {kSignRate, 0.12f}});
        seq("Arp: SEM Up", {{kParent, 2}, {kLength, 8}, {kScale, 2}, {kSpread, 2.0f}, {kDownUp, 60}, {kRepClock, 6},
                            {oB + 1, 0}, {oC + 1, 0}, {kShapeA, 70}, {kMixA, 80}, {kMixB, 0}, {kMixFold, 0},
                            {kCutoff, 1400}, {kRes, 55}, {kFltEnvAmt, 45}, {kFltDec, 160}, {kVcaMode, 1}, {kDecay, 220},
                            {kEchoMix, 28}, {kEchoSync, 1}, {kRepeats, 50}, {kReverb, 20}, {kKeyTrack, 2},
                            {kFg0 + 5, 1}, {kFg0 + 5 + 1, 600}, {kFg0 + 5 + 3, 4}, {kFg0 + 5 + 4, 1}, {kRoute0 + 6, choiceOf(D_RES)}, {kRoute0 + 6 + 3, 25}});
        seq("Arp: Fold Steps", {{kParent, 6}, {kLength, 12}, {kScale, 5}, {kSpread, 1.5f}, {oB + 1, 0}, {oC + 1, 0},
                                {kMixA, 10}, {kMixB, 0}, {kMixFold, 90}, {kFoldGain, 3.0f}, {kFoldB, 60},
                                {kVcaMode, 1}, {kDecay, 260}, {kCutoff, 5000}, {kRes, 25},
                                {kLaneDest0, choiceOf(D_FOLD_GAIN)}, {kLaneAmt0, 35}, {kSignRate, 0.2f}, {kChild1, 3}, {kReverb, 25},
                                {kFltModel, 0}, {kSymmetry, 30}});
        seq("Arp: Penta Glass", {{kParent, 12}, {kScale, 3}, {kSpread, 2.5f}, {kRepClock, 7}, {oB + 1, 0}, {oC + 1, 0},
                                 {kShapeA, 15}, {kMixA, 70}, {kMixB, 0}, {kMixFold, 20}, {kFoldGain, 1.6f}, {kVcaMode, 1},
                                 {kDecay, 180}, {kCutoff, 7000}, {kEchoMix, 40}, {kZone, 4}, {kPingPong, 1}, {kEchoSync, 1}, {kReverb, 45},
                                 {kDownUp, 50}, {kEnvRange, 0}});

        // 1.4.1: two children woven through the lead, each on its own oscillator (paraphonic)
        seq("Arp: Weave Pair", {{kParent, 6}, {kScale, 3}, {kSpread, 1.5f}, {kChild1, 9}, {kChild2, 12}, {oC + 4, 2},
                                {kShapeA, 10}, {kShapeB, 30}, {kOctB, 1}, {kMixA, 55}, {kMixB, 45}, {kMixFold, 0}, {kMixSub, 0},
                                {kVcaMode, 1}, {kDecay, 380}, {kCutoff, 4200}, {kRes, 20}, {kFltSus, 0}, {kFltEnvAmt, 20}, {kFltDec, 250},
                                {kEchoMix, 40}, {kEchoLevel, 55}, {kEchoSync, 1}, {kZone, 4}, {kPingPong, 1}, {kReverb, 40}});

        // ---- BASS (played from the pads)
        keys("Bass: Wasp", {{kOctA, -1}, {kOctB, -1}, {kTuneB, 0.07f}, {kShapeA, 50}, {kShapeB, 75}, {kMixA, 70}, {kMixB, 50},
                            {kMixFold, 0}, {kMixSub, 60}, {kCutoff, 400}, {kRes, 60}, {kNotch, 35}, {kDecay, 250},
                            {kRoute0, choiceOf(D_CUTOFF)}, {kRoute0 + 2, 45}, {kFg0, 2}, {kFg0 + 1, 220}, {kEchoMix, 0},
                            {kFltModel, 0}, {kKeyTrack, 1}, {kFg0 + 4, 1}, {kFg0 + 3, 0}});
        keys("Bass: SEM Sub", {{kOctA, -1}, {kShapeA, 60}, {kMixA, 70}, {kMixB, 0}, {kMixFold, 0}, {kMixSub, 80},
                               {kCutoff, 300}, {kRes, 30}, {kFltEnvAmt, 50}, {kFltDec, 260}, {kSustain, 80}, {kRelease, 120},
                               {kSubOct, 1}, {kKeyTrack, 2}, {kTuneA, -0.05f}});
        keys("Bass: Fold Growl", {{kOctA, -1}, {kOctB, -1}, {kMixA, 30}, {kMixB, 0}, {kMixFold, 80}, {kMixSub, 50},
                                  {kFoldGain, 4.5f}, {kFoldB, 80}, {kSymmetry, 20}, {kCutoff, 700}, {kRes, 40},
                                  {kFltEnvAmt, 40}, {kFltDec, 300}, {kFg0 + 4, 1}, {kFg0 + 3, 5}, {kFgRetrig0, 1},
                                  {kRoute0, choiceOf(D_FOLD_GAIN)}, {kRoute0 + 2, 25}, {kFg0, 100}, {kFltModel, 0}});
        keys("Bass: TZ Rubber", {{kOctA, -1}, {kOctB, -1}, {kShapeA, 0}, {kShapeB, 0}, {kFmMode, 1}, {kFmBA, 40},
                                 {kMixA, 85}, {kMixB, 0}, {kMixFold, 0}, {kMixSub, 40}, {kCutoff, 900}, {kRes, 20},
                                 {kVcaMode, 1}, {kDecay, 420}, {kFltEnvAmt, 30},
                                 {kFg0 + 1, 350}, {kFg0 + 2, 40}, {kRoute0, choiceOf(D_FM_BA)}, {kRoute0 + 2, 45}});

        // ---- BASS SEQ
        seq("Bass Seq: SEM Pulse", {{kParent, 5}, {kLength, 8}, {kScale, 2}, {kSpread, 0.75f}, {oB + 1, 0}, {oC + 1, 0},
                                    {kOctA, -1}, {kShapeA, 72}, {kMixA, 80}, {kMixB, 0}, {kMixFold, 0}, {kMixSub, 55},
                                    {kCutoff, 420}, {kRes, 62}, {kFltEnvAmt, 55}, {kFltDec, 220}, {kDecay, 260}, {kSustain, 40},
                                    {kFg0 + 3, 2}, {kFg0 + 4, 1}, {kFg0, 100}, {kFg0 + 1, 800}, {kRoute0, choiceOf(D_CUTOFF)}, {kRoute0 + 2, 22},
                                    {kSubOct, 1}, {kReverb, 10}});
        seq("Bass Seq: Dub", {{kParent, 25}, {kScale, 4}, {kSpread, 0.5f}, {oB + 1, od(D_REPEATS)}, {oB + 2, 40}, {oC + 1, 0},
                              {oD + 1, od(D_CHILD2)}, {oD + 2, 50}, {kOctA, -1},
                              {kShapeA, 85}, {kMixA, 70}, {kMixB, 0}, {kMixFold, 0}, {kMixSub, 40}, {kVcaMode, 1}, {kDecay, 220},
                              {kCutoff, 900}, {kRes, 50}, {kFltEnvAmt, 40}, {kEchoMix, 50}, {kEchoSync, 1}, {kZone, 3}, {kColor, 30},
                              {kReverb, 30}, {kHalo, 35}, {kLaneDest0, choiceOf(D_COLOR)}, {kLaneAmt0, 30}, {kSignRate, 0.1f}, {kSignSync, 1}});
        seq("Bass Seq: Acid Wasp", {{kParent, 19}, {kLength, 16}, {kScale, 2}, {kSpread, 1.0f}, {oB + 1, od(D_CUTOFF)}, {oB + 2, 55},
                                    {oC + 1, od(D_RES)}, {oC + 2, 30}, {kOctA, -1}, {kShapeA, 70}, {kMixA, 85}, {kMixB, 0}, {kMixFold, 0},
                                    {kFltModel, 0}, {kCutoff, 350}, {kRes, 75}, {kFltEnvAmt, 60}, {kFltDec, 180}, {kVcaMode, 1}, {kDecay, 200},
                                    {kEnvRange, 0}, {kKeyTrack, 1}, {kEchoMix, 18}, {kEchoSync, 1}, {kZone, 3}});
        seq("Bass Seq: Prime", {{kParent, 27}, {kScale, 0}, {kSpread, 1.0f}, {oB + 1, 0}, {oC + 1, 3}, {oC + 4, 5},
                                {kOctA, -1}, {kOctB, -2}, {kShapeA, 55}, {kMixA, 60}, {kMixB, 0}, {kMixFold, 30}, {kMixSub, 50},
                                {kCutoff, 600}, {kRes, 35}, {kFltEnvAmt, 35}, {kVcaMode, 1}, {kDecay, 300}, {kChild1, 5}, {kChild2, 11}, {kSubSrc, 1}});

        // 1.4.1: the SUB skips the filter and plays its own lane (Seq 4, Child C) under a resonant filtered line
        seq("Bass Seq: Clean Sub", {{kParent, 5}, {kLength, 16}, {kScale, 2}, {kSpread, 1.0f}, {oB + 1, 0},
                                    {oC, 3}, {oC + 4, 0}, {kChild3, 6}, {kFltRoute0 + 3, 0}, {kSubOct, 0},
                                    {kOctA, -1}, {kShapeA, 72}, {kMixA, 75}, {kMixB, 0}, {kMixFold, 0}, {kMixSub, 70},
                                    {kFltModel, 0}, {kCutoff, 500}, {kRes, 70}, {kFltEnvAmt, 55}, {kFltSus, 0}, {kFltDec, 160},
                                    {kVcaMode, 1}, {kDecay, 240}, {kEchoMix, 0}});

        // ---- LEAD (played from the pads)
        keys("Lead: Fold", {{kFoldA, 30}, {kFoldB, 60}, {kFoldGain, 3.5f}, {kMixA, 10}, {kMixB, 0}, {kMixFold, 90},
                            {kCutoff, 4000}, {kRes, 30}, {kLaneDest0, choiceOf(D_FOLD_GAIN)}, {kLaneAmt0, 40}, {kSignRate, 0.3f},
                            {kFmMode, 1}, {kFmBA, 15}, {kLaneDest0 + 1, choiceOf(D_SYMMETRY)}, {kLaneAmt0 + 1, 35}, {kReverb, 20}});
        keys("Lead: Echo Pluck", {{kVcaMode, 1}, {kDecay, 180}, {kShapeA, 75}, {kMixA, 60}, {kMixB, 0}, {kMixFold, 30},
                                  {kCutoff, 3000}, {kEchoMix, 45}, {kRepeats, 60}, {kZone, 3}, {kSkew, 1}, {kPingPong, 1}, {kColor, 30}, {kReverb, 30},
                                  {kHalo, 30}});
        keys("Lead: FG Wobble", {{kSyncB, 1}, {kFineB, -30}, {kFmAB, 22}, {kFmModeB, 2}, {kShapeB, 70}, {kShapeA, 30}, {kOctA, -1},
                                 {kMixB, 80}, {kMixA, 0}, {kMixFold, 20}, {kCutoff, 900}, {kRes, 45},
                                 {kFg0 + 3, 5}, {kFg0 + 4, 1}, {kFgRetrig0, 1}, {kRoute0, choiceOf(D_CUTOFF)}, {kRoute0 + 2, 45},
                                 {kFg0 + 5 + 3, 2}, {kFg0 + 5 + 4, 1}, {kRoute0 + 6, choiceOf(D_FINE_B)}, {kRoute0 + 6 + 3, 25}, {kEchoMix, 20},
                                 {kFg0, 100}, {kFg0 + 5, 100}, {kFltModel, 0}, {kReverb, 15}});
        keys("Lead: Sync Scream", {{kSyncB, 1}, {kFineB, -50}, {kOctA, -1}, {kShapeB, 65}, {kMixB, 90}, {kMixA, 0}, {kMixFold, 0},
                                   {kCutoff, 2500}, {kRes, 35}, {kFg0, 5}, {kFg0 + 1, 900}, {kRoute0, choiceOf(D_FINE_B)}, {kRoute0 + 2, 60},
                                   {kEchoMix, 25}, {kEchoSync, 1}, {kReverb, 20}, {kFmModeB, 1}, {kFmAB, 15}, {kKeyTrack, 2}});

        // ---- LEAD SEQ
        seq("Lead Seq: Pattern Morph", {{kParent, 3}, {kScale, 5}, {oC + 4, 3},
                                        {kFg0 + 3, 1}, {kFg0 + 4, 1}, {kFg0, 3000}, {kFg0 + 1, 3000},
                                        {kRoute0, choiceOf(D_PATTERN)}, {kRoute0 + 2, 30},
                                        {kLaneDest0, choiceOf(D_CHILD1)}, {kLaneAmt0, 60}, {kSignRate, 0.05f}, {kSignDepth, 60},
                                        {kShapeA, 40}, {kShapeB, 60}, {kMixA, 50}, {kMixB, 40}, {kMixFold, 15},
                                        {kCutoff, 2200}, {kRes, 35}, {kEchoMix, 25}, {kEchoSync, 1}, {kReverb, 25}, {kLaneDest0 + 1, choiceOf(D_CHILD2)}, {kLaneAmt0 + 1, 45}});
        seq("Lead Seq: Answer", {{kParent, 7}, {kScale, 1}, {kSpread, 1.5f}, {oC + 1, 0},
                                 {kShapeA, 60}, {kShapeB, 30}, {kOctB, 1}, {kMixA, 60}, {kMixB, 45}, {kMixFold, 0},
                                 {kCutoff, 3200}, {kRes, 30}, {kVcaMode, 1}, {kDecay, 350}, {kEchoMix, 30}, {kEchoSync, 1}, {kReverb, 25},
                                 {kDownUp, 35}, {kChild1, 2}, {kSyncB, 1}, {kFineB, -20}, {kShapeB, 45}});
        seq("Lead Seq: Fold Line", {{kParent, 14}, {kScale, 2}, {kSpread, 1.25f}, {oB + 1, od(D_FOLD_B)}, {oB + 2, 50},
                                    {oC + 1, 0}, {kMixA, 15}, {kMixB, 0}, {kMixFold, 85}, {kFoldGain, 3.2f},
                                    {kCutoff, 4500}, {kVcaMode, 1}, {kDecay, 300}, {kEchoMix, 22}, {kReverb, 20},
                                    {kLaneDest0, choiceOf(D_SYMMETRY)}, {kLaneAmt0, 40}, {kLaneDest0 + 1, choiceOf(D_FOLD_B)}, {kLaneAmt0 + 1, 40},
                                    {kSignsRandN, 1}, {kSignRate, 0.25f}, {kSignSync, 1}});

        // 1.4.1: MONO. Seq 1 and its Echo +3 child merge into one line (a canon on a single voice)
        seq("Lead Seq: Mono Canon", {{kPlayMode, 1}, {kParent, 9}, {kScale, 5}, {kSpread, 1.25f}, {kChild1, 3}, {oC + 1, 0},
                                     {kShapeA, 65}, {kShapeB, 65}, {kTuneB, 0.08f}, {kMixA, 60}, {kMixB, 50}, {kMixFold, 0}, {kMixSub, 30},
                                     {kCutoff, 1800}, {kRes, 40}, {kFltEnvAmt, 35}, {kFltSus, 30}, {kFltDec, 300},
                                     {kVcaMode, 0}, {kSustain, 80}, {kRelease, 160},
                                     {kEchoMix, 35}, {kEchoLevel, 60}, {kEchoSync, 1}, {kZone, 3}, {kReverb, 30}});

        // 1.3.9: hard sync with the follower's sweep played by output B
        seq("Lead Seq: Sync Sweep", {{kParent, 11}, {kScale, 2}, {kSpread, 1.0f}, {kSyncB, 1}, {kFineB, -50}, {kOctA, -1},
                                     {kShapeA, 50}, {kShapeB, 60}, {kMixA, 10}, {kMixB, 85}, {kMixFold, 0},
                                     {oB + 1, od(D_FINE_B)}, {oB + 2, 60}, {oC + 1, 0},
                                     {kFg0 + 1, 500}, {kFg0 + 2, 50}, {kRoute0, choiceOf(D_CUTOFF)}, {kRoute0 + 2, 35},
                                     {kCutoff, 1500}, {kRes, 40}, {kVcaMode, 1}, {kDecay, 380}, {kEchoMix, 25}, {kEchoSync, 1},
                                     {kReverb, 20}});

        // ---- PAD (played from the pads; slow VCA)
        keys("Pad: SEM Strings", {{kAttack, 600}, {kRelease, 1800}, {kShapeA, 70}, {kShapeB, 70}, {kTuneB, 0.1f},
                                  {kMixA, 60}, {kMixB, 60}, {kMixFold, 0}, {kCutoff, 1800}, {kRes, 20},
                                  {kLaneDest0, choiceOf(D_SHAPE_A)}, {kLaneAmt0, 25}, {kLaneDest0 + 1, choiceOf(D_SHAPE_B)}, {kLaneAmt0 + 1, 25},
                                  {kSignRate, 0.15f}, {kEchoMix, 30}, {kHalo, 60}, {kZone, 5}, {kReverb, 45}, {kFltAtk, 400}, {kFltSus, 60}, {kFltEnvAmt, 25}});
        keys("Pad: Shape Choir", {{kAttack, 900}, {kRelease, 2500}, {kShapeA, 20}, {kShapeB, 40}, {kOctB, 1},
                                  {kMixA, 60}, {kMixB, 40}, {kMixFold, 20}, {kFltMode, 1}, {kCutoff, 1200}, {kRes, 45},
                                  {kSignRate, 0.08f}, {kLaneDest0, choiceOf(D_CUTOFF)}, {kLaneAmt0, 30}, {kEchoMix, 35}, {kHalo, 70}, {kReverb, 55},
                                  {kFltModel, 0}, {kEnvRange, 2}, {kAttack, 400}, {kRelease, 900}});
        keys("Pad: Wide Echo", {{kAttack, 400}, {kRelease, 3000}, {kShapeA, 50}, {kShapeB, 75}, {kTuneB, 0.07f},
                                {kMixA, 50}, {kMixB, 50}, {kMixFold, 10}, {kCutoff, 2400}, {kEchoMix, 55}, {kRepeats, 70},
                                {kSkew, 1}, {kPingPong, 1}, {kHalo, 80}, {kZone, 6}, {kReverb, 40}, {kTuneA, -0.06f}, {kSubSrc, 1}, {kMixSub, 20}});

        // 1.3.9: the four FGs on their default routes (OSC MIX A, B, Fold, Sub), looping at different clocks
        keys("Pad: FG Mix Morph", {{kAttack, 500}, {kRelease, 2200}, {kShapeA, 55}, {kShapeB, 80}, {kOctB, 1}, {kTuneB, 0.05f},
                                   {kMixA, 25}, {kMixB, 25}, {kMixFold, 15}, {kMixSub, 10}, {kFoldGain, 2.5f},
                                   {kFg0, 1500}, {kFg0 + 1, 1500}, {kFg0 + 3, 1}, {kFg0 + 4, 1},
                                   {kFg0 + 5, 2400}, {kFg0 + 5 + 1, 900}, {kFg0 + 5 + 3, 2}, {kFg0 + 5 + 4, 1},
                                   {kFg0 + 10, 600}, {kFg0 + 10 + 1, 2600}, {kFg0 + 10 + 3, 3}, {kFg0 + 10 + 4, 1},
                                   {kFg0 + 15, 3000}, {kFg0 + 15 + 1, 3000}, {kFg0 + 15 + 3, 1}, {kFg0 + 15 + 4, 1},
                                   {kRoute0 + 2, 45}, {kRoute0 + 6 + 3, 45}, {kRoute0 + 12 + 4, 50}, {kRoute0 + 18 + 5, 35},
                                   {kCutoff, 2000}, {kRes, 25}, {kEchoMix, 30}, {kHalo, 60}, {kZone, 5}, {kReverb, 50}});

        // 1.4.1: mostly reverb (ECHO MIX high, delay LEVEL low), filter envelope held open
        keys("Pad: Verb Bloom", {{kAttack, 800}, {kRelease, 3000}, {kShapeA, 45}, {kShapeB, 70}, {kTuneB, 0.06f}, {kOctB, 1},
                                 {kMixA, 50}, {kMixB, 40}, {kMixFold, 10}, {kMixSub, 20}, {kFltRoute0 + 3, 0},
                                 {kCutoff, 1400}, {kRes, 30}, {kFltAtk, 1500}, {kFltSus, 100}, {kFltEnvAmt, 35},
                                 {kEchoMix, 65}, {kEchoLevel, 25}, {kZone, 5}, {kHalo, 60}, {kReverb, 85}});

        // ---- PAD SEQ (chords from the sequences)
        seq("Pad Seq: Para Chords", {{kLength, 8}, {kMixA, 50}, {kMixB, 50}, {kMixFold, 20}, {kMixSub, 40}, {kVcaMode, 1},
                                     {kDecay, 900}, {kSpread, 1.0f}, {kParent, 3}, {kEchoMix, 35}, {kRepeats, 55}, {kEchoSync, 1},
                                     {oC + 4, 2}, {kReverb, 30}, {kLaneDest0, choiceOf(D_SHAPE_A)}, {kLaneAmt0, 25}, {kLaneDest0 + 1, choiceOf(D_SHAPE_B)},
                                     {kLaneAmt0 + 1, 25}, {kSignRate, 0.1f}});
        seq("Pad Seq: Drift Chords", {{kParent, 10}, {kRepClock, 4}, {kScale, 5}, {oB + 4, 1}, {oC + 4, 3},
                                      {kAttack, 300}, {kRelease, 1500}, {kShapeA, 60}, {kShapeB, 60}, {kMixA, 50}, {kMixB, 50},
                                      {kMixSub, 30}, {kCutoff, 1600}, {kRes, 25}, {kEchoMix, 40}, {kHalo, 60}, {kDrift, 40}, {kReverb, 50},
                                      {kLaneDest0, choiceOf(D_FINE_B)}, {kLaneAmt0, 12}, {kSignRate, 0.06f}, {kChild1, 4}});
        seq("Pad Seq: Minor Stack", {{kParent, 4}, {kRepClock, 3}, {kScale, 2}, {kSpread, 0.75f}, {oB + 4, 1}, {oC + 4, 4},
                                     {kAttack, 500}, {kRelease, 2000}, {kShapeA, 45}, {kShapeB, 70}, {kMixA, 50}, {kMixB, 50},
                                     {kCutoff, 1300}, {kRes, 30}, {kNotch, 20}, {kEchoMix, 45}, {kZone, 6}, {kReverb, 45}, {kFltModel, 0}, {kKeyTrack, 1}});

        // ---- SOUNDSCAPE (drones and slow motion)
        keys("Scape: Signs Drift", {{kVcaMode, 2}, {kSignRate, 0.08f}, {kSignDepth, 70},
                                    {kLaneDest0, choiceOf(D_CUTOFF)}, {kLaneDest0 + 1, choiceOf(D_FOLD_A)}, {kLaneDest0 + 2, choiceOf(D_FOLD_B)},
                                    {kLaneDest0 + 3, choiceOf(D_NOTCH)}, {kLaneDest0 + 4, choiceOf(D_URATE)}, {kLaneAmt0, 40}, {kLaneAmt0 + 1, 50},
                                    {kLaneAmt0 + 2, 50}, {kLaneAmt0 + 3, 60}, {kLaneAmt0 + 4, 15},
                                    {kCutoff, 1200}, {kRes, 45}, {kEchoMix, 40}, {kZone, 4}, {kHalo, 60}, {kColor, 50}, {kReverb, 50},
                                    {kLaneDest0 + 5, choiceOf(D_REVERB)}, {kLaneAmt0 + 5, 40}, {kSignsRandN, 4}});
        keys("Scape: Notch Drone", {{kVcaMode, 2}, {kShapeA, 60}, {kShapeB, 80}, {kTuneB, 0.12f}, {kMixA, 50}, {kMixB, 50},
                                    {kMixSub, 30}, {kCutoff, 1100}, {kRes, 55}, {kNotch, 50}, {kSignRate, 0.04f}, {kSignDepth, 70},
                                    {kLaneDest0, choiceOf(D_NOTCH)}, {kLaneAmt0, 45}, {kLaneDest0 + 1, choiceOf(D_SHAPE_A)}, {kLaneAmt0 + 1, 50},
                                    {kLaneDest0 + 2, choiceOf(D_SHAPE_B)}, {kLaneAmt0 + 2, 50}, {kLaneDest0 + 3, choiceOf(D_CUTOFF)}, {kLaneAmt0 + 3, 30},
                                    {kEchoMix, 40}, {kZone, 6}, {kHalo, 70}, {kRepeats, 65}, {kReverb, 55}, {kFltModel, 1}});
        keys("Scape: Halo Field", {{kVcaMode, 2}, {kShapeA, 10}, {kShapeB, 20}, {kOctB, 1}, {kFmMode, 1}, {kFmBA, 12},
                                   {kMixA, 50}, {kMixB, 40}, {kMixFold, 0}, {kCutoff, 2600}, {kEchoMix, 70}, {kRepeats, 85},
                                   {kHalo, 100}, {kZone, 7}, {kSignRate, 0.03f}, {kLaneDest0, choiceOf(D_FM_BA)}, {kLaneAmt0, 30},
                                   {kLaneDest0 + 1, choiceOf(D_ECHO_RATE)}, {kLaneAmt0 + 1, 10}, {kReverb, 62}, {kFmModeB, 1}, {kFmAB, 10}});
        keys("Scape: Folding Sea", {{kVcaMode, 2}, {kMixA, 0}, {kMixB, 0}, {kMixFold, 70}, {kMixSub, 20}, {kFoldGain, 2.5f},
                                    {kCutoff, 1500}, {kRes, 40}, {kFg0, 4000}, {kFg0 + 1, 5000}, {kFg0 + 4, 1},
                                    {kRoute0, choiceOf(D_FOLD_GAIN)}, {kRoute0 + 2, 40}, {kFg0 + 5, 6000}, {kFg0 + 5 + 1, 3000}, {kFg0 + 5 + 4, 1},
                                    {kRoute0 + 6, choiceOf(D_SYMMETRY)}, {kRoute0 + 6 + 3, 50}, {kEchoMix, 45}, {kHalo, 50}, {kReverb, 60},
                                    {kFg0 + 10, 3000}, {kFg0 + 10 + 1, 7000}, {kFg0 + 10 + 4, 1}, {kRoute0 + 12 + 4, 35}});

        // ---- MODULAR PERCUSSION
        keys("Perc: Karplus Zone", {{kVcaMode, 1}, {kDecay, 30}, {kShapeA, 25}, {kMixA, 80}, {kMixFold, 0}, {kMixB, 0},
                                    {kZone, 0}, {kEchoRate, 40}, {kEchoMix, 80}, {kRepeats, 91}, {kColor, 40}, {kReverb, 15}, {kEnvRange, 0}});
        seq("Perc: Rhythm Fold", {{kParent, 21}, {kRepClock, 6}, {kScale, 3}, {kSpread, 0.5f},
                                  {oB + 1, od(D_FOLD_GAIN)}, {oB + 2, 70}, {oC + 1, od(D_CUTOFF)}, {oC + 2, 45},
                                  {kMixA, 20}, {kMixB, 0}, {kMixFold, 85}, {kFoldB, 70}, {kFoldGain, 2.5f},
                                  {kVcaMode, 1}, {kDecay, 140}, {kCutoff, 1800}, {kRes, 35}, {kEchoMix, 20}, {kZone, 2}, {kFltModel, 0}, {kEnvRange, 0},
                                  {kChild2, 7}});
        seq("Perc: TZ Metal", {{kParent, 23}, {kScale, 6}, {kSpread, 2.0f}, {oB + 1, 0}, {oC + 1, 0},
                               {kShapeA, 0}, {kShapeB, 50}, {kOctB, 1}, {kTuneB, 3.3f}, {kFmMode, 1}, {kFmBA, 70},
                               {kMixA, 90}, {kMixB, 0}, {kMixFold, 0}, {kVcaMode, 1}, {kDecay, 260}, {kFltMode, 1}, {kCutoff, 600},
                               {kKeyTrack, 2}, {kRes, 45}, {kEchoMix, 15}, {kReverb, 20}, {kFmModeB, 1}, {kFmAB, 30}});
        seq("Perc: BP Clicks", {{kParent, 29}, {kRepClock, 6}, {kScale, 0}, {kSpread, 3.0f}, {oB + 1, od(D_CUTOFF)}, {oB + 2, 60},
                                {oC + 1, 0}, {kShapeA, 90}, {kMixA, 90}, {kMixB, 0}, {kMixFold, 0}, {kFltMode, 1}, {kCutoff, 700},
                                {kKeyTrack, 2}, {kRes, 70}, {kVcaMode, 1}, {kDecay, 60}, {kEchoMix, 25}, {kZone, 1}, {kPingPong, 1}, {kFltModel, 0},
                                {kEnvRange, 0}, {kReverb, 15}});

        // ---- FX
        keys("FX: Riser Wash", {{kAttack, 3000}, {kRelease, 2500}, {kEnvRange, 2}, {kShapeA, 80}, {kMixA, 40}, {kMixB, 40},
                                {kMixFold, 40}, {kCutoff, 300}, {kRes, 60}, {kFg0, 6000}, {kFg0 + 1, 4000},
                                {kRoute0, choiceOf(D_CUTOFF)}, {kRoute0 + 2, 80}, {kEchoMix, 60}, {kHalo, 90}, {kRepeats, 80}, {kReverb, 70},
                                {kSyncB, 1}, {kFineB, -50}, {kRoute0 + 6, choiceOf(D_FINE_B)}, {kRoute0 + 6 + 2, 70}});
        keys("FX: Hold Glitch", {{kVcaMode, 1}, {kDecay, 120}, {kShapeA, 95}, {kMixA, 70}, {kMixFold, 30}, {kCutoff, 4000},
                                 {kEchoMix, 60}, {kZone, 2}, {kFlip, 1}, {kURate, 60}, {kRepeats, 70}, {kReverb, 25}, {kEchoSync, 1},
                                 {kLaneDest0, choiceOf(D_URATE)}, {kLaneAmt0, 50}, {kSignRate, 2.0f}, {kSignSync, 1}});
        keys("FX: Zone Laser", {{kVcaMode, 1}, {kDecay, 300}, {kShapeB, 50}, {kSyncB, 1}, {kFineB, 50}, {kFg0, 1}, {kFg0 + 1, 400},
                                {kRoute0, choiceOf(D_FINE_B)}, {kRoute0 + 2, -90}, {kMixB, 80}, {kMixFold, 0}, {kMixA, 0},
                                {kEchoMix, 50}, {kZone, 1}, {kRepeats, 75}, {kPingPong, 1}, {kReverb, 30}});
        seq("FX: Beyond Loop", {{kParent, 31}, {kRepClock, 7}, {kScale, 6}, {kSpread, 3.0f}, {oB + 1, od(D_ECHO_RATE)}, {oB + 2, 30},
                                {oC + 1, 0}, {kShapeA, 30}, {kMixA, 70}, {kMixFold, 30}, {kVcaMode, 1}, {kDecay, 60},
                                {kEchoMix, 70}, {kRepeats, 100}, {kZone, 4}, {kColor, 60}, {kReverb, 40}, {kFlip, 1}});
    }
};

MPC_PLUGIN_ENTRY(Friends)
