// One harness per file type, compiled once per type with -DFMT=<AY|GBS|GYM|HES|KSS|NSF|NSFE|SAP|SP2|SPC|VGM|VGZ>.
// API under test: gme_new_emu(<type>, rate), gme_load_data, gme_track_count, gme_track_info, gme_start_track,
// gme_play, gme_warning, gme_track_ended, gme_tell, gme_delete (see common.h for the preconditions).
//
// Design: the loader of every type starts with a tag check, so the tag is rewritten before loading (SPEC 5.3.1)
// and the inner structure (header fields, chunks, CPU program, data blocks) gets all the mutations.
#include "common.h"

#define FMT_AY 1
#define FMT_GBS 2
#define FMT_GYM 3
#define FMT_HES 4
#define FMT_KSS 5
#define FMT_NSF 6
#define FMT_NSFE 7
#define FMT_SAP 8
#define FMT_SP2 9
#define FMT_SPC 10
#define FMT_VGM 11
#define FMT_VGZ 12
#define FMT_ID_(x) FMT_##x
#define FMT_ID(x) FMT_ID_(x)
#ifndef FMT
#error "compile with -DFMT=<type>"
#endif

static gme_type_t this_type() {
#if FMT_ID(FMT) == FMT_AY
  return gme_ay_type;
#elif FMT_ID(FMT) == FMT_GBS
  return gme_gbs_type;
#elif FMT_ID(FMT) == FMT_GYM
  return gme_gym_type;
#elif FMT_ID(FMT) == FMT_HES
  return gme_hes_type;
#elif FMT_ID(FMT) == FMT_KSS
  return gme_kss_type;
#elif FMT_ID(FMT) == FMT_NSF
  return gme_nsf_type;
#elif FMT_ID(FMT) == FMT_NSFE
  return gme_nsfe_type;
#elif FMT_ID(FMT) == FMT_SAP
  return gme_sap_type;
#elif FMT_ID(FMT) == FMT_SP2
  return gme_sp2_type;
#elif FMT_ID(FMT) == FMT_SPC
  return gme_spc_type;
#elif FMT_ID(FMT) == FMT_VGM
  return gme_vgm_type;
#elif FMT_ID(FMT) == FMT_VGZ
  return gme_vgz_type;
#endif
}

// Rewrites exactly the bytes the loader of this type checks (verified against gme/*_Emu.cpp at the pinned commit).
static void fix_magic(uint8_t* b, size_t n) {
#if FMT_ID(FMT) == FMT_AY
  force_magic(b, n, "ZXAYEMUL", 8);
#elif FMT_ID(FMT) == FMT_GBS
  force_magic(b, n, "GBS", 3);                  // loader checks 3 bytes; byte 3 is the version field
#elif FMT_ID(FMT) == FMT_GYM
  if (n >= 1 && b[0] > 3) force_magic(b, n, "GYMX", 4);  // first byte <= 3 selects the header-less GYM stream path
#elif FMT_ID(FMT) == FMT_HES
  force_magic(b, n, "HESM", 4);
#elif FMT_ID(FMT) == FMT_KSS
  if (n >= 4) {                                  // two accepted tags: "KSCC" and "KSSX"; keep whichever arm the mutator picked
    memcpy(b, "KS", 2);
    if (b[2] == 'C') b[3] = 'C'; else { b[2] = 'S'; b[3] = 'X'; }
  }
#elif FMT_ID(FMT) == FMT_NSF
  force_magic(b, n, "NESM\x1A", 5);
#elif FMT_ID(FMT) == FMT_NSFE
  force_magic(b, n, "NSFE", 4);
#elif FMT_ID(FMT) == FMT_SAP
  force_magic(b, n, "SAP\r\n", 5);
#elif FMT_ID(FMT) == FMT_SP2
  force_magic(b, n, "KSPC\x1A\x01", 6);          // loader also checks eof char 0x1A and version_major == 1
#elif FMT_ID(FMT) == FMT_SPC
  force_magic(b, n, "SNES-SPC700 Sound File Data", 27);
#elif FMT_ID(FMT) == FMT_VGM
  force_magic(b, n, "Vgm ", 4);
#elif FMT_ID(FMT) == FMT_VGZ
  force_magic(b, n, "\x1F\x8B", 2);              // gzip magic only; the rest of the gzip container is mutated raw
#endif
}

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  ExactBuf buf(data, size);
  fix_magic(buf.p, buf.n);
#if FMT_ID(FMT) == FMT_VGM
  clamp_fm_clock(buf.p, buf.n);
#endif
  run_type(this_type(), buf.p, buf.n);
  return 0;
}
