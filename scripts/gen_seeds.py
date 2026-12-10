#!/usr/bin/env python3
"""Generate the seed corpus: a few minimal, valid, playable files per game-music type.

Usage: python scripts/gen_seeds.py seeds/            (deterministic: running it twice gives identical bytes)

Why generated and not downloaded: real chiptune files are copyrighted and nothing in the method needs them.
Each file is built from the header structs in gme/*_Emu.h at the pinned commit and carries a tiny program for the
emulated CPU (a few opcodes that write to the sound chip and return), so the fuzzer starts with inputs that already
reach the emulator, not just the loader. The upstream sample files (test.nsf, test.vgz, test.m3u) are copied in too.

Layout facts (offsets, which field is big/little endian) are noted next to the code that uses them. They were read
from the loaders; tests/test_seeds.py loads every seed with the sanitizer build, so a wrong offset fails there.
"""
import gzip
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def pad(s: bytes, n: int) -> bytes:
    """Fixed-width, NUL padded text field."""
    assert len(s) <= n
    return s + b"\0" * (n - len(s))


def le16(v): return struct.pack("<H", v)
def le32(v): return struct.pack("<I", v)
def be16(v): return struct.pack(">H", v)


# ---------------------------------------------------------------- 6502 (NSF, NSFE, SAP) helpers
def sta(addr: int, val: int) -> bytes:
    """LDA #val ; STA addr   (6502)"""
    return bytes([0xA9, val, 0x8D, addr & 0xFF, addr >> 8])


NES_INIT = (sta(0x4015, 0x0F) + sta(0x4000, 0xBF) + sta(0x4002, 0xFD) + sta(0x4003, 0x00)
            + sta(0x4004, 0x7F) + sta(0x4006, 0x80) + sta(0x4008, 0xFF) + sta(0x400A, 0x40)
            + sta(0x400C, 0x3F) + sta(0x400E, 0x04) + sta(0x400F, 0x08) + b"\x60")
# play routine: INC $0200 ; LDA $0200 ; STA $4002 ; RTS   (the pitch changes every frame)
NES_PLAY = bytes([0xEE, 0x00, 0x02, 0xAD, 0x00, 0x02, 0x8D, 0x02, 0x40, 0x60])

# Expansion chips of the NSF format: one write each so the chip code is entered by the seed itself.
NES_CHIPS = (sta(0x9000, 0x8F) + sta(0x9001, 0x40) + sta(0x9002, 0x80)        # VRC6 pulse 1
             + sta(0xA000, 0x8F) + sta(0xB000, 0x3F) + sta(0xB001, 0x20) + sta(0xB002, 0x80)  # VRC6 pulse 2 + saw
             + sta(0x9010, 0x30) + sta(0x9030, 0x10)                                  # VRC7: reg select, data
             + sta(0x4023, 0x03) + sta(0x4080, 0x80) + sta(0x4082, 0x40) + sta(0x4083, 0x00)  # FDS
             + sta(0x5015, 0x03) + sta(0x5000, 0xBF) + sta(0x5002, 0x40) + sta(0x5003, 0x08)  # MMC5
             + sta(0xF800, 0x7F) + sta(0x4800, 0x20)                                  # Namco 163
             + sta(0xC000, 0x08) + sta(0xE000, 0x0F))                                # Sunsoft 5B


def nes_rom(chips: bool) -> bytes:
    init = NES_INIT[:-1] + (NES_CHIPS if chips else b"") + b"\x60"
    init = init.ljust(0x20, b"\xEA")           # NOP padding; play routine starts at load_addr + 0x20
    return init + NES_PLAY


def make_nsf(chips=0, tracks=1, expansion=False, first=1) -> bytes:
    # header_t (0x80 bytes): tag[5] vers track_count first_track load[2] init[2] play[2] game[32] author[32]
    # copyright[32] ntsc_speed[2] banks[8] pal_speed[2] speed_flags chip_flags unused[4]
    h = b"NESM\x1A" + bytes([1, tracks, first]) + le16(0x8000) + le16(0x8000) + le16(0x8020)
    h += pad(b"seed game", 32) + pad(b"seed author", 32) + pad(b"2026", 32)
    h += le16(16639) + bytes(8) + le16(19997) + bytes([0, chips]) + bytes(4)
    assert len(h) == 0x80
    return h + nes_rom(expansion)


def nsfe_chunk(tag: bytes, body: bytes) -> bytes:
    return le32(len(body)) + tag + body


