// API under test: the playback-control calls of gme.h that the per-format harnesses never make: gme_seek, gme_seek_samples,
// gme_seek_scaled, gme_set_tempo, gme_mute_voice, gme_mute_voices, gme_set_equalizer, gme_equalizer, gme_set_stereo_depth,
// gme_disable_echo, gme_enable_accuracy, gme_set_fade, gme_set_fade_msecs, gme_ignore_silence, gme_voice_name, gme_tell*, gme_type*,
// gme_new_emu_multi_channel, gme_clear_playlist, a second gme_load_data on the same emulator, and gme_play with different sizes.
// Round-1 coverage had these at 0 hits (Music_Emu::skip/seek, Effects_Buffer::mix_enhanced and the voice muting among them).
//
// Design: the music file is not the fuzzed input. One valid embedded seed per file type is loaded (seed_embed.h, generated from
// seeds/ by build.sh), then the input is read as an operation stream: byte 0 picks the type, byte 1 the options (multi-channel
// emulator, sample rate, whether track 0 is started before the stream), every following byte starts an operation whose arguments are the next bytes (zero when
// the input is exhausted). At most 48 operations, and a budget of 4 seconds of emulated audio for play and seek together, because
// seeking is emulation (23 ms of audio per play call is about the cost of one 2048-sample buffer under ASan, SPEC 5.3.2). gme_seek_scaled
// counts its time in tempo-scaled milliseconds, so its cost against the budget is ms / tempo.
//
// Preconditions, all from gme.h or from the `require` lines of Music_Emu.cpp, and all kept by this harness:
//   - gme_play: `count` is a multiple of the emulator's channel count (2, or 16 when gme_multi_channel is true) and `out` holds
//     `count` shorts; a track has been started (a failed gme_start_track clears `started` here, so no play/seek follows it).
//   - gme_seek*: a track was started; times are >= 0 and small.
//   - gme_set_tempo: "1.0 = normal"; the library clamps to 0.02..4.0, the harness stays inside that.
//   - gme_mute_voice / gme_voice_name: index in [0, gme_voice_count).
//   - gme_set_equalizer: treble -50..+5, bass 1..16000, the ranges gme.h names.
//   - gme_set_stereo_depth: 0.0..1.0. gme_start_track / gme_track_info: index in [0, gme_track_count).
#include "common.h"
#include "seed_embed.h"

struct Seed { gme_type_t type; const unsigned char* d; unsigned long n; };
static Seed seed_of(int i) {
  switch (i % 11) {
    case 0: return {gme_nsf_type, seed_nsf, seed_nsf_len};
    case 1: return {gme_nsfe_type, seed_nsfe, seed_nsfe_len};
    case 2: return {gme_gbs_type, seed_gbs, seed_gbs_len};
    case 3: return {gme_ay_type, seed_ay, seed_ay_len};
    case 4: return {gme_hes_type, seed_hes, seed_hes_len};
    case 5: return {gme_kss_type, seed_kss, seed_kss_len};
    case 6: return {gme_sap_type, seed_sap, seed_sap_len};
    case 7: return {gme_gym_type, seed_gym, seed_gym_len};
    case 8: return {gme_spc_type, seed_spc, seed_spc_len};
    case 9: return {gme_vgm_type, seed_vgm, seed_vgm_len};
    default: return {gme_nsf_type, seed_nsf_tracks3, seed_nsf_tracks3_len};
  }
}

struct Stream {
  const uint8_t* p; size_t n, pos;
  int u8() { return pos < n ? p[pos++] : 0; }
  int u16() { int a = u8(); return a | u8() << 8; }
  uint32_t u32() { uint32_t a = (uint32_t)u16(); return a | (uint32_t)u16() << 16; }
  bool more() const { return pos < n; }
};

