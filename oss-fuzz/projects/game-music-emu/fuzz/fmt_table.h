// Runtime table of the 12 file types for the API-level harnesses (fuzz_tracks, fuzz_reader, fuzz_file). The per-format harnesses
// (fuzz_format.cc) pick their type at compile time; these three pick it from the first input byte.
//
// `magic` is exactly what the loader of that type checks (same bytes as fix_magic in fuzz_format.cc, verified against
// gme/*_Emu.cpp at the pinned commit). `ext` is a file extension gme_identify_extension() maps to the type (used by fuzz_file).
#ifndef OSS_FUZZING_FMT_TABLE_H
#define OSS_FUZZING_FMT_TABLE_H

#include "common.h"

struct FmtEntry {
  const char* ext;
  gme_type_t type;
  const char* magic;
  size_t magic_len;
};

static const FmtEntry* fmt_table(size_t* n) {
  // gme_*_type are pointers defined in the library, so the table is built at first use, not as a constant initializer.
  static const FmtEntry t[] = {
    {"ay",   gme_ay_type,   "ZXAYEMUL", 8},
    {"gbs",  gme_gbs_type,  "GBS", 3},                        // loader checks 3 bytes; byte 3 is the version field
    {"gym",  gme_gym_type,  "GYMX", 4},
    {"hes",  gme_hes_type,  "HESM", 4},
    {"kss",  gme_kss_type,  "KSSX", 4},
    {"nsf",  gme_nsf_type,  "NESM\x1A", 5},
    {"nsfe", gme_nsfe_type, "NSFE", 4},
    {"sap",  gme_sap_type,  "SAP\r\n", 5},
    {"sp2",  gme_sp2_type,  "KSPC\x1A\x01", 6},               // loader also checks eof char 0x1A and version_major == 1
    {"spc",  gme_spc_type,  "SNES-SPC700 Sound File Data", 27},
    {"vgm",  gme_vgm_type,  "Vgm ", 4},
    {"vgz",  gme_vgz_type,  "\x1F\x8B", 2},                    // gzip magic only
  };
  *n = sizeof t / sizeof t[0];
  return t;
}

// Same rule as fuzz_format.cc: rewrite the tag so the mutations go to the inner structure. GYM keeps the header-less stream
// path (first byte 0..3) and KSS keeps the KSCC arm when the mutator picked it.
static void fix_tag(const FmtEntry& e, uint8_t* b, size_t n) {
  if (n < e.magic_len) return;
  if (!strcmp(e.ext, "vgm")) clamp_fm_clock(b, n);   // same throughput lever as fuzz_vgm (common.h): a mutated FM clock makes one input take seconds
  if (!strcmp(e.ext, "gym") && b[0] <= 3) return;
  if (!strcmp(e.ext, "kss")) {
    memcpy(b, "KS", 2);
    if (b[2] == 'C') b[3] = 'C'; else { b[2] = 'S'; b[3] = 'X'; }
    return;
  }
  memcpy(b, e.magic, e.magic_len);
}

#endif
