// Round-1 baseline harness: the obvious single harness. No tag fix-up, no seed knowledge.
// API under test: gme_identify_header, gme_open_data (type detection from the first 4 bytes, then load),
// then the same info and playback passes as the format harnesses.
//
// It is kept in the repo as arm "U" of the ablation (SPEC 9.1): the measured point is how much the loader's
// magic dispatch costs a byte-mutating fuzzer.
// Precondition from gme.h: gme_identify_header "Determine likely game music type based on first four bytes",
// so it must only be called with at least 4 readable bytes.
#include "common.h"

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  ExactBuf buf(data, size);
  if (buf.n >= 4) (void)gme_identify_header(buf.p);

  Music_Emu* emu = nullptr;
  if (gme_open_data(buf.p, (long)buf.n, &emu, gme_info_only) == nullptr) {
    info_pass(emu);
    gme_delete(emu);
  }
  emu = nullptr;
  if (gme_open_data(buf.p, (long)buf.n, &emu, 44100) == nullptr) {
    play_pass(emu);
    gme_delete(emu);
  }
  return 0;
}