static const int kRates[] = {11025, 22050, 32000, 44100, 48000, 96000};

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  if (size < 2) return 0;
  ExactBuf in(data, size);                      // exact size: the stream reader never goes past `n`, ASan checks it
  Stream s = {in.p, in.n, 2};
  Seed sd = seed_of(in.p[0]);
  int opt = in.p[1];
  int rate = kRates[(opt >> 1) % 6];
  Music_Emu* emu = (opt & 1) ? gme_new_emu_multi_channel(sd.type, rate) : gme_new_emu(sd.type, rate);
  if (!emu) return 0;
  if (gme_load_data(emu, sd.d, (long)sd.n) != nullptr) { gme_delete(emu); return 0; }
  gme_ignore_silence(emu, 1);                    // without it the first start_track may emulate up to 2 s looking for sound
  bool started = false;
  if (!((opt >> 4) & 1)) started = gme_start_track(emu, 0) == nullptr;   // bit 4 set: the stream has to start a track itself
  long budget_ms = 4000;
  double tempo = 1.0;                            // gme_seek_scaled emulates (ms / tempo) of audio, so its cost has to be divided by the tempo
  static short out[4096];

  for (int ops = 0; ops < 48 && s.more(); ops++) {
    int tc = gme_track_count(emu);
    int vc = gme_voice_count(emu);
    int oc = gme_multi_channel(emu) ? 16 : 2;   // out_channels() of Music_Emu: multi-channel output is 8 stereo pairs
    switch (s.u8() % 20) {
      case 0: if (tc > 0) started = gme_start_track(emu, s.u16() % tc) == nullptr; break;
      case 1: {
        int frames = 1 + s.u16() % 128;
        long cost = (long)frames * 1000 / rate;
        if (started && cost <= budget_ms) { budget_ms -= cost; (void)gme_play(emu, frames * oc, out); }
        break;
      }
      case 2: {
        int ms = s.u16() % 3000;
        if (started && ms <= budget_ms) { budget_ms -= ms; (void)gme_seek(emu, ms); }
        break;
      }
      case 3: {
        int frames = s.u16();                    // 0..65535 frames, at most about 6 s at 11 kHz: the budget decides
        long cost = (long)frames * 1000 / rate;
        if (started && cost <= budget_ms) { budget_ms -= cost; (void)gme_seek_samples(emu, frames * oc); }
        break;
      }
      case 4: {
        int ms = s.u16() % 3000;
        long cost = (long)(ms / tempo);          // at tempo 0.02 a "scaled" second is 50 s of emulation (first round-2 run: 2 timeouts from this)
        if (started && cost <= budget_ms) { budget_ms -= cost; (void)gme_seek_scaled(emu, ms); }
        break;
      }
      case 5: tempo = 0.02 + (s.u8() / 255.0) * 3.98; gme_set_tempo(emu, tempo); break;
      case 6: if (vc > 0) gme_mute_voice(emu, s.u8() % vc, s.u8() & 1); break;
      case 7: gme_mute_voices(emu, (int)s.u32()); break;          // any mask is allowed: -1 mutes all voices
      case 8: {
        gme_equalizer_t eq = gme_equalizer_t();                     // the reserved fields stay 0
        eq.treble = -50.0 + (s.u8() / 255.0) * 55.0;
        eq.bass = 1.0 + (s.u16() / 65535.0) * 15999.0;
        gme_set_equalizer(emu, &eq);
        break;
      }
      case 9: gme_set_stereo_depth(emu, s.u8() / 255.0); break;
      case 10: gme_disable_echo(emu, s.u8() & 1); break;
      case 11: gme_enable_accuracy(emu, s.u8() & 1); break;
      case 12: gme_set_fade(emu, (s.u16() * 8) % 20000); break;
      case 13: { int a = (s.u16() * 8) % 20000; gme_set_fade_msecs(emu, a, s.u16() % 4000); break; }
      case 14: gme_ignore_silence(emu, s.u8() & 1); break;
      case 15: {
        gme_equalizer_t eq;
        gme_equalizer(emu, &eq);
        (void)gme_tell(emu); (void)gme_tell_samples(emu); (void)gme_tell_scaled(emu); (void)gme_track_ended(emu);
        (void)gme_warning(emu); (void)gme_type(emu); (void)gme_type_system(gme_type(emu)); (void)gme_type_multitrack(gme_type(emu));
        break;
      }
      case 16: if (vc > 0) (void)gme_voice_name(emu, s.u8() % vc); break;
      case 17: {
        gme_info_t* info = nullptr;
        if (tc > 0 && gme_track_info(emu, &info, s.u16() % tc) == nullptr) gme_free_info(info);
        break;
      }
      case 18: gme_clear_playlist(emu); break;
      case 19:                                   // load the same music again into the same emulator (a player does this per file)
        started = false;
        if (gme_load_data(emu, sd.d, (long)sd.n) != nullptr) { gme_delete(emu); return 0; }
        break;
    }
  }
  gme_delete(emu);
  return 0;
}