def make_nsfe(tracks=1, tags=False, chips=0, expansion=False) -> bytes:
    # nsfe_info_t (16 bytes): load[2] init[2] play[2] speed_flags chip_flags track_count first_track(0 based) unused[6]
    info = le16(0x8000) + le16(0x8000) + le16(0x8020) + bytes([0, chips, tracks, 0]) + bytes(6)
    out = b"NSFE" + nsfe_chunk(b"INFO", info)
    if tags:
        out += nsfe_chunk(b"auth", b"seed game\0seed author\0seed copyright\0seed dumper\0")
        out += nsfe_chunk(b"time", b"".join(le32(1000 * (i + 1)) for i in range(tracks)))
        out += nsfe_chunk(b"tlbl", b"".join(b"track %d\0" % i for i in range(tracks)))
        out += nsfe_chunk(b"plst", bytes(range(tracks)))
        out += nsfe_chunk(b"BANK", bytes(8))
        out += nsfe_chunk(b"xxxx", b"skippable")        # lower-case-first tags may be skipped by the loader
    out += nsfe_chunk(b"DATA", nes_rom(expansion)) + nsfe_chunk(b"NEND", b"")
    return out


# ---------------------------------------------------------------- Game Boy (GBS)
def gb_ldh(reg: int, val: int) -> bytes:
    """LD A,val ; LDH (0xFF00+reg),A   (LR35902)"""
    return bytes([0x3E, val, 0xE0, reg])


def make_gbs(tracks=1, timer_mode=0) -> bytes:
    # header_t (112 bytes): tag[3] vers track_count first_track load[2] init[2] play[2] stack[2] timer_modulo
    # timer_mode game[32] author[32] copyright[32]
    init = (gb_ldh(0x26, 0x80) + gb_ldh(0x24, 0x77) + gb_ldh(0x25, 0xFF) + gb_ldh(0x11, 0x80)
            + gb_ldh(0x12, 0xF0) + gb_ldh(0x13, 0x00) + gb_ldh(0x14, 0x87)
            + gb_ldh(0x16, 0xF0) + gb_ldh(0x18, 0x40) + gb_ldh(0x19, 0x87)        # square 2
            + gb_ldh(0x1A, 0x80) + gb_ldh(0x1C, 0x20) + gb_ldh(0x1E, 0x87)        # wave channel
            + gb_ldh(0x21, 0xF0) + gb_ldh(0x22, 0x33) + gb_ldh(0x23, 0x80) + b"\xC9")  # noise
    init = init.ljust(0x20, b"\x00")
    play = b"\xC9"
    h = b"GBS" + bytes([1, tracks, 1]) + le16(0x400) + le16(0x400) + le16(0x420) + le16(0xFFFE)
    h += bytes([0x00, timer_mode]) + pad(b"seed game", 32) + pad(b"seed author", 32) + pad(b"2026", 32)
    assert len(h) == 112
    return h + init + play


# ---------------------------------------------------------------- ZX Spectrum (AY)
def make_ay(tracks=1) -> bytes:
    """AY layout (all offsets in the file are 16-bit big-endian and RELATIVE to the field that holds them):
    0x00 'ZXAYEMUL' | 0x08 vers | 0x09 player | 0x0A unused[2] | 0x0C author rel | 0x0E comment rel |
    0x10 max_track | 0x11 first_track | 0x12 track_info rel (-> table of 4-byte entries: name rel, data rel)
    track data (14 bytes): [4..5] length in frames, [8] A/B/D/H init, [9] flags/C/E/L init, [10] -> 6-byte
    block {sp, init, play}, [12] -> block table {addr, len, rel} terminated by addr 0, which the loader only
    looks at when 8+ bytes remain, so the code bytes are placed after the table."""
    out = bytearray(0x14)
    out[0:8] = b"ZXAYEMUL"
    out[8] = 0; out[9] = 0
    out[0x10] = tracks - 1
    out[0x11] = 0
    table_at = 0x14
    out += bytes(4 * tracks)
    def put_rel(field_at, target):
        out[field_at:field_at + 2] = struct.pack(">h", target - field_at)
    put_rel(0x12, table_at)
    author_at = len(out); out += b"seed author\0"
    put_rel(0x0C, author_at)
    comment_at = len(out); out += b"seed comment\0"
    put_rel(0x0E, comment_at)
    code = (bytes([0x01, 0xFD, 0xFF, 0x3E, 0x08, 0xED, 0x79, 0x01, 0xFD, 0xBF, 0x3E, 0x0F, 0xED, 0x79])   # reg 8 = 15
            + bytes([0x01, 0xFD, 0xFF, 0x3E, 0x00, 0xED, 0x79, 0x01, 0xFD, 0xBF, 0x3E, 0x80, 0xED, 0x79])  # reg 0 = 0x80
            + bytes([0x01, 0xFD, 0xFF, 0x3E, 0x07, 0xED, 0x79, 0x01, 0xFD, 0xBF, 0x3E, 0x3E, 0xED, 0x79])  # mixer
            + b"\xC9")
    code = code.ljust(0x30, b"\x00") + b"\xC9" + bytes(8)          # play routine (RET) at +0x30
    track_data_at = []
    for t in range(tracks):
        name_at = len(out); out += b"track %d\0" % t
        put_rel(table_at + 4 * t, name_at)
        data_at = len(out); out += bytes(14)
        track_data_at.append(data_at)
        put_rel(table_at + 4 * t + 2, data_at)
        out[data_at + 4:data_at + 6] = be16(50 * (t + 1))
        out[data_at + 8] = 0; out[data_at + 9] = 0
    for t, data_at in enumerate(track_data_at):
        more_at = len(out); out += be16(0xF000) + be16(0x8000) + be16(0x8030)     # sp, init, play
        put_rel(data_at + 10, more_at)
        blocks_at = len(out); out += bytes(12)
        put_rel(data_at + 12, blocks_at)
        out[blocks_at:blocks_at + 4] = be16(0x8000) + be16(len(code))
    code_at = len(out); out += code
    for data_at in track_data_at:
        blocks_at = data_at + 12 + struct.unpack(">h", bytes(out[data_at + 12:data_at + 14]))[0]
        put_rel(blocks_at + 4, code_at)
    return bytes(out)


