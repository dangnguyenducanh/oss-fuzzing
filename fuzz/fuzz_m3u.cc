// API under test: gme_load_m3u_data (M3U playlist parser, gme/M3u_Playlist.cpp) followed by gme_track_count,
// gme_track_info and gme_start_track, which read the parsed playlist entries.
//
// Design: the playlist is text that is parsed in place (comment fields, track numbers in decimal or $hex,
// escaped commas, ::TYPE suffixes, times like 1:30.500, loop/intro markers). The music file it belongs to is not
// the interesting input, so a small valid multi-track NSF (seeds/nsf/tracks3.bin, compiled in through
// seed_embed.h) is loaded first and the whole fuzz input is the playlist.
//
// Precondition quoted from gme.h: "Load m3u playlist file from memory (must be done after loading music)".
// The music is loaded and successfully reports tracks before the playlist is given to the library.
// After the playlist, the number of tracks is gme_track_count (the playlist can change it), so every index
// passed on is in [0, gme_track_count).
#include "common.h"
#include "seed_embed.h"

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  ExactBuf buf(data, size);   // exact-size block: the parser reads a NUL-terminated copy of it, a read past the end is visible
  Music_Emu* emu = gme_new_emu(gme_nsf_type, 44100);
  if (!emu) return 0;
  if (gme_load_data(emu, seed_nsf_tracks3, (long)seed_nsf_tracks3_len) == nullptr &&
      gme_load_m3u_data(emu, buf.p, (long)buf.n) == nullptr) {
    info_pass(emu);                          // gme_track_info for up to 16 playlist entries
    int tc = gme_track_count(emu);
    if (tc > 0) {
      static short out[2048];
      for (int t : {0, tc - 1}) {
        if (gme_start_track(emu, t) == nullptr) (void)gme_play(emu, 2048, out);
      }
    }
    gme_clear_playlist(emu);
  }
  gme_delete(emu);
  return 0;
}
