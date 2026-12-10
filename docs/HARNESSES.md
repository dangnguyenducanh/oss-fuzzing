# Harnesses

All harnesses call only the public C API in `gme/gme.h` and live in `fuzz/`. Shared code is `fuzz/common.h`;
`fuzz/fuzz_format.cc` is compiled once per file type (`-DFMT=NSF` and so on). Round 1 has 14 targets (12 format
harnesses, `fuzz_open_any` and `fuzz_m3u`). Round 2 adds four API-level targets (`fuzz_tracks`, `fuzz_reader`, `fuzz_file`,
`fuzz_control`), which makes 18; the gap analysis that led to them is in `docs/GAPS.md`, part 3.

## Rules every harness follows

- **Exact-size copy.** The input is copied into a `malloc(n)` block. libFuzzer's own buffer is larger than the input, so a
  read just past the end of the file data would stay inside it and ASan would not report it.
- **Free after delete.** The buffer is freed after `gme_delete`. `gme_load_data` is documented to copy its input, so a
  library that kept a pointer would be caught.
- **No state between runs.** The emulator is created and deleted for every input.
- **Preconditions from `gme.h`** (breaking one is my bug, not the library's):
  `gme_play` produces `count` 16-bit samples of stereo output (`count` is even, `out` holds `count` shorts);
  `gme_start_track` takes an index in `[0, gme_track_count)`; `gme_track_info` output is freed with `gme_free_info`;
  `gme_identify_header` needs 4 readable bytes.
- **Two passes.** Info pass (`gme_info_only`, up to 16 `gme_track_info` calls), then a playback pass: `gme_ignore_silence(1)`,
  `gme_start_track` on track 0 and on the last track, then 3 calls of `gme_play(2048 samples)` per track (about 23 ms of audio
  each at 44.1 kHz). Bugs that need seconds of emulated time are out of reach for these harnesses (see Limits in the README).
  `FUZZ_PLAY_CALLS` in the environment changes the 3 without a rebuild.

## Format harnesses (`fuzz_ay fuzz_gbs fuzz_gym fuzz_hes fuzz_kss fuzz_nsf fuzz_nsfe fuzz_sap fuzz_sp2 fuzz_spc fuzz_vgm fuzz_vgz`)

Each loader starts with a tag check, and a mutator breaks a tag within a few steps, so the harness rewrites the tag
bytes before loading and the mutations go to the inner structure. The bytes rewritten are exactly what the loader checks:

| Harness | Rewritten bytes | Why that many |
|---|---|---|
| `fuzz_nsf` | `NESM\x1A` | the loader compares 5 bytes |
| `fuzz_nsfe` | `NSFE` | 4 bytes, then chunks `INFO ... DATA ... NEND` |
| `fuzz_gbs` | `GBS` | the loader compares 3 bytes; byte 3 is the version field and stays mutable |
| `fuzz_ay` | `ZXAYEMUL` | 8 bytes |
| `fuzz_hes` | `HESM` | 4 bytes |
| `fuzz_kss` | `KS` plus `SX` or `CC` | two tags are accepted (`KSSX`, `KSCC`); the harness keeps the arm the mutator chose |
| `fuzz_sap` | `SAP\r\n` | 5 bytes, then a text header |
| `fuzz_gym` | `GYMX`, only if the first byte is above 3 | a first byte of 0..3 selects the header-less GYM stream, which the loader also accepts |
| `fuzz_spc` | the 27-byte `SNES-SPC700 Sound File Data` | |
| `fuzz_sp2` | `KSPC\x1A\x01` | the loader also checks the end-of-text byte and major version 1 |
| `fuzz_vgm` | `Vgm ` | |
| `fuzz_vgz` | `\x1F\x8B` | only the gzip magic; the rest of the gzip container is mutated raw, so this harness mostly tests zlib handling plus the inflated-size limits |

**`fuzz_vgm` also clamps the YM2612 clock** (le32 at offset 0x2C, bit 30 is the dual-chip flag) to 16 MHz, twice the real
7.67 MHz. libgme resamples the FM output by clock/144 against the 44.1 kHz output, so a mutated field of 1.95 GHz made the first
`gme_play` of a 353-byte file take 4.5 s under ASan. Before the clamp the harness ran at 3.7 execs per CPU-second; after it, 19.0
(`results/harness_speed_all_runs.csv`, runs `speed2-` and `speed3-`, host load 37-55). The cost: nothing that depends on an extreme
FM clock is reachable through `fuzz_vgm`. `FUZZ_NO_CLAMP=1` turns the clamp off when an input has to be replayed as stored.
`fuzz_vgz` cannot do this (the field is inside the compressed stream) and stays slow: 13.8 execs per CPU-second.

The cost of the tag fix-up: bytes 0..len-1 of a stored corpus file are meaningless, and the dispatch in `gme_open_data` is
not tested here. `fuzz_open_any` covers that.

## `fuzz_open_any`

The obvious single harness: `gme_identify_header` (4 bytes, if the input has them) then `gme_open_data` for the info pass
and for the playback pass, no tag fix-up. It is kept as arm "U" of the ablation, the baseline the format harnesses must beat.

## `fuzz_m3u`

API under test: `gme_load_m3u_data`, then `gme_track_count`, `gme_track_info` (up to 16 entries), `gme_start_track` and one
`gme_play` on the first and last playlist entry, then `gme_clear_playlist`. The M3U parser (`M3u_Playlist.cpp`, about 500 lines) edits
its private copy of the text in place: comment fields (`# Game:` style and `# @TITLE` style, plus a continuation line), `file::TYPE`
suffixes, decimal or `$hex` track numbers, escaped commas, times such as `1:30.500`, intro/loop markers. The music file the playlist
belongs to is not the interesting input, so a valid 3-track NSF (`seeds/nsf/tracks3.bin`, compiled in through a header that
`build.sh` generates) is loaded first and the whole fuzz input is the playlist. Precondition from `gme.h`: the playlist "must be
done after loading music"; every track index passed on is below `gme_track_count`, which the playlist can change. `-max_len` is 4096.
Measured: about 3,400 execs per second per core on its three seeds with the dictionary, with no finding in 20 s.

## API-level harnesses of round 2

These four do not fuzz a file format. They fuzz the way a program uses the library, which the format harnesses never exercise. All four
include `fuzz/fmt_table.h`, a runtime table of the 12 types with the exact tag each loader checks (same bytes as `fuzz_format.cc`), and
`fuzz/common.h` for the exact-size input copy. Their seeds are built by `scripts/gen_seeds.py` from the valid seeds of round 1
(`seeds/tracks`, `seeds/reader`, `seeds/file`, `seeds/control`, all under 2 KB except the SPC ones).

**`fuzz_tracks`** (`gme_fixed_track_count`, `gme_load_tracks`, then info, start and one short play). `gme_load_tracks` loads "multiple single-track
music files" and only works for a type whose fixed track count is 1 (GYM, SPC, VGM, VGZ, found at start-up by asking `gme_fixed_track_count`
for every type). Input: type byte, file count 1..4, little-endian size hints, payload. The sizes handed to the library always sum to the
bytes of the exact-size buffer; a count of 0 is never generated (the library then indexes the second element of a one-element
array, which is a use the header does not allow).

