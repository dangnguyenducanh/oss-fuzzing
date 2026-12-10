// Shared pieces of the libFuzzer harnesses for game-music-emu (libgme).
//
// Public API only (gme/gme.h). Preconditions quoted from gme.h, because a crash that comes from breaking one
// of them is a harness bug (mine), not a library bug:
//   gme_play:          "Generate 'count' 16-bit signed samples into 'out'. Output is in stereo."
//                      -> count is even and `out` really holds `count` shorts.
//   gme_start_track:   "Start a track, where 0 is the first track" -> index in [0, gme_track_count).
//   gme_track_info:    info must be freed with gme_free_info; track index as above.
//   gme_load_data:     "Makes a copy of data passed" -> the buffer may be freed after the call; the harness frees
//                      it only after gme_delete anyway, so a library that keeps a pointer is caught by ASan.
//   gme_ignore_silence "Disable automatic end-of-track detection and skipping of silence at beginning" ->
//                      without it a silent file makes the first gme_play skip up to 2 s of emulated time.
#ifndef OSS_FUZZING_COMMON_H
#define OSS_FUZZING_COMMON_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <algorithm>

#include "gme/gme.h"

// Env knob so the throughput experiments (step 1) can change the number of play calls without a rebuild.
// Default 3, see SPEC 5.3.2.
static int g_play_calls = 3;
static void read_env() {
  if (const char* s = getenv("FUZZ_PLAY_CALLS")) g_play_calls = std::max(0, atoi(s));
}

// The input is copied into an exact-size heap block. libFuzzer's own buffer is larger than the input, so an
// out-of-bounds read of the file data would stay inside it and ASan would not see it.
struct ExactBuf {
  uint8_t* p;
  size_t n;
  ExactBuf(const uint8_t* d, size_t size) : p((uint8_t*)malloc(size ? size : 1)), n(size) {
    if (size) memcpy(p, d, size);
  }
  ~ExactBuf() { free(p); }
};

// Every loader that was written for this project's formats checks a fixed tag. A byte-mutating fuzzer breaks a
// 4-byte tag within a few mutations, so the harness rewrites it (SPEC 5.3.1). Limit: bytes 0..len-1 of a corpus
// file are meaningless, and `gme_identify_header` dispatch is not exercised here (fuzz_open_any does that).
static inline void force_magic(uint8_t* b, size_t n, const char* magic, size_t len) {
  if (n >= len) memcpy(b, magic, len);
}

// Throughput lever (SPEC 5.3.2, measured in results/harness_speed_all_runs.csv): the YM2612 clock is a 32-bit field at
// offset 0x2C (bit 30 = dual chip flag) and libgme resamples the FM output by clock/144 against the 44.1 kHz output. A real
// Mega Drive runs it at 7.67 MHz; a mutated field of 1.95 GHz made the first gme_play take 4.5 s under ASan for a 353-byte
// file, which is a slow unit, not a memory-safety finding, and it dominated the run (3.7 exec/CPU-s). The harness clamps
// the clock to 16 MHz (twice the real one). Cost: nothing that depends on an extreme FM clock is reachable through
// fuzz_vgm; FUZZ_NO_CLAMP=1 turns the clamp off to replay such an input as stored.
static inline void clamp_fm_clock(uint8_t* b, size_t n) {
  static const bool off = getenv("FUZZ_NO_CLAMP") != nullptr;
  if (off || n < 0x30) return;
  uint32_t v = b[0x2C] | (uint32_t)b[0x2D] << 8 | (uint32_t)b[0x2E] << 16 | (uint32_t)b[0x2F] << 24;
  uint32_t flags = v & 0xC0000000u, rate = v & 0x3FFFFFFFu;
  if (rate > 16000000u) rate = 16000000u;
  v = flags | rate;
  b[0x2C] = v; b[0x2D] = v >> 8; b[0x2E] = v >> 16; b[0x2F] = v >> 24;
}

// Info-only path: what a file browser does. Uses gme_info_only so no sound hardware is emulated.
// Track count is capped at 16 calls because gme_track_info on hundreds of tracks adds time, not coverage.
static void info_pass(Music_Emu* emu) {
  int tc = gme_track_count(emu);
  for (int t = 0; t < tc && t < 16; t++) {
    gme_info_t* info = nullptr;
    if (gme_track_info(emu, &info, t) == nullptr) gme_free_info(info);
  }
  (void)gme_warning(emu);
}

// Playback path. Tracks 0 and last cover "first" and "boundary" indexes without playing hundreds of tracks.
// PLAY_CALLS short buffers (not seconds of audio) keep the exec/s usable; bugs that need seconds of emulated
// time are out of reach here (documented limit, SPEC 5.3.2).
static void play_pass(Music_Emu* emu) {
  static short out[2048];
  gme_ignore_silence(emu, 1);
  int tc = gme_track_count(emu);
  if (tc < 1) return;
  int tracks[2] = {0, tc - 1};
  for (int k = 0; k < (tc > 1 ? 2 : 1); k++) {
    if (gme_start_track(emu, tracks[k]) != nullptr) continue;
    for (int c = 0; c < g_play_calls; c++)
      if (gme_play(emu, 2048, out) != nullptr) break;  // an error string ends this track, as a player would
    (void)gme_warning(emu);
    (void)gme_track_ended(emu);
    (void)gme_tell(emu);
  }
}

// Short playback for the harnesses whose subject is loading or API plumbing, not emulation (fuzz_reader, fuzz_file, fuzz_tracks):
// the emulator state after a successful load is the same as after gme_load_data, which fuzz_format already plays for 3 buffers,
// so these only check that a loaded emulator starts and produces one short buffer (1024 samples, 11.6 ms of audio at 44.1 kHz).
// Measured: the 6 gme_play calls of play_pass cost about 17 ms per input under ASan, against about 1 ms for the load itself
// (round-2 smoke run, results/harness_speed.csv rows speed4-*), so the long pass would have made these harnesses 10x slower.
static void quick_play_pass(Music_Emu* emu) {
  static short out[1024];
  gme_ignore_silence(emu, 1);
  int tc = gme_track_count(emu);
  if (tc < 1) return;
  for (int t : {0, tc - 1}) {
    if (gme_start_track(emu, t) == nullptr) (void)gme_play(emu, 1024, out);
    (void)gme_warning(emu);
    if (tc == 1) break;
  }
}

// Load -> info pass, load again -> play pass, for a given type. Returns nothing: errors are normal outcomes.
static void run_type(gme_type_t type, const uint8_t* data, size_t n) {
  Music_Emu* emu = gme_new_emu(type, gme_info_only);
  if (emu) {
    if (gme_load_data(emu, data, (long)n) == nullptr) info_pass(emu);
    gme_delete(emu);
  }
  emu = gme_new_emu(type, 44100);
  if (emu) {
    if (gme_load_data(emu, data, (long)n) == nullptr) play_pass(emu);
    gme_delete(emu);
  }
}

#endif
