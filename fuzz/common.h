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
