// API under test: gme_load_custom (Callback_Reader in gme/Data_Reader.cpp) and the loaders behind it, which then read the file
// through the Data_Reader interface (read, skip, remain) instead of from one memory block.
//
// Design: the callback serves exactly the requested bytes from an exact-size heap copy of the input and fails the k-th call, with
// k taken from the first input byte. That walks the error return of every `RETURN_ERR(in.read(...))` in every loader (partial
// loads must leave the emulator in a state `gme_delete` can free), which gme_load_data never reaches because Mem_File_Reader
// cannot fail half way. The declared file size can differ from the real one, as it can for a caller that streams a file whose
// size it learned elsewhere: the callback answers "end of data" instead of reading past its buffer.
//
// Input layout: byte 0 = k (0 = never fail), byte 1 = type index, byte 2 = size mode, rest = file bytes.
// Precondition (gme.h): "Load music file using custom data reader function that will be called to read file data" with
// the file size given up front. The callback contract (`gme_err_t f(void* your_data, void* out, int count)`) is to fill `count`
// bytes and return NULL or an error string; this one never writes more than `count` bytes and never reads past its buffer.
#include "common.h"
#include "fmt_table.h"

struct Src {
  const uint8_t* p;
  size_t n, pos;
  int reads, fail_at;
};

static gme_err_t serve(void* ud, void* out, int count) {
  Src* s = (Src*)ud;
  s->reads++;
  if (s->fail_at && s->reads == s->fail_at) return "injected read failure";
  if (count < 0 || (size_t)count > s->n - s->pos) return "end of data";
  memcpy(out, s->p + s->pos, (size_t)count);
  s->pos += (size_t)count;
  return nullptr;
}

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  if (size < 3) return 0;
  size_t nt;
  const FmtEntry* t = fmt_table(&nt);
  const FmtEntry& e = t[data[1] % nt];
  int mode = data[2] % 4;
  ExactBuf buf(data + 3, size - 3);
  fix_tag(e, buf.p, buf.n);
  // mode 0: true size; 1: declared one byte too many; 2: declared half; 3: declared 4 KB more
  long declared = (long)buf.n;
  if (mode == 1) declared += 1;
  else if (mode == 2) declared = (long)(buf.n / 2);
  else if (mode == 3) declared += 4096;

  for (int pass = 0; pass < 2; pass++) {
    Src s = {buf.p, buf.n, 0, 0, data[0] & 0x1F};
    Music_Emu* emu = gme_new_emu(e.type, pass == 0 ? gme_info_only : 44100);
    if (!emu) continue;
    if (gme_load_custom(emu, serve, declared, &s) == nullptr) {
      if (pass == 0) info_pass(emu); else quick_play_pass(emu);
    }
    gme_delete(emu);
  }
  return 0;
}
