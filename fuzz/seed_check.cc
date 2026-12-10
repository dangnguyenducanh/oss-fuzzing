// seed_check <ext> <file>: load a seed through the public API and play about one second of it.
// Used by tests/test_seeds.py (built with ASan+UBSan, so a sanitizer report fails the test).
// Prints one line: "ok tracks=<n> type=<system> warning=<text or ->" and exits 0, or a reason and exits 1.
#include <stdio.h>
#include <stdlib.h>
#include <vector>
#include "gme/gme.h"

int main(int argc, char** argv) {
  if (argc != 3) { fprintf(stderr, "usage: seed_check <ext> <file>\n"); return 2; }
  gme_type_t type = gme_identify_extension(argv[1]);
  if (!type) { printf("fail unknown extension %s\n", argv[1]); return 1; }
  FILE* f = fopen(argv[2], "rb");
  if (!f) { perror(argv[2]); return 2; }
  std::vector<unsigned char> d;
  unsigned char tmp[65536];
  size_t k;
  while ((k = fread(tmp, 1, sizeof tmp, f)) > 0) d.insert(d.end(), tmp, tmp + k);
  fclose(f);

  Music_Emu* emu = gme_new_emu(type, 44100);
  if (!emu) { printf("fail out of memory\n"); return 1; }
  gme_err_t err = gme_load_data(emu, d.data(), (long)d.size());
  if (err) { printf("fail load: %s\n", err); gme_delete(emu); return 1; }
  int tracks = gme_track_count(emu);
  if (tracks < 1) { printf("fail track_count=%d\n", tracks); gme_delete(emu); return 1; }
  gme_ignore_silence(emu, 1);
  err = gme_start_track(emu, 0);
  if (err) { printf("fail start_track: %s\n", err); gme_delete(emu); return 1; }
  static short out[4096];
  for (int i = 0; i < 11; i++) {          // 11 x 2048 frames at 44100 Hz = 1.02 s
    err = gme_play(emu, 4096, out);
    if (err) { printf("fail play: %s\n", err); gme_delete(emu); return 1; }
  }
  const char* w = gme_warning(emu);
  printf("ok tracks=%d system=%s warning=%s\n", tracks, gme_type_system(gme_type(emu)), w ? w : "-");
  gme_delete(emu);
  return 0;
}