**`fuzz_reader`** (`gme_load_custom`, `Callback_Reader`). The callback serves exactly the bytes asked for from an exact-size copy and
fails the k-th call (k from the first byte), so the error return of every read in every loader runs, and the declared file size can be
one byte too long, half, or 4 KB too long. This is the only way to reach a half-finished load: `Mem_File_Reader` never fails.

**`fuzz_file`** (`gme_open_file`, `gme_load_file`, `Std_File_Reader`, `get_gzip_eof`). The input is written to a file in `/dev/shm` named
with the process id, with an extension chosen by the first byte (or none, to force detection from the first four bytes), then opened
by path. The gzip trailer of a file (the last four bytes, "uncompressed size") is read by `get_gzip_eof` and used to size a buffer;
that is input data on this path and not on the memory path. A file left by a crashed process is removed at the next start (pid not alive).

**`fuzz_control`** (`gme_seek`, `gme_seek_samples`, `gme_seek_scaled`, `gme_set_tempo`, `gme_mute_voice(s)`, `gme_set_equalizer`,
`gme_set_stereo_depth`, `gme_disable_echo`, `gme_enable_accuracy`, `gme_set_fade(_msecs)`, `gme_ignore_silence`, `gme_voice_name`, `gme_tell*`,
`gme_type*`, `gme_new_emu_multi_channel`, `gme_clear_playlist`, a second `gme_load_data` on the same emulator, `gme_play` with sizes from 1 to 128
frames). One valid embedded file per type (generated into `seed_embed.h` by `build.sh`) is loaded; the fuzz input is an operation stream:
byte 0 picks the type, byte 1 the options (multi-channel, sample rate, whether track 0 is started), then at most 48 operations, with a budget
of 4 s of emulated audio for play and seek together. Every argument stays in the range `gme.h` documents (tempo 0.02..4.0, equalizer treble
-50..+5 and bass 1..16000, stereo depth 0..1, voice index below `gme_voice_count`, play counts a multiple of the emulator's channel count: 2,
or 16 when `gme_multi_channel` is true, and no play or seek unless the last `gme_start_track` succeeded).