# ---------------------------------------------------------------- PC Engine (HES)
def make_hes(tracks=1) -> bytes:
    """0x20 header: 'HESM' vers first_track init[2] banks[8] 'DATA' size[4] addr[4] unused[4].
    banks[i] = what is mapped at page i (8 KB each): 0xFF I/O (PSG at $0800), 0xF8 RAM, 0x00.. ROM bank."""
    def psg(reg, val):  # LDA #val ; STA $08xx
        return sta(0x0800 + reg, val)
    code = (psg(0, 0) + psg(1, 0xFF) + psg(2, 0x80) + psg(3, 0x00) + psg(4, 0x9F) + psg(5, 0xFF)
            + psg(0, 1) + psg(2, 0x40) + psg(4, 0x9F) + psg(5, 0xFF) + b"\x60")
    code = code.ljust(0x40, b"\xEA")
    h = b"HESM" + bytes([0, 0]) + le16(0xA000) + bytes([0xFF, 0xF8, 0xF9, 0xFA, 0xFB, 0x00, 0x01, 0x02])
    h += b"DATA" + le32(len(code)) + le32(0) + bytes(4)
    assert len(h) == 0x20
    return h + code


# ---------------------------------------------------------------- MSX / SMS (KSS)
def z80_out(port: int, val: int) -> bytes:
    """LD A,val ; OUT (port),A"""
    return bytes([0x3E, val, 0xD3, port])


def make_kss(kind="msx", tag=b"KSSX", ext=False, tracks=1) -> bytes:
    """header (0x10): tag[4] load[2] size[2] init[2] play[2] first_bank bank_mode extra_header device_flags.
    Optional 0x10 extended header (KSSX only): data_size[4] unused[4] first_track[2] last_track[2] 4 volumes."""
    if kind == "msx":
        init = z80_out(0xA0, 7) + z80_out(0xA1, 0x3E) + z80_out(0xA0, 8) + z80_out(0xA1, 0x0F) \
            + z80_out(0xA0, 0) + z80_out(0xA1, 0x80) + b"\xC9"
        flags = 0x00
    else:  # Sega Master System PSG: port 0x7F
        init = z80_out(0x7F, 0x90) + z80_out(0x7F, 0x8F) + z80_out(0x7F, 0x0A) + z80_out(0x7F, 0xB0) + b"\xC9"
        flags = 0x02
    init = init.ljust(0x20, b"\x00")
    code = init + b"\xC9"
    extra = 0x10 if (ext and tag == b"KSSX") else 0
    h = tag + le16(0x4000) + le16(len(code)) + le16(0x4000) + le16(0x4020) + bytes([0, 0, extra, flags])
    body = b""
    if extra:
        body += le32(0) + bytes(4) + le16(0) + le16(tracks - 1) + bytes([0x20, 0x20, 0x20, 0x20])
    return h + body + code


