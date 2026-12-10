// Standalone driver for the `plain` build (no libFuzzer, no sanitizers): runs the harness body once per file given
// on the command line. Used to replay inputs (slow-unit checks, regression tests, Docker smoke test) and to time
// them natively.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <vector>

extern "C" int LLVMFuzzerTestOneInput(const uint8_t*, size_t);
extern "C" int LLVMFuzzerInitialize(int*, char***) __attribute__((weak));

int main(int argc, char** argv) {
  if (LLVMFuzzerInitialize) LLVMFuzzerInitialize(&argc, &argv);
  for (int i = 1; i < argc; i++) {
    FILE* f = fopen(argv[i], "rb");
    if (!f) { perror(argv[i]); return 2; }
    std::vector<uint8_t> d;
    uint8_t tmp[65536];
    size_t k;
    while ((k = fread(tmp, 1, sizeof tmp, f)) > 0) d.insert(d.end(), tmp, tmp + k);
    fclose(f);
    LLVMFuzzerTestOneInput(d.data(), d.size());
  }
  return 0;
}
