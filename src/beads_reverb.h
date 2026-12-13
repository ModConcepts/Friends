// Reverb from Mutable Instruments Beads (beads/dsp/fx/reverb.h, fx_engine.h, limiter.h,
// stmlib cosine_oscillator.h), ported to one header for Friends.
//
// Copyright 2014 Emilie Gillet.
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
// THE SOFTWARE. (MIT licence)
//
// What is kept from Beads: the Griesinger / Dattorro topology (4 input allpass
// diffusers, then a loop of 2x (2 allpasses + 1 delay)), the same delay lengths in
// samples, the LFO-modulated smear and loop delays, 16-bit storage of the delay
// memory (32768 words, as on the module), the pre-reverb limiter, and the way the
// REVERB knob sets mix (r^2 x 0.9) and time (0.3 + 0.6 r^3, the hi-fi setting) with
// the hi-fi low-pass (0.6). Changes: parameters are smoothed per sample (Beads
// interpolates them over each block), and the code is flattened out of templates.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstring>
#include <algorithm>
#include <vector>

namespace beadsrev {

class CosineOsc   // stmlib CosineOscillator, approximate mode
{
public:
    void init(float frequency)
    {
        float sign = 16.0f;
        frequency -= 0.25f;
        if (frequency < 0.0f) frequency = -frequency;
        else if (frequency > 0.5f) frequency -= 0.5f;
        else sign = -16.0f;
        k_ = sign * frequency * (1.0f - 2.0f * frequency);
        y1_ = k_ * 0.25f;
        y0_ = 0.5f;
    }
    float value() const { return y1_ + 0.5f; }
    float next() { const float t = y0_; y0_ = k_ * y0_ - y1_; y1_ = t; return t + 0.5f; }
private:
    float y1_ = 0, y0_ = 0, k_ = 0;
};

class Reverb
{
public:
    static constexpr int kSize = 32768, kMask = kSize - 1;
    // Reserve<150, 214, 319, 527, 2182, 2690, 4501, 2525, 2197, 6312>: each line's base
    // is the previous base + length + 1, as in FxEngine::DelayLine
    static constexpr int kLen[10] = {150, 214, 319, 527, 2182, 2690, 4501, 2525, 2197, 6312};

    Reverb() : buf_(kSize, 0)
    {
        int b = 0;
        for (int i = 0; i < 10; ++i) { base_[i] = b; b += kLen[i] + 1; }
    }
    void reset(float sampleRate)
    {
        std::fill(buf_.begin(), buf_.end(), 0);
        wp_ = 0;
        lfo_[0].init(0.5f / sampleRate * 32.0f);
        lfo_[1].init(0.3f / sampleRate * 32.0f);
        lp1_ = lp2_ = 0;
        dry_ = 1; wet_ = 0; send_ = 0;
        limPeak_ = limPeakLp_ = 0.5f;
        limDecay_ = 1.0f / (sampleRate * 4.0f);
        smooth_ = 1.0f - std::exp(-1.0f / (0.01f * sampleRate));
    }
    // The Beads REVERB knob, 0..1
    void setAmount(float r)
    {
        mix_ = r * r * 0.9f;
        time_ = 0.3f + 0.6f * r * r * r;
        lp_ = 0.6f;
        amount_ = r;
    }
    bool wetOnly = false;   // Friends 1.4.1: the reverb runs as a parallel send (wet only)
    bool active() const { return amount_ > 0.0f || send_ > 1e-6f || wet_ > 1e-6f; }