# ---------------------------------------------------------------- Atari (SAP)
def make_sap(stereo=False, songs=1, fastplay=312) -> bytes:
    txt = b'SAP\r\nAUTHOR "seed author"\r\nNAME "seed song"\r\nDATE "2026"\r\n'
    txt += b"SONGS %d\r\nTYPE B\r\nINIT 0800\r\nPLAYER 0820\r\n" % songs
    if stereo:
        txt += b"STEREO\r\n"
    if fastplay != 312:
        txt += b"FASTPLAY %d\r\n" % fastplay
    init = (sta(0xD208, 0x00) + sta(0xD20F, 0x03) + sta(0xD200, 0x20) + sta(0xD201, 0xAF)
            + sta(0xD202, 0x40) + sta(0xD203, 0xA8))
    if stereo:
        init += sta(0xD210, 0x30) + sta(0xD211, 0xAF)
    init += b"\x60"
    init = init.ljust(0x20, b"\xEA")
    play = sta(0xD200, 0x30) + b"\x60"
    block = init + play
    return txt + b"\xFF\xFF" + le16(0x0800) + le16(0x0800 + len(block) - 1) + block


# ---------------------------------------------------------------- Mega Drive (GYM)
def fm_patch(port_cmd=1) -> bytes:
    """Writes a plain FM voice for channel 1 (YM2612 port 0) and keys it on: GYM command 1 = port-0 write."""
    w = lambda reg, val: bytes([port_cmd, reg, val])
    out = w(0x22, 0x00) + w(0x27, 0x00) + w(0x28, 0x00)
    for op in (0x30, 0x34, 0x38, 0x3C):
        out += w(op, 0x01)
    for op, tl in ((0x40, 0x20), (0x44, 0x20), (0x48, 0x20), (0x4C, 0x00)):
        out += w(op, tl)
    for base, val in ((0x50, 0x1F), (0x60, 0x00), (0x70, 0x00), (0x80, 0x0F), (0x90, 0x00)):
        for op in (0, 4, 8, 12):
            out += w(base + op, val)
    out += w(0xB0, 0x07) + w(0xB4, 0xC0) + w(0xA4, 0x22) + w(0xA0, 0x69) + w(0x28, 0xF0)
    return out


def make_gym(headerless=False) -> bytes:
    psg = b"".join(bytes([3, v]) for v in (0x9F, 0xBF, 0xDF, 0xFF, 0x8A, 0x0F, 0x90))   # command 3 = PSG write
    frame1 = fm_patch() + psg + b"\x00"
    frame2 = bytes([1, 0xA0, 0x80]) + bytes([2, 0xB4, 0xC0]) + bytes([1, 0x2B, 0x80, 1, 0x2A, 0x55, 1, 0x2A, 0xAA]) + b"\x00"
    frame3 = bytes([1, 0x28, 0x00]) + bytes([3, 0xFF]) + b"\x00"
    stream = frame1 + frame2 + frame1[-8:] + frame3 + b"\x00" * 3
    if headerless:
        return stream
    # header_t (428 bytes): tag[4] song[32] game[32] copyright[32] emulator[32] dumper[32] comment[256] loop_start[4] packed[4]
    h = b"GYMX" + pad(b"seed song", 32) + pad(b"seed game", 32) + pad(b"2026", 32) + pad(b"fuzz", 32)
    h += pad(b"dumper", 32) + pad(b"seed comment", 256) + le32(0) + le32(0)
    assert len(h) == 428
    return h + stream


# ---------------------------------------------------------------- SNES (SPC, SP2)
SPC_CODE_AT, SPC_DIR_AT, SPC_SAMPLE_AT = 0x0200, 0x0300, 0x0400


def spc_program(pitch_hi=0x10) -> bytes:
    """SPC700 code: MOV $F2,#reg ; MOV $F3,#val for each DSP register, then BRA $ (loop). Opcode 0x8F is MOV dp,#imm
    with operand order <imm> <dp>."""
    w = lambda reg, val: bytes([0x8F, reg, 0xF2, 0x8F, val, 0xF3])
    prog = (w(0x6C, 0x20) + w(0x0C, 0x7F) + w(0x1C, 0x7F) + w(0x2C, 0x00) + w(0x3C, 0x00) + w(0x4D, 0x00)
            + w(0x5D, SPC_DIR_AT >> 8) + w(0x00, 0x7F) + w(0x01, 0x7F) + w(0x02, 0x00) + w(0x03, pitch_hi)
            + w(0x04, 0x00) + w(0x05, 0xFF) + w(0x06, 0xE0) + w(0x07, 0x7F) + w(0x4C, 0x01))
    return prog + bytes([0x2F, 0xFE])


def spc_ram(pitch_hi=0x10) -> bytearray:
    ram = bytearray(0x10000)
    prog = spc_program(pitch_hi)
    ram[SPC_CODE_AT:SPC_CODE_AT + len(prog)] = prog
    ram[SPC_DIR_AT:SPC_DIR_AT + 4] = le16(SPC_SAMPLE_AT) + le16(SPC_SAMPLE_AT)         # start, loop
    # one BRR block: header 0xC3 = range 12, filter 0, loop + end flags; 8 data bytes = a square wave
    ram[SPC_SAMPLE_AT:SPC_SAMPLE_AT + 9] = bytes([0xC3, 0x77, 0x77, 0x77, 0x77, 0x99, 0x99, 0x99, 0x99])
    return ram


