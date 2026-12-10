// longplay <ext> <seconds> <file>: the "long play" replay of SPEC 5.3.2. The libFuzzer harnesses play 3 buffers (70 ms of audio) per track, so a bug that
// needs seconds of emulated time is out of their reach. This program takes a corpus file of one format harness (its first bytes are meaningless: the
// harness rewrites the tag, so the same rewrite is done here, with the same VGM clock clamp), loads it through the public API and plays <seconds> of
// track 0 in 2048-sample buffers. Built with ASan+UBSan and no libFuzzer; scripts/longplay.py runs it over a sample of every final corpus.
// Precondition (gme.h): gme_play count is even and `out` holds `count` shorts; the track was started successfully.
#include <stdio.h>
#include <stdlib.h>
#include <vector>
#include "fmt_table.h"

int main(int argc, char** argv) {
  if (argc != 4) { fprintf(stderr, "usage: longplay <ext> <seconds> <file>\n"); return 2; }
  size_t nt;
  const FmtEntry* t = fmt_table(&nt);
  const FmtEntry* e = nullptr;
  for (size_t i = 0; i < nt; i++) if (!strcmp(t[i].ext, argv[1])) e = &t[i];
  if (!e) { fprintf(stderr, "unknown type %s\n", argv[1]); return 2; }
  FILE* f = fopen(argv[3], "rb");
  if (!f) { perror(argv[3]); return 2; }
  std::vector<uint8_t> d;
  uint8_t tmp[65536];
  size_t k;
  while ((k = fread(tmp, 1, sizeof tmp, f)) > 0) d.insert(d.end(), tmp, tmp + k);
  fclose(f);
  ExactBuf buf(d.data(), d.size());
  fix_tag(*e, buf.p, buf.n);
  Music_Emu* emu = gme_new_emu(e->type, 44100);
  if (!emu) return 3;
  if (gme_load_data(emu, buf.p, (long)buf.n) != nullptr) { gme_delete(emu); printf("load-error\n"); return 0; }
  gme_ignore_silence(emu, 1);
  if (gme_start_track(emu, 0) != nullptr) { gme_delete(emu); printf("start-error\n"); return 0; }
  static short out[2048];
  int calls = (int)(atof(argv[2]) * 44100 / 1024);           // a 2048-sample call is 1024 stereo frames
  int done = 0;
  for (; done < calls; done++)
    if (gme_play(emu, 2048, out) != nullptr) break;
  printf("played %d of %d buffers\n", done, calls);
  gme_delete(emu);
  return 0;
}
