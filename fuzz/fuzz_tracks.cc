// API under test: gme_fixed_track_count, gme_load_tracks (Gme_File::load_tracks), then gme_track_count, gme_track_info,
// gme_start_track and gme_play on the loaded tracks.
//
// Design: gme_load_tracks "loads multiple single-track music files from memory" (gme.h, since 0.6.4). It is only valid for a
// type whose fixed track count is 1 (the library returns "File type must have a fixed track count of 1" otherwise), so the
// harness asks gme_fixed_track_count for every type once and keeps those (GYM, SPC, VGM, VGZ). Round-1 coverage had this function
// at 0 hits: no other harness calls it.
//
// Input layout (so seeds are readable and the fuzzer keeps the structure):
//   byte 0      type index (modulo the number of usable types)
//   byte 1      number of files, 1..4
//   next 2*(n-1) bytes: little-endian size hints for files 0..n-2
//   rest        the payload; the files are cut from it in order, the last file takes what remains
// Preconditions (gme.h and the code of load_tracks): `sizes` has `count` entries, count >= 1, every size >= 0, and the sizes sum
// to the number of bytes of `data` that is passed (the library copies exactly that many). The harness builds the sizes so these
// hold. A count of 0 is not generated: load_tracks then indexes tracks[1] of a one-element array (that is a misuse of the API,
// not something this harness reports).
#include "common.h"
#include "fmt_table.h"

static const FmtEntry* g_use[12];
static int g_nuse = 0;

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  size_t n;
  const FmtEntry* t = fmt_table(&n);
  for (size_t i = 0; i < n; i++)
    if (gme_fixed_track_count(t[i].type) == 1) g_use[g_nuse++] = &t[i];
  if (g_nuse == 0) { fprintf(stderr, "fuzz_tracks: no type with a fixed track count of 1\n"); abort(); }
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  if (size < 2) return 0;
  const FmtEntry& e = *g_use[data[0] % g_nuse];
  int count = 1 + data[1] % 4;
  size_t hdr = 2 + 2 * (size_t)(count - 1);
  if (size < hdr) return 0;
  size_t payload = size - hdr;
  long sizes[4];
  size_t left = payload;
  for (int i = 0; i < count; i++) {
    size_t want = (i < count - 1) ? (size_t)(data[2 + 2 * i] | data[3 + 2 * i] << 8) : left;
    sizes[i] = (long)std::min(want, left);
    left -= (size_t)sizes[i];
  }
  ExactBuf buf(data + hdr, payload);          // exact size: sum(sizes) == buf.n, so a read past it is visible to ASan
  size_t off = 0;
  for (int i = 0; i < count; i++) {           // every file gets the tag the loader wants
    if (sizes[i] > 0) fix_tag(e, buf.p + off, (size_t)sizes[i]);
    off += (size_t)sizes[i];
  }

  for (int pass = 0; pass < 2; pass++) {      // info only, then playback, like the format harnesses
    Music_Emu* emu = gme_new_emu(e.type, pass == 0 ? gme_info_only : 44100);
    if (!emu) continue;
    if (gme_load_tracks(emu, buf.p, sizes, count) == nullptr) {
      if (pass == 0) info_pass(emu); else quick_play_pass(emu);
    }
    gme_delete(emu);
  }
  return 0;
}