def make_spc(pitch_hi=0x10, xid6=False) -> bytes:
    # header (0x100): tag[35] format version pc[2] a x y psw sp unused[2] song[32] game[32] dumper[16] comment[32]
    # date[11] len_secs[3] fade_msec[4] author[32] mute emulator unused2[46]
    h = bytearray(0x100)
    h[0:35] = b"SNES-SPC700 Sound File Data v0.30\x1A\x1A"
    h[0x23] = 26; h[0x24] = 30
    h[0x25:0x27] = le16(SPC_CODE_AT)
    h[0x27:0x2C] = bytes([0, 0, 0, 0, 0xEF])
    h[0x2E:0x4E] = pad(b"seed song", 32); h[0x4E:0x6E] = pad(b"seed game", 32)
    h[0x6E:0x7E] = pad(b"dumper", 16); h[0x7E:0x9E] = pad(b"seed comment", 32)
    h[0x9E:0xA9] = pad(b"01/01/2026", 11); h[0xA9:0xAC] = b"005"; h[0xAC:0xB1] = b"01000"
    h[0xB0:0xD0] = pad(b"seed author", 32)
    dsp = bytearray(128); dsp[0x6C] = 0x20; dsp[0x5D] = SPC_DIR_AT >> 8
    out = bytes(h) + bytes(spc_ram(pitch_hi)) + bytes(dsp) + bytes(64) + bytes(64)
    assert len(out) == 0x10200, len(out)
    if xid6:
        def blk(i, t, data):  # id, type 1 = text, length le16, data padded to 4 bytes
            data = data + b"\0" * (-len(data) % 4)
            return bytes([i, t]) + le16(len(data)) + data
        body = blk(1, 1, b"xid song\0") + blk(2, 1, b"xid game\0") + blk(3, 1, b"xid artist\0") \
            + blk(0x13, 1, b"xid publisher\0") + bytes([0x14, 0]) + le16(1995)
        out += b"xid6" + le32(len(body)) + body
    return out


def make_sp2(tracks=1, ext=False) -> bytes:
    """header (16): 'KSPC' 0x1A major=1 minor count[2] reserved[7]; then `tracks` 1024-byte blocks
    {block_map[512] = 256 x u16 index into RAM blocks, dsp[128], ipl[64], cpu_regs[7], ...text fields...,
    extended_data_ptr[4]}; then 256-byte RAM blocks; then optional extended metadata (type,len,bytes ... 0)."""
    ram_blocks = [bytes(256)] * 1                       # block 0: zero page used for every unmapped 256-byte page
    code = bytes(spc_ram()[SPC_CODE_AT:SPC_CODE_AT + 256]); dirp = bytes(spc_ram()[SPC_DIR_AT:SPC_DIR_AT + 256])
    smp = bytes(spc_ram()[SPC_SAMPLE_AT:SPC_SAMPLE_AT + 256])
    ram_blocks += [code, dirp, smp]
    page_map = {SPC_CODE_AT >> 8: 1, SPC_DIR_AT >> 8: 2, SPC_SAMPLE_AT >> 8: 3}
    blocks = b""
    ram_area_at = 16 + 1024 * tracks
    ext_at = ram_area_at + 256 * len(ram_blocks)
    for t in range(tracks):
        bmap = b"".join(le16(page_map.get(i, 0)) for i in range(256))
        dsp = bytearray(128); dsp[0x6C] = 0x20; dsp[0x5D] = SPC_DIR_AT >> 8
        b = bmap + bytes(dsp) + bytes(64) + bytes([0x00, 0x02, 0, 0, 0, 0, 0xEF]) + bytes([0])   # cpu_regs[7] + channel_disable
        b += bytes([0x01, 0x01, 0x20, 0x26]) + le32(64000 * 5) + le32(64000) + le32(0x10000)  # date, play, fade, amp
        b += bytes([0, 0]) + le16(0) + le16(1995) + le16(0) + bytes(32)             # emulator ost_disk ost_track year boot reserved
        b += pad(b"sp2 song %d" % t, 32) + pad(b"sp2 game", 32) + pad(b"sp2 artist", 32) + pad(b"dumper", 32)
        b += pad(b"comment", 32) + pad(b"ost", 32) + pad(b"publisher", 32) + pad(b"file.spc", 28)
        b += le32(ext_at if ext else 0)
        assert len(b) == 1024, len(b)
        blocks += b
    out = b"KSPC\x1A\x01\x00" + le16(tracks) + bytes(7) + blocks + b"".join(ram_blocks)
    if ext:
        out += bytes([1, 6]) + b"extra\0" + bytes([2, 4]) + b"game" + bytes([0])
    return out