**Short play.** `fuzz_tracks`, `fuzz_reader` and `fuzz_file` play 1024 samples of the first and last track (`quick_play_pass` in `common.h`)
and not the 3 x 2048 of `play_pass`: after a successful load the emulator holds the same state as after `gme_load_data`, which the format harnesses
already play. The first version of `fuzz_reader` with the long pass ran at 3.7 execs per CPU-second; the load itself costs about 1 ms and the six
`gme_play` calls about 17 ms under ASan (`results/harness_speed_all_runs.csv`, run `speed4-`).

**FM clock clamp.** The YM2612 clock clamp of `fuzz_vgm` is now in `common.h` and is applied by `fix_tag` for the VGM type, so the three
API-level harnesses that can load a VGM do not spend their time on the 4-6 s units it removes (the first `fuzz_reader` run had two such units that
took 6 s each, which is what held it at 3.7).

## Build flags

All flavours are compiled with `-DNDEBUG`, as CMake's Release and RelWithDebInfo builds do. With asserts on, libgme aborts at the
first violated invariant, which is a denial of service in debug builds only, and the memory error the assert was guarding is never
reached. Several of the 0.6.6 fixes replaced an assert with a real check ("Even at release builds!"). A 5-minute ablation run with
asserts on spent most of its time restarting after `SIGABRT` on one of them, so the runs were discarded and repeated with `NDEBUG`.

## The OSS-Fuzz build

`oss-fuzz/projects/game-music-emu/build.sh` compiles the same 18 targets against the library built with OSS-Fuzz's own flags
(`$CFLAGS`, `$CXXFLAGS`, `$LIB_FUZZING_ENGINE`). Differences from `scripts/build.sh`, all deliberate: `-DNDEBUG` is added by hand
(OSS-Fuzz's flags do not carry it); zlib 1.3.1 is built from source with the same flags; the public UBSan ignorelist is passed to
the library; `-fno-sanitize=vptr` is added to the C++ flags, because the library compiles with `-fno-rtti` and clang refuses the
combination; seed zips are flattened copies of `seeds/`; every `.options` file has `max_len` and `[asan] detect_leaks = 0`, because
the empty input leaks in the library (README, "What didn't work") and libFuzzer always runs it first. The directory is a generated
copy of `fuzz/`, `seeds/` and `dict/` (`scripts/ossfuzz_sync.py`; `tests/test_ossfuzz.py` fails if it drifts), because OSS-Fuzz
uses the project directory as the only Docker build context.

## Seeds and dictionaries

`scripts/gen_seeds.py` builds 2-4 valid, playable files per type from the header structs in `gme/*_Emu.h` at the pinned
commit. Each carries a few opcodes of the emulated CPU that write to the sound chip and return. The upstream sample files
`test.nsf`, `test.vgz`, `test.m3u` are copied in. `dict/*.dict` has the tags, chunk ids, header keywords and boundary values.
`tests/test_seeds.py` loads every seed under ASan+UBSan and plays about a second of it.

One seed I wanted and could not use: a VGM file with a YM2413 (FM) chip. The default CMake build compiles the stub
`gme/Ym2413_Emu.cpp`, which answers "YM2413 FM sound isn't supported", so such a file never loads in the shipped configuration.
