// 1.1.0 MIDI OUT: an ALSA sequencer port ("Friends" / "MIDI Out") that MPC tracks can pick as a MIDI input.
// The MPC ignores a plugin's VST MIDI output, so this is the Open MPC route (poc/midiport.c). libasound is loaded
// with dlopen, so the build needs no ALSA headers and the plugin still loads if the library is missing.
#pragma once
#include <dlfcn.h>
#include <cstdint>
#include <cstring>
#include <cstdio>

class MidiPort
{
public:
    bool open(const char* client, const char* port)
    {
        lib_ = dlopen("libasound.so.2", RTLD_NOW | RTLD_LOCAL);
        if (!lib_) { log("dlopen libasound.so.2 failed: %s\n", dlerror()); return false; }
        seqOpen_ = (SeqOpen)dlsym(lib_, "snd_seq_open");
        setName_ = (SetName)dlsym(lib_, "snd_seq_set_client_name");
        mkPort_ = (MkPort)dlsym(lib_, "snd_seq_create_simple_port");
        out_ = (OutDirect)dlsym(lib_, "snd_seq_event_output_direct");
        close_ = (SeqClose)dlsym(lib_, "snd_seq_close");
        if (!seqOpen_ || !setName_ || !mkPort_ || !out_) { log("libasound: missing symbols\n"); return false; }
        if (seqOpen_(&seq_, "default", 1 /*SND_SEQ_OPEN_OUTPUT*/, 1 /*SND_SEQ_NONBLOCK*/) < 0) { seq_ = nullptr; log("snd_seq_open failed\n"); return false; }
        setName_(seq_, client);
        port_ = mkPort_(seq_, port, (1u << 0) | (1u << 5) /*READ | SUBS_READ*/, (1u << 1) | (1u << 20) /*MIDI_GENERIC | APPLICATION*/);
        log("port %s / %s -> %d\n", client, port, port_);
        return port_ >= 0;
    }
    ~MidiPort() { if (seq_ && close_) close_(seq_); }   // the library stays loaded: other instances share it

    bool ok() const { return seq_ && port_ >= 0; }
    void noteOn(int ch, int note, int vel) { send(6, ch, note, vel, 0); }
    void noteOff(int ch, int note) { send(7, ch, note, 0, 0); }
    void cc(int ch, int num, int value) { send(10, ch, 0, 0, num, value); }
    long sent() const { return sent_; }
    long failed() const { return failed_; }

private:
    // snd_seq_event_t, as in alsa/seq_event.h (28 bytes, stable ABI)
    struct Ev
    {
        uint8_t type, flags, tag, queue;
        uint32_t time[2];
        uint8_t srcClient, srcPort, dstClient, dstPort;
        union { struct { uint8_t channel, note, velocity, offVelocity; uint32_t duration; } note;
                struct { uint8_t channel, unused[3]; uint32_t param; int32_t value; } control;
                uint8_t raw[12]; } data;
    };
    static_assert(sizeof(Ev) == 28, "snd_seq_event_t is 28 bytes");

    void send(int type, int ch, int note, int vel, int param, int value = 0)
    {
        if (!ok()) return;
        Ev e;
        std::memset(&e, 0, sizeof e);
        e.type = (uint8_t)type;
        e.queue = 253;                 // SND_SEQ_QUEUE_DIRECT
        e.srcPort = (uint8_t)port_;
        e.dstClient = 254;             // SND_SEQ_ADDRESS_SUBSCRIBERS
        e.dstPort = 253;               // SND_SEQ_ADDRESS_UNKNOWN
        if (type == 10) { e.data.control.channel = (uint8_t)(ch & 15); e.data.control.param = (uint32_t)param; e.data.control.value = value; }
        else { e.data.note.channel = (uint8_t)(ch & 15); e.data.note.note = (uint8_t)(note & 127); e.data.note.velocity = (uint8_t)(vel & 127); }
        if (out_(seq_, &e) >= 0) ++sent_; else ++failed_;
        if (sent_ + failed_ <= 8) log("send type %d ch %d %d/%d -> ok %ld fail %ld\n", type, ch, note, param, sent_, failed_);
    }
    static void log(const char* fmt, ...) __attribute__((format(printf, 1, 2)));

    typedef int (*SeqOpen)(void**, const char*, int, int);
    typedef int (*SetName)(void*, const char*);
    typedef int (*MkPort)(void*, const char*, unsigned, unsigned);
    typedef int (*OutDirect)(void*, Ev*);
    typedef int (*SeqClose)(void*);
    void* lib_ = nullptr;
    void* seq_ = nullptr;
    int port_ = -1;
    SeqOpen seqOpen_ = nullptr; SetName setName_ = nullptr; MkPort mkPort_ = nullptr; OutDirect out_ = nullptr; SeqClose close_ = nullptr;
    long sent_ = 0, failed_ = 0;
};

#include <cstdarg>
inline void MidiPort::log(const char* fmt, ...)
{
    static int lines = 0;
    if (++lines > 200) return;
    FILE* f = std::fopen("/tmp/friends-midi.log", "a");
    if (!f) return;
    va_list ap; va_start(ap, fmt); std::vfprintf(f, fmt, ap); va_end(ap);
    std::fclose(f);
}