# ---------------------------------------------------------------- Sega (VGM, VGZ)
def gd3(song=b"seed song", game=b"seed game") -> bytes:
    """GD3 tag: 'Gd3 ' version 1.00 size, then 11 NUL-terminated UTF-16LE strings (name, game, system, author x EN/JP...)."""
    strs = [song, song, game, game, b"Mega Drive", b"Mega Drive", b"author", b"author", b"2026", b"fuzz", b"notes"]
    body = b"".join(s.decode().encode("utf-16-le") + b"\0\0" for s in strs)
    return b"Gd3 " + le32(0x100) + le32(len(body)) + body


def vgm_file(cmds: bytes, psg=3579545, ym2413=0, ym2612=0, loop_at=None, samples=44100) -> bytes:
    """Header 0x40: 'Vgm ' eof_off version psg ym2413 gd3_off total_samples loop_off loop_samples rate nf nw unused
    ym2612 ym2151 data_off unused[8]. gd3_off is relative to 0x14, eof_off to 0x04, data_off to 0x34."""
    h = bytearray(0x40)
    h[0:4] = b"Vgm "
    h[8:12] = le32(0x150); h[0x0C:0x10] = le32(psg); h[0x10:0x14] = le32(ym2413)
    h[0x18:0x1C] = le32(samples); h[0x24:0x28] = le32(60)
    h[0x28:0x2A] = le16(9); h[0x2A] = 16
    h[0x2C:0x30] = le32(ym2612)
    h[0x34:0x38] = le32(0x0C)
    body = bytes(cmds)
    gd3_at = 0x40 + len(body)
    h[0x14:0x18] = le32(gd3_at - 0x14)
    if loop_at is not None:
        h[0x1C:0x20] = le32(loop_at - 0x1C); h[0x20:0x24] = le32(samples // 2)   # loop_at is a file offset
    out = bytes(h) + body + gd3()
    out = out[:4] + le32(len(out) - 4) + out[8:]
    return out


def vgm_psg() -> bytes:
    c = bytes([0x4F, 0xFF]) + b"".join(bytes([0x50, v]) for v in (0x9F, 0xBF, 0xDF, 0xFF, 0x8A, 0x0F, 0x90, 0xE4))
    c += bytes([0x62, 0x50, 0x93, 0x50, 0xA2, 0x61]) + le16(1000) + bytes([0x63, 0x66])
    return vgm_file(c)


def vgm_genesis() -> bytes:
    c = fm_patch(0x52)                                       # 0x52 = YM2612 port-0 write (same command shape as GYM 1)
    c += bytes([0x53, 0xB4, 0xC0, 0x52, 0x2B, 0x80])         # port 1 write, DAC enable
    c += bytes([0x67, 0x66, 0x00]) + le32(8) + bytes([0x10, 0x30, 0x50, 0x70, 0x90, 0xB0, 0xD0, 0xF0])  # PCM data block
    c += bytes([0xE0]) + le32(0) + bytes([0x80, 0x81, 0x62]) + bytes([0x50, 0x9F, 0x63, 0x66])
    return vgm_file(c, ym2612=7670454)


def vgm_ym2413() -> bytes:
    # Not used as a seed: the default CMake build compiles the stub gme/Ym2413_Emu.cpp ("disable support for this
    # chip"), so the library answers "YM2413 FM sound isn't supported" and the file never loads.
    w = lambda r, v: bytes([0x51, r, v])
    c = w(0x30, 0x10) + w(0x10, 0x80) + w(0x20, 0x18) + w(0x0E, 0x20) + bytes([0x62]) + w(0x20, 0x08) + bytes([0x63, 0x66])
    return vgm_file(c, psg=0, ym2413=3579545)


def vgm_loop() -> bytes:
    c = bytes([0x50, 0x9F, 0x50, 0xBF, 0x62])
    loop_at = 0x40 + len(c)
    c += bytes([0x50, 0x8A, 0x62, 0x66])
    return vgm_file(c, loop_at=loop_at)


def vgz(data: bytes) -> bytes:
    # mtime=0 keeps the output byte-identical between runs
    return gzip.compress(data, compresslevel=9, mtime=0)


# ---------------------------------------------------------------- M3U playlists (gme/M3u_Playlist.cpp)
def m3u_tags() -> bytes:
    """Every comment form the parser knows ("# Field: text", "# @FIELD text" and a continuation line) plus one entry."""
    lines = ["# Game: Seed Game", "# Composer: Seed Composer", "# Artist: Seed Artist", "# Copyright: 1990",
             "# Engineer: E", "# Ripping: R", "# Tagging: T", "# @DATE 1990", "# @SEQUENCER S", "# second line of a value",
             "", "seed.nsf::NSF,$01,First,1:30,0:10-,0:05,2"]
    return ("\n".join(lines) + "\n").encode()


def m3u_playlist() -> bytes:
    """Entries with all eight fields, hex and decimal tracks, escaped commas, a ::TYPE suffix, CR LF line ends."""
    lines = ["# @TITLE Seed", "seed.nsf::NSF,1,First song,1:30,0:10-,0:05,2",
             "seed.nsf::NSF,$02,Second\\, song,1:30.500,-,5,3", "seed.nsf,3,Third,2:00,,,",
             "other.spc,,,0:20", "# @ARTIST A"]
    return ("\r\n".join(lines) + "\r\n").encode()



# ---------------------------------------------------------------- inputs of the API-level harnesses (round 2)
# Layouts are documented at the top of fuzz/fuzz_tracks.cc, fuzz_reader.cc, fuzz_file.cc, fuzz_control.cc. Type indexes are those of
# the table in fuzz/fmt_table.h (alphabetical: ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz).
FMT_INDEX = {n: i for i, n in enumerate("ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz".split())}
TRACK_INDEX = {"gym": 0, "spc": 1, "vgm": 2, "vgz": 3}      # fuzz_tracks keeps the types whose fixed track count is 1, in table order


def tracks_input(fmt, files):
    """[type][count-1][le16 sizes of all but the last file][files...]"""
    out = bytes([TRACK_INDEX[fmt], len(files) - 1])
    for f in files[:-1]:
        out += le16(len(f))
    return out + b"".join(files)


def reader_input(fmt, data, fail_at=0, mode=0):
    """[k][type][size mode][file]"""
    return bytes([fail_at, FMT_INDEX[fmt], mode]) + data


def file_input(fmt, data):
    """[type index (13th value = a name with no known extension)][file]"""
    return bytes([FMT_INDEX[fmt] if fmt else 12]) + data


# fuzz_control operation stream. op numbers are those of the switch in fuzz_control.cc (opcode byte modulo 20); arguments are
# little-endian and read by u8()/u16()/u32() in the order the case reads them.
def op(code, *args):
    """args are (value, width) pairs; a bare int is one byte."""
    out = bytes([code])
    for a in args:
        v, w = a if isinstance(a, tuple) else (a, 1)
        out += v.to_bytes(w, "little")
    return out


def control_input(seed_idx, opt, ops):
    return bytes([seed_idx, opt]) + ops


W2 = lambda v: (v, 2)
CONTROL_OPS = {
    # play, tempo, mute, stereo depth, equalizer, seek back and forth, fade, queries, track info, reload, play again
    "mix": (op(1, W2(40)) + op(5, 200) + op(6, 0, 1) + op(9, 200) + op(8, 128, W2(32768)) + op(1, W2(20)) + op(2, W2(300)) + op(12, W2(100))
            + op(15) + op(17, W2(0)) + op(2, W2(50)) + op(7, (1, 4)) + op(1, W2(64)) + op(16, 0) + op(19) + op(0, W2(0)) + op(1, W2(10))),
    "seek": (op(1, W2(10)) + op(4, W2(800)) + op(3, W2(2000)) + op(2, W2(100)) + op(13, W2(50), W2(100)) + op(1, W2(90)) + op(10, 1)
             + op(11, 1) + op(1, W2(30)) + op(14, 0) + op(18)),
}


# ---------------------------------------------------------------- main
def build_all(src_gme: str):
    """Returns {relative path: bytes}."""
    s = {}
    s["nsf/basic.bin"] = make_nsf()
    s["nsf/tracks3.bin"] = make_nsf(tracks=3)
    s["nsf/allchips.bin"] = make_nsf(chips=0x3F, tracks=2, expansion=True)
    s["nsfe/basic.bin"] = make_nsfe()
    s["nsfe/tagged.bin"] = make_nsfe(tracks=3, tags=True)
    s["nsfe/chips.bin"] = make_nsfe(chips=0x3F, expansion=True, tags=True)
    s["gbs/basic.bin"] = make_gbs()
    s["gbs/timer.bin"] = make_gbs(tracks=4, timer_mode=0x04)
    s["ay/basic.bin"] = make_ay()
    s["ay/tracks2.bin"] = make_ay(tracks=2)
    s["hes/basic.bin"] = make_hes()
    s["kss/msx.bin"] = make_kss("msx")
    s["kss/sms.bin"] = make_kss("sms")
    s["kss/ext.bin"] = make_kss("msx", ext=True, tracks=2)
    s["kss/kscc.bin"] = make_kss("msx", tag=b"KSCC")
    s["sap/basic.bin"] = make_sap()
    s["sap/stereo.bin"] = make_sap(stereo=True, songs=3, fastplay=156)
    s["gym/basic.bin"] = make_gym()
    s["gym/headerless.bin"] = make_gym(headerless=True)
    s["spc/basic.bin"] = make_spc()
    s["spc/xid6.bin"] = make_spc(pitch_hi=0x08, xid6=True)
    s["sp2/basic.bin"] = make_sp2()
    s["sp2/two_ext.bin"] = make_sp2(tracks=2, ext=True)
    s["vgm/psg.bin"] = vgm_psg()
    s["vgm/genesis.bin"] = vgm_genesis()
    s["vgm/loop.bin"] = vgm_loop()
    s["vgz/psg.bin"] = vgz(vgm_psg())
    s["vgz/genesis.bin"] = vgz(vgm_genesis())
    s["m3u/tags.bin"], s["m3u/playlist.bin"] = m3u_tags(), m3u_playlist()
    # round-2 harness inputs: built from the seeds above, so they are valid at the start
    gen = {k: v for k, v in s.items()}
    s["tracks/gym1.bin"] = tracks_input("gym", [gen["gym/basic.bin"]])
    s["tracks/gym2.bin"] = tracks_input("gym", [gen["gym/basic.bin"], gen["gym/headerless.bin"]])
    s["tracks/spc1.bin"] = tracks_input("spc", [gen["spc/basic.bin"]])
    s["tracks/vgm1.bin"] = tracks_input("vgm", [gen["vgm/genesis.bin"]])
    s["tracks/vgm3.bin"] = tracks_input("vgm", [gen["vgm/psg.bin"], gen["vgm/genesis.bin"], gen["vgm/loop.bin"]])
    s["tracks/vgz1.bin"] = tracks_input("vgz", [gen["vgz/genesis.bin"]])
    for fmt, rel in (("ay", "ay/tracks2.bin"), ("gbs", "gbs/timer.bin"), ("gym", "gym/basic.bin"), ("hes", "hes/basic.bin"), ("kss", "kss/ext.bin"),
                     ("nsf", "nsf/allchips.bin"), ("nsfe", "nsfe/tagged.bin"), ("sap", "sap/stereo.bin"), ("vgm", "vgm/genesis.bin")):
        name = os.path.basename(os.path.dirname(rel))
        s[f"reader/{name}.bin"] = reader_input(fmt, gen[rel])
        s[f"file/{name}.bin"] = file_input(fmt, gen[rel])
    s["reader/nsf_fail3.bin"] = reader_input("nsf", gen["nsf/basic.bin"], fail_at=3)
    s["reader/gbs_short.bin"] = reader_input("gbs", gen["gbs/basic.bin"], mode=2)       # declared size is half the real one
    s["reader/vgm_long.bin"] = reader_input("vgm", gen["vgm/psg.bin"], mode=1)          # declared size is one byte too many
    s["file/vgz.bin"] = file_input("vgz", gen["vgz/genesis.bin"])
    s["file/noext.bin"] = file_input(None, gen["nsf/basic.bin"])
    for i, name in enumerate("nsf nsfe gbs ay hes kss sap gym spc vgm nsf_tracks3".split()):
        s[f"control/{name}.bin"] = control_input(i, 3 << 1, CONTROL_OPS["mix"])
    s["control/nsf_multichannel.bin"] = control_input(0, (3 << 1) | 1, CONTROL_OPS["mix"])
    s["control/vgm_seek.bin"] = control_input(9, 4 << 1, CONTROL_OPS["seek"])
    s["control/spc_seek.bin"] = control_input(8, 3 << 1, CONTROL_OPS["seek"])
    s["control/gbs_seek.bin"] = control_input(2, 5 << 1, CONTROL_OPS["seek"])
    # upstream sample files, copied from the pinned checkout (LGPL, shipped with the library)
    for name, rel in (("nsf/upstream_test.bin", "test.nsf"), ("vgz/upstream_test.bin", "test.vgz"),
                      ("m3u/upstream_test.bin", "test.m3u")):
        p = os.path.join(src_gme, rel)
        if os.path.exists(p):
            s[name] = open(p, "rb").read()
    return s


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "seeds")
    src = os.environ.get("GME_SRC", os.path.join(ROOT, "data", "gme-src"))
    total = 0
    for rel, data in sorted(build_all(src).items()):
        path = os.path.join(out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        total += len(data)
    print(f"wrote {len(build_all(src))} seeds, {total} bytes, to {out}")


if __name__ == "__main__":
    main()