    void process(float& l, float& r)
    {
        // pre-reverb limiter (Beads Limiter, max peak 0.9)
        {
            const float peak = std::min(std::max(std::fabs(l), std::fabs(r)), 40.0f);
            slope(limPeak_, peak, 0.1f, limDecay_);
            slope(limPeakLp_, limPeak_, 0.5f, limDecay_);
            const float g = limPeakLp_ <= 0.9f ? 1.0f : 0.9f / limPeakLp_;
            l *= g; r *= g;
        }
        const float kap = 0.625f, klp = lp_, krt = time_;
        const float inputGain = 0.2f * (1.0f - 0.333f * time_);
        const float outputGain = 0.4f / inputGain;
        const float s1 = mix_ * (2.0f - mix_);
        const float sendT = s1 * (2.0f - s1) * inputGain;
        const float dryT = (1.0f - mix_) * (1.0f + mix_);
        send_ += (sendT - send_) * smooth_;
        dry_ += (dryT - dry_) * smooth_;
        wet_ += (outputGain - wet_) * smooth_;

        // FxEngine::Start
        if (--wp_ < 0) wp_ += kSize;
        if ((wp_ & 31) == 0) { lv_[0] = lfo_[0].next(); lv_[1] = lfo_[1].next(); }
        else { lv_[0] = lfo_[0].value(); lv_[1] = lfo_[1].value(); }
        acc_ = 0; prev_ = 0;

        float wet, apout;
        // smear AP1 inside the loop
        interpolate(0, 10.0f, 0, 80.0f, 1.0f);
        write(0, 100, 0.0f);
        acc_ += (l + r) * send_;
        // 4 diffusers
        for (int a = 0; a < 4; ++a) { readTail(a, kap); writeAllPass(a, 0, -kap); }
        apout = acc_;
        // loop, left
        acc_ = apout;
        interpolate(9, 6261.0f, 1, 50.0f, krt);
        lp1_ += klp * (acc_ - lp1_); acc_ = lp1_;
        readTail(4, -kap); writeAllPass(4, 0, kap);
        readTail(5, kap); writeAllPass(5, 0, -kap);
        write(6, 0, 1.0f);
        wet = acc_;
        l = (wetOnly ? 0.0f : l * dry_) + wet * wet_;
        // loop, right
        acc_ = apout;
        interpolate(6, 4460.0f, 0, 40.0f, krt);
        lp2_ += klp * (acc_ - lp2_); acc_ = lp2_;
        readTail(7, kap); writeAllPass(7, 0, -kap);
        readTail(8, -kap); writeAllPass(8, 0, kap);
        write(9, 0, 1.0f);
        wet = acc_;
        r = (wetOnly ? 0.0f : r * dry_) + wet * wet_;
    }

private:
    static void slope(float& a, float b, float up, float down) { a += (b > a ? up : down) * (b - a); }
    static float dec(uint16_t v) { return (float)(int16_t)v / 32768.0f; }
    static uint16_t comp(float v)
    {
        int32_t i = (int32_t)(v * 32768.0f);
        i = i < -32768 ? -32768 : (i > 32767 ? 32767 : i);
        return (uint16_t)(int16_t)i;
    }
    void write(int d, int off, float scale)
    {
        buf_[(size_t)((wp_ + base_[d] + off) & kMask)] = comp(acc_);
        acc_ *= scale;
    }
    void writeAllPass(int d, int off, float scale) { write(d, off, scale); acc_ += prev_; }
    void readTail(int d, float scale)
    {
        const float v = dec(buf_[(size_t)((wp_ + base_[d] + kLen[d] - 1) & kMask)]);
        prev_ = v; acc_ += v * scale;
    }
    void interpolate(int d, float offset, int lfo, float amp, float scale)
    {
        offset += amp * lv_[lfo];
        const int oi = (int)offset;
        const float of = offset - (float)oi;
        const float a = dec(buf_[(size_t)((wp_ + oi + base_[d]) & kMask)]);
        const float b = dec(buf_[(size_t)((wp_ + oi + base_[d] + 1) & kMask)]);
        const float x = a + (b - a) * of;
        prev_ = x; acc_ += x * scale;
    }

    std::vector<uint16_t> buf_;
    int base_[10];
    int wp_ = 0;
    CosineOsc lfo_[2];
    float lv_[2] = {0, 0};
    float acc_ = 0, prev_ = 0;
    float mix_ = 0, time_ = 0.3f, lp_ = 0.6f, amount_ = 0;
    float lp1_ = 0, lp2_ = 0, dry_ = 1, wet_ = 0, send_ = 0, smooth_ = 0.001f;
    float limPeak_ = 0.5f, limPeakLp_ = 0.5f, limDecay_ = 1e-5f;
};

} // namespace beadsrev
