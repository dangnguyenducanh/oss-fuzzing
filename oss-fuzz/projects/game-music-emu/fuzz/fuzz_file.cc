// API under test: gme_open_file and gme_load_file, which read through Std_File_Reader (gme/Data_Reader.cpp): get_gzip_eof,
// gzopen/gzread/gzseek/gztell and the size bookkeeping around them. No other harness touches these (they all pass memory), and
// round-1 coverage had the whole Std_File_Reader at 0 hits.
//
// Design: the input is written to a file in /dev/shm (RAM, nothing on the disk) with an extension chosen by the first byte, so
// both identification paths run: by extension (gme_identify_extension) and, for a name without a known extension, by the first
// four bytes of the file (gme_identify_header). The tag of the chosen type is rewritten first (same rule as the format harnesses).
// The file is then opened with gme_open_file (info only, then playback) and loaded into a fresh emulator with gme_load_file.
// A gzip file is handled by this reader through its trailer (the last four bytes of the file give the "uncompressed size"
// get_gzip_eof reports), which is attacker data on this path and not on the memory path.
//
// Preconditions (gme.h): `path` names a readable file; gme_load_file is given an emulator made with gme_new_emu(type, 44100)
// (a real sample rate, so the playback pass can follow). The file name carries the process id, so concurrent fork-mode children
// never share one; the file is removed after each run, and a file left by a crashed process is removed at the next start when
// its pid is gone.
#include <dirent.h>
#include <signal.h>
#include <unistd.h>
#include "common.h"
#include "fmt_table.h"

static char g_dir[] = "/dev/shm";
static char g_prefix[] = "oss-fuzzing-file-";

static void remove_stale() {                       // names are "oss-fuzzing-file-<pid>.<ext>"
  DIR* d = opendir(g_dir);
  if (!d) return;
  while (dirent* e = readdir(d)) {
    if (strncmp(e->d_name, g_prefix, strlen(g_prefix)) != 0) continue;
    int pid = atoi(e->d_name + strlen(g_prefix));
    if (pid > 0 && kill(pid, 0) != 0) {            // process is gone
      char p[256];
      snprintf(p, sizeof p, "%s/%s", g_dir, e->d_name);
      unlink(p);
    }
  }
  closedir(d);
}

extern "C" int LLVMFuzzerInitialize(int*, char***) {
  read_env();
  remove_stale();
  return 0;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
  if (size < 1) return 0;
  size_t nt;
  const FmtEntry* t = fmt_table(&nt);
  size_t pick = data[0] % (nt + 1);                // nt+1: a name with no known extension
  const FmtEntry* e = pick < nt ? &t[pick] : nullptr;
  ExactBuf buf(data + 1, size - 1);
  if (e) fix_tag(*e, buf.p, buf.n);
  else if (buf.n >= 4) fix_tag(t[(data[0] / (nt + 1)) % nt], buf.p, buf.n);   // header identification: any type's tag

  char path[256];
  snprintf(path, sizeof path, "%s/%s%d.%s", g_dir, g_prefix, (int)getpid(), e ? e->ext : "bin");
  FILE* f = fopen(path, "wb");
  if (!f) return 0;
  if (buf.n) fwrite(buf.p, 1, buf.n, f);
  fclose(f);

  Music_Emu* emu = nullptr;
  if (gme_open_file(path, &emu, gme_info_only) == nullptr) { info_pass(emu); gme_delete(emu); }
  emu = nullptr;
  if (gme_open_file(path, &emu, 44100) == nullptr) { quick_play_pass(emu); gme_delete(emu); }
  if (e) {
    emu = gme_new_emu(e->type, 44100);
    if (emu) {
      if (gme_load_file(emu, path) == nullptr) quick_play_pass(emu);
      gme_delete(emu);
    }
  }
  unlink(path);
  return 0;
}
