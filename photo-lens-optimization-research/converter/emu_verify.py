#!/usr/bin/env python3
"""REAL ARMv7 Thumb-2 binary verification harness for Sony ILCE-7CM2 2.01 optical correction.

Executes unmodified ARM Thumb-2 machine code from cpapp-b.bin inside Thumb2Emulator:
  1. 0xa864f2 -> 0xa8e8e0: 6-byte optical curve decoder (11 active knots, clamped 11..15)
  2. 0xa86526 -> 0xa8ed3e: 9-byte Full-Frame LIF optical curve decoder (all 16 knots)
  3. 0xa8656c -> 0xa8ed3e: 8-byte Full-Frame OldAmtCL.bin optical curve decoder
  4. 0xa8fbc0:             Q0.8 3D trilinear interpolator
  5. 0xa8ff6e -> 0x4047cc: End-to-end OldAmtCL.bin binary parser, lookup & trilinear evaluation
     (tested on BOTH unmodified firmware OldAmtCL.bin AND converted Adobe .lcp binary!)
  6. Still-photo & mount gate emulation:
     - 0xa84c90 (OldAmtCL.bin A-mount gate: [0x19f996c] == 5 vs native E-mount == 4)
     - 0xa981f4 (9-byte Full-Frame LIF curve gate: zero third-party / Z-Flag restriction)
     - 0xa9835e (19-pt distortion gate: Z-Flag blocks third-party; allowlist permits 8 Sony IDs)
     - 0xa91d3c (High-speed iris 0x1639: Z-Flag + Sony allowlist double gate)
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# Locate repo root and firmware paths (respecting A7C2_SONY_DIR if set)
THIS_DIR = Path(__file__).resolve().parent
RESEARCH_DIR = THIS_DIR.parent
SONY_ROOT = Path(os.environ.get("A7C2_SONY_DIR", str(RESEARCH_DIR.parent)))
AFC_EMU_DIR = SONY_ROOT / "afc-restriction-research"
if str(AFC_EMU_DIR) not in sys.path:
    sys.path.insert(0, str(AFC_EMU_DIR))

from emulator.thumb2_emu import (  # noqa: E402
    CP_BASE,
    CP_EXPECTED_SHA256,
    MASK32,
    Thumb2Emulator,
    UnimplementedInstruction,
    s16,
    s32,
)

from .lcp_parser import parse_lcp_file  # noqa: E402
from .sony_optical_codec import (  # noqa: E402
    TYPE_CA_BLUE,
    TYPE_CA_RED,
    TYPE_DISTORTION,
    TYPE_SHADING_COLOR,
    TYPE_SHADING_LUMA,
    build_offline_oldamtcl_from_lcp,
    convert_lcp_entry_to_sony,
    decode_6b_curve,
    decode_8b_oldamt_curve,
    decode_9b_curve,
    parse_oldamtcl,
    trilinear_interp_0xa8fbc0,
)

CP_PATH = SONY_ROOT / "a7c2-qemu/runtime/analysis/menu-root/cp/cpapp-b.bin"
OLDAMT_PATH = SONY_ROOT / "a7c2-qemu/runtime/analysis/menu-root/cp/OldAmtCL.bin"
LENSFILE_PATH = SONY_ROOT / "a7c2-qemu/runtime/analysis/unpacked/tar/0800_appli/lens/lensfile.bin"


class OpticalThumb2Emulator(Thumb2Emulator):
    """Thumb2Emulator extended with any additional Thumb-2 opcodes used in Sony's optical math."""

    def _exec_thumb32(self, pc: int, hw1: int, hw2: int, in_it: bool = False) -> None:
        # Handle SXTAH Rd, Rn, Rm{, ROR #rot} : hw1 = 0xfa00..0xfa0f (Rn != 15), hw2 = 0xf080 | (Rd<<8) | (rot<<4) | Rm
        if (hw1 & 0xFFF0) == 0xFA00 and (hw2 & 0xF0C0) == 0xF080 and (hw1 & 0xF) != 0xF:
            rn = hw1 & 0xF
            rd = (hw2 >> 8) & 0xF
            rot = ((hw2 >> 4) & 3) * 8
            rm = hw2 & 0xF
            v = self.r[rm]
            if rot:
                v = ((v >> rot) | ((v << (32 - rot)) & MASK32)) & MASK32
            ext = s16(v & 0xFFFF)
            self.r[rd] = (self.r[rn] + ext) & MASK32
            self.r[15] = pc + 4
            return

        # Handle BFC Rd, #lsb, #width : hw1 == 0xf36f, hw2 = (imm3<<12)|(Rd<<8)|(imm2<<6)|msb
        if hw1 == 0xF36F and (hw2 & 0x8020) == 0:
            rd = (hw2 >> 8) & 0xF
            imm3 = (hw2 >> 12) & 7
            imm2 = (hw2 >> 6) & 3
            lsb = (imm3 << 2) | imm2
            msb = hw2 & 0x1F
            width = msb - lsb + 1
            mask = (((1 << width) - 1) << lsb) & MASK32
            self.r[rd] = self.r[rd] & (~mask & MASK32)
            self.r[15] = pc + 4
            return

        # Handle RSB.W Rd, Rn, Rm, shift : (hw1 & 0xFFE0) == 0xEBC0
        if (hw1 & 0xFFE0) == 0xEBC0 and (hw2 & 0x8000) == 0:
            setflags = (hw1 >> 4) & 1
            rn = hw1 & 0xF
            imm3 = (hw2 >> 12) & 7
            rd = (hw2 >> 8) & 0xF
            imm2 = (hw2 >> 6) & 3
            stype = (hw2 >> 4) & 3
            rm = hw2 & 0xF
            shift_n = (imm3 << 2) | imm2
            val_m = self.r[rm]
            if shift_n:
                if stype == 0:
                    val_m = (val_m << shift_n) & MASK32
                elif stype == 1:
                    val_m = (val_m >> shift_n) & MASK32
                elif stype == 2:
                    val_m = (s32(val_m) >> shift_n) & MASK32
                else:
                    val_m = ((val_m >> shift_n) | ((val_m << (32 - shift_n)) & MASK32)) & MASK32
            a = (~self.r[rn]) & MASK32
            usum = a + val_m + 1
            res = usum & MASK32
            if rd != 15:
                self.r[rd] = res
            if setflags:
                self.set_nz(res)
                self.C = 1 if usum > MASK32 else 0
                ssum = s32(val_m) - s32(self.r[rn])
                self.V = 1 if s32(res) != ssum else 0
            self.r[15] = pc + 4
            return

        # Handle LDRSH Rt, [Rn, #-imm8] (negative pre/unindexed, P=1, U=0, W=0): hw1 = 0xf930|Rn, hw2 = (Rt<<12)|0x0c00|imm8
        if (hw1 & 0xFFF0) == 0xF930 and (hw2 & 0x0F00) == 0x0C00:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            imm8 = hw2 & 0xFF
            addr = (self.r[rn] - imm8) & MASK32
            self.r[rt] = s16(self.read_u16(addr)) & MASK32
            self.r[15] = pc + 4
            return

        # Handle LDRB Rt, [Rn, #-imm8] (P=1, U=0, W=0): hw1 = 0xf810|Rn, hw2 = (Rt<<12)|0x0c00|imm8
        if (hw1 & 0xFFF0) == 0xF810 and (hw2 & 0x0F00) == 0x0C00:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            imm8 = hw2 & 0xFF
            addr = (self.r[rn] - imm8) & MASK32
            self.r[rt] = self.read_u8(addr)
            self.r[15] = pc + 4
            return

        # Handle STRH Rt, [Rn], #imm8 (post-index, P=0, U=1, W=1): hw1 = 0xf820|Rn, hw2 = (Rt<<12)|0x0b00|imm8
        if (hw1 & 0xFFF0) == 0xF820 and (hw2 & 0x0F00) == 0x0B00:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            imm8 = hw2 & 0xFF
            addr = self.r[rn]
            self.write_u16(addr, self.r[rt] & 0xFFFF)
            self.r[rn] = (addr + imm8) & MASK32
            self.r[15] = pc + 4
            return

        # Handle STRH Rt, [Rn, #-imm8] (P=1, U=0, W=0): hw1 = 0xf820|Rn, hw2 = (Rt<<12)|0x0c00|imm8
        if (hw1 & 0xFFF0) == 0xF820 and (hw2 & 0x0F00) == 0x0C00:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            imm8 = hw2 & 0xFF
            addr = (self.r[rn] - imm8) & MASK32
            self.write_u16(addr, self.r[rt] & 0xFFFF)
            self.r[15] = pc + 4
            return

        # Handle LDRH Rt, [Rn, #-imm8] (P=1, U=0, W=0): hw1 = 0xf830|Rn, hw2 = (Rt<<12)|0x0c00|imm8
        if (hw1 & 0xFFF0) == 0xF830 and (hw2 & 0x0F00) == 0x0C00:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            imm8 = hw2 & 0xFF
            addr = (self.r[rn] - imm8) & MASK32
            self.r[rt] = self.read_u16(addr)
            self.r[15] = pc + 4
            return

        # Handle LSL.W / LSR.W / ASR.W (register): hw1 = 0xfa00|op<<4|rn, hw2 = 0xf000|rd<<8|rm
        if (hw1 & 0xFF80) == 0xFA00 and (hw2 & 0xF0F0) == 0xF000:
            op = (hw1 >> 5) & 3
            setflags = (hw1 >> 4) & 1
            rn = hw1 & 0xF
            rd = (hw2 >> 8) & 0xF
            rm = hw2 & 0xF
            sh = self.r[rm] & 0xFF
            val = self.r[rn]
            if op == 0:  # LSL
                res = ((val << sh) & MASK32) if sh < 32 else 0
            elif op == 1:  # LSR
                res = (val >> sh) if sh < 32 else 0
            elif op == 2:  # ASR
                sv = s32(val)
                res = ((sv >> sh) & MASK32) if sh < 32 else (MASK32 if sv < 0 else 0)
            else:  # ROR
                s = sh & 31
                res = ((val >> s) | ((val << (32 - s)) & MASK32)) & MASK32 if s else val
            self.r[rd] = res
            if setflags:
                self.set_nz(res)
            self.r[15] = pc + 4
            return

        # Handle SXTH.W / SXTB.W / UXTH.W / UXTB.W (hw1 = 0xfa0f..0xfa5f, hw2 = 0xf080|(rd<<8)|rm)
        if (hw1 & 0xFF0F) == 0xFA0F and (hw2 & 0xF0C0) == 0xF080:
            op = (hw1 >> 4) & 0xF
            rd = (hw2 >> 8) & 0xF
            rot = ((hw2 >> 4) & 3) * 8
            rm = hw2 & 0xF
            v = self.r[rm]
            if rot:
                v = ((v >> rot) | ((v << (32 - rot)) & MASK32)) & MASK32
            if op == 0:    # SXTH.W
                self.r[rd] = s16(v & 0xFFFF) & MASK32
            elif op == 1:  # UXTH.W
                self.r[rd] = v & 0xFFFF
            elif op == 4:  # SXTB.W
                b = v & 0xFF
                self.r[rd] = (b - 256 if b >= 128 else b) & MASK32
            elif op == 5:  # UXTB.W
                self.r[rd] = v & 0xFF
            else:
                super()._exec_thumb32(pc, hw1, hw2, in_it)
                return
            self.r[15] = pc + 4
            return

        # Handle LDRSH.W Rt, [Rn, Rm, LSL #imm2] : hw1 = 0xf930|Rn, hw2 = (Rt<<12)|0x0000|(imm2<<4)|Rm
        if (hw1 & 0xFFF0) == 0xF930 and (hw2 & 0x0FC0) == 0x0000:
            rn = hw1 & 0xF
            rt = (hw2 >> 12) & 0xF
            sh = (hw2 >> 4) & 3
            rm = hw2 & 0xF
            addr = (self.r[rn] + ((self.r[rm] << sh) & MASK32)) & MASK32
            self.r[rt] = s16(self.read_u16(addr)) & MASK32
            self.r[15] = pc + 4
            return

        super()._exec_thumb32(pc, hw1, hw2, in_it)


def _install_libc_hooks(emu: OpticalThumb2Emulator) -> None:
    """Install minimal HLE hooks strictly for libc memcpy/memset/bzero."""
    def _memcpy(e: Thumb2Emulator) -> int:
        dst, src, n = e.r[0], e.r[1], e.r[2]
        if n:
            e.write_bytes(dst, e.read_bytes(src, n))
        return dst

    def _bzero(e: Thumb2Emulator) -> int:
        dst, n = e.r[0], e.r[1]
        if n:
            e.write_bytes(dst, bytes(n))
        return dst

    emu.add_hook(0x61E60C, _memcpy)  # libc memcpy
    emu.add_hook(0xC2F360, _memcpy)  # memcpy tail veneer
    emu.add_hook(0x61ED00, _bzero)   # libc bzero(ptr, len)


def make_optical_emu(cp_path: Path = CP_PATH) -> OpticalThumb2Emulator:
    emu = OpticalThumb2Emulator.from_cp_file(cp_path, verify_sha=True)
    _install_libc_hooks(emu)
    return emu


def emu_decode_6b(emu: OpticalThumb2Emulator, type_id: int, rec6: bytes) -> List[int]:
    """Execute REAL cpapp-b.bin 0xa864f2 -> 0xa8e8e0 on 6 packed bytes and return 16 signed int16."""
    out_buf = 0x2F020000
    emu.write_bytes(out_buf, bytes(32))
    b0, b1, b2, b3, b4, b5 = rec6
    emu.call(0xA864F2, r0=out_buf, r1=type_id, r2=b0, r3=b1, stack_args=(b2, b3, b4, b5))
    return [s16(emu.read_u16(out_buf + 2 * i)) for i in range(16)]


def emu_decode_9b(emu: OpticalThumb2Emulator, type_id: int, rec9: bytes) -> List[int]:
    """Execute REAL cpapp-b.bin 0xa86526 -> 0xa8ed3e on 9 packed bytes and return 16 signed int16."""
    out_buf = 0x2F020040
    emu.write_bytes(out_buf, bytes(32))
    b0, b1, b2, b3, b4, b5, b6, b7, b8 = rec9
    emu.call(0xA86526, r0=out_buf, r1=type_id, r2=b0, r3=b1, stack_args=(b2, b3, b4, b5, b6, b7, b8))
    return [s16(emu.read_u16(out_buf + 2 * i)) for i in range(16)]


def emu_decode_8b_oldamt(emu: OpticalThumb2Emulator, type_id: int, rec8: bytes) -> List[int]:
    """Execute REAL cpapp-b.bin 0xa8656c -> 0xa8ed3e (exact register/stack packing of 0xa8fb62..0xa8fb86)."""
    out_buf = 0x2F020080
    emu.write_bytes(out_buf, bytes(32))
    # 0xa8fb62..0xa8fb86: r2=rec8[2], r3=rec8[3], stack=(rec8[4], rec8[5], rec8[6], rec8[7], rec8[0], rec8[1])
    emu.call(
        0xA8656C,
        r0=out_buf,
        r1=type_id,
        r2=rec8[2],
        r3=rec8[3],
        stack_args=(rec8[4], rec8[5], rec8[6], rec8[7], rec8[0], rec8[1]),
    )
    return [s16(emu.read_u16(out_buf + 2 * i)) for i in range(16)]


def emu_trilinear_0xa8fbc0(
    emu: OpticalThumb2Emulator,
    corners8: Sequence[Sequence[int]],
    w_zoom: int,
    w_aperture: int,
    w_distance: int,
) -> List[int]:
    """Execute REAL cpapp-b.bin 0xa8fbc0 Q0.8 trilinear interpolator."""
    weights_buf = 0x2F020100
    corners_buf = 0x2F020200
    out_buf = 0x2F020400
    emu.write_bytes(weights_buf, bytes(16))
    emu.write_u16(weights_buf + 6, w_zoom & 0xFFFF)
    emu.write_u16(weights_buf + 8, w_aperture & 0xFFFF)
    emu.write_u16(weights_buf + 10, w_distance & 0xFFFF)
    for c_idx, curve in enumerate(corners8):
        for k, v in enumerate(curve):
            emu.write_u16(corners_buf + c_idx * 0x20 + k * 2, v & 0xFFFF)
    emu.call(0xA8FBC0, r0=0, r1=weights_buf, r2=corners_buf, r3=out_buf)
    return [s16(emu.read_u16(out_buf + 2 * i)) for i in range(16)]


def emu_run_oldamt_0xa8ff6e(
    emu: OpticalThumb2Emulator,
    oldamt_bytes: bytes,
    lens_id: int,
    zoom_code: int,
    aperture_code: int,
    distance_code: int,
) -> Dict[str, object]:
    """Execute REAL cpapp-b.bin 0xa8ff6e -> 0x4047cc -> 0xa8fa0e -> 0xa8face -> 0xa864f2/0xa8656c -> 0xa8fbc0!

    Places oldamt_bytes in emulated RAM, points [0x1719c60] (OldAmtCL base/size descriptor) to it,
    stubs only the open-aperture offset helper (0xa85d80/0xa76188/0xa8e778) to map aperture_code directly,
    and executes Sony's unmodified binary end-to-end!
    """
    table_addr = 0x2F100000
    out_struct = 0x2F030000
    emu.write_bytes(table_addr, oldamt_bytes)
    emu.write_bytes(out_struct, bytes(0x400))
    # Set lens_id at [r10 + 0x3b6]
    emu.write_u16(out_struct + 0x3B6, lens_id & 0xFFFF)
    # Set [0x1719c60] = (table_addr, len(oldamt_bytes))
    emu.write_u32(0x1719C60, table_addr)
    emu.write_u32(0x1719C64, len(oldamt_bytes))

    # Minimal hooks for open-aperture query inside 0xa8ffd4..0xa8fffc so r1 = aperture_code cleanly
    dummy_lens_info = 0x2F031000
    emu.write_bytes(dummy_lens_info, bytes(0x100))
    emu.add_hook(0xA85D80, lambda e: dummy_lens_info)
    emu.add_hook(0xA76188, lambda e: dummy_lens_info)
    emu.add_hook(0xA8E778, lambda e: e.r[0])  # identity: returns aperture code unchanged (open=0 -> delta=aperture_code)
    emu.add_hook(0xA764D6, lambda e: 0)       # no-op open-aperture notification

    # Call 0xa8ff6e(r0=aperture_code, r1=out_struct, r2=zoom_code, r3=distance_code)
    ret = emu.call(0xA8FF6E, r0=aperture_code, r1=out_struct, r2=zoom_code, r3=distance_code)

    def read16(off: int) -> List[int]:
        return [s16(emu.read_u16(out_struct + off + 2 * i)) for i in range(16)]

    return {
        "ret": ret,
        "flag_shading": emu.read_u8(out_struct + 0x3B8),
        "flag_distortion": emu.read_u8(out_struct + 0x3B9),
        "flag_ca_r": emu.read_u8(out_struct + 0x3BA),
        "flag_ca_b": emu.read_u8(out_struct + 0x3BB),
        "flag_shading_color": emu.read_u8(out_struct + 0x3BE),
        "shading": read16(0x000),
        "shading_color": read16(0x0E8),
        "distortion": read16(0x328),
        "ca_r": read16(0x348),
        "ca_b": read16(0x368),
    }


def emu_probe_still_gates(emu: OpticalThumb2Emulator) -> Dict[str, int]:
    """Execute REAL cpapp-b.bin gate functions to dynamically confirm mount & third-party boundaries."""
    results: Dict[str, int] = {}

    # 1. 0xa84c90 (OldAmtCL.bin A-mount gate): [0x19f996c] == 5 and [0x19f9970] > 3
    emu.write_u32(0x19F9970, 5)  # LIF initialized
    emu.write_u32(0x19F996C, 4)  # Native E-mount
    results["oldamt_gate_native_emount"] = emu.call(0xA84C90)
    emu.write_u32(0x19F996C, 5)  # A-mount via LA-EA adapter
    results["oldamt_gate_amount_adapter"] = emu.call(0xA84C90)

    # 2. 0xa981f4 (9-byte Full-Frame LIF curve gate): E-mount + proto 4/5 + P[0x52] & 0x60 == 0x60
    p_buf = 0x2F040000
    emu.write_bytes(p_buf, bytes(0x200))
    emu.write_u32(0x1107178, 1)      # E-mount body
    emu.write_u32(0x1A03CDC, p_buf)  # Lens profile struct P
    emu.add_hook(0xA909B0, lambda e: 4)  # Native E-mount proto 4
    emu.write_u8(p_buf + 0x52, 0x60)     # Full-Frame 9B cap bits set
    # Simulate third-party Z=1 wiping P[0x15b..0x161] to 0 (P[0x52] is NOT wiped!)
    for off in range(0x15B, 0x162):
        emu.write_u8(p_buf + off, 0x00)
    results["lif_9b_gate_third_party_with_cap"] = emu.call(0xA981F4)
    emu.write_u8(p_buf + 0x52, 0x00)
    results["lif_9b_gate_without_cap"] = emu.call(0xA981F4)

    # 3. 0xa9835e (19-pt distortion gate): P[0x15d] bit 7 OR 0xab7898 (8 Sony lens IDs)
    emu.write_u16(0x171B6A8, 0x8002)     # Sigma / generic third-party LensModelID
    emu.write_u8(p_buf + 0x15D, 0x00)    # Wiped by Z=1
    results["dist19_third_party_z1"] = emu.call(0xA9835E)
    emu.write_u8(p_buf + 0x15D, 0x80)    # Preserved (Z=0 / Sony)
    results["dist19_with_p15d_bit7"] = emu.call(0xA9835E)
    emu.write_u8(p_buf + 0x15D, 0x00)
    emu.write_u16(0x171B6A8, 0x803F)     # Sony allowlisted lens in 0xab7898
    results["dist19_sony_allowlist_803f"] = emu.call(0xA9835E)

    # 4. 0xa91d3c (High-speed iris 0x1639): P[0x15c] bit 7 + P[0x15f] bit 7 OR Sony ID allowlist
    emu.add_hook(0xA90758, lambda e: 1)  # cmd 0x3d supported
    emu.write_u8(p_buf + 0x2B, 0x02)     # Sigma LensModelID = 0x8002
    emu.write_u8(p_buf + 0x2C, 0x80)
    emu.write_u8(p_buf + 0x15C, 0x00)    # Wiped by Z=1
    emu.write_u8(p_buf + 0x15F, 0x00)
    results["hs_iris_third_party_z1"] = emu.call(0xA91D3C)
    emu.write_u8(p_buf + 0x15C, 0x80)    # Preserved (Z=0)
    emu.write_u8(p_buf + 0x15F, 0x80)
    results["hs_iris_with_p15c_p15f"] = emu.call(0xA91D3C)
    emu.write_u8(p_buf + 0x15C, 0x00)
    emu.write_u8(p_buf + 0x15F, 0x00)
    emu.write_u8(p_buf + 0x2B, 0x50)     # Sony allowlisted LensModelID = 0x8050
    emu.write_u8(p_buf + 0x2C, 0x80)
    results["hs_iris_sony_allowlist_8050"] = emu.call(0xA91D3C)

    return results


def run_full_verification() -> Dict[str, object]:
    """Run complete bit-exact Thumb-2 verification & Adobe .lcp round-trip benchmark."""
    emu = make_optical_emu()
    oldamt_raw = OLDAMT_PATH.read_bytes()
    _, _, lenses = parse_oldamtcl(oldamt_raw)

    # 1. Verify Python codec == REAL cpapp-b.bin Thumb-2 execution across OldAmtCL.bin Lens 0 (bpe=6) & Lens 7 (bpe=8)
    bpe6_checks = 0
    bpe8_checks = 0
    type_map = {1: TYPE_SHADING_LUMA, 2: TYPE_CA_RED, 4: TYPE_DISTORTION, 8: TYPE_SHADING_COLOR}

    # Lens 0 (0x003f, bpe=6)
    for sub in lenses[0].sub_headers:
        tid = type_map[sub.sub_type]
        for k in range(5):
            rec = oldamt_raw[sub.data_offset + k * 6 : sub.data_offset + (k + 1) * 6]
            py_c = decode_6b_curve(tid, rec)
            em_c = emu_decode_6b(emu, tid, rec)
            assert py_c == em_c, f"6B mismatch sub={sub.sub_type} k={k}: py={py_c} emu={em_c}"
            bpe6_checks += 1

    # Lens 7 (0x003c, bpe=8)
    for sub in lenses[7].sub_headers:
        tid = type_map[sub.sub_type]
        for k in range(5):
            rec = oldamt_raw[sub.data_offset + k * 8 : sub.data_offset + (k + 1) * 8]
            py_c = decode_8b_oldamt_curve(tid, rec)
            em_c = emu_decode_8b_oldamt(emu, tid, rec)
            assert py_c == em_c, f"8B mismatch sub={sub.sub_type} k={k}: py={py_c} emu={em_c}"
            bpe8_checks += 1

    # 2. Verify end-to-end 0xa8ff6e on real unmodified OldAmtCL.bin (Lens 0 @ wide-end z=30, wide-open a=0, inf d=255)
    real_e2e = emu_run_oldamt_0xa8ff6e(emu, oldamt_raw, lens_id=0x003F, zoom_code=30, aperture_code=0, distance_code=255)
    assert real_e2e["ret"] == 1
    assert real_e2e["shading"] == decode_6b_curve(TYPE_SHADING_LUMA, oldamt_raw[lenses[0].sub_headers[0].data_offset : lenses[0].sub_headers[0].data_offset + 6])
    assert real_e2e["distortion"] == decode_6b_curve(TYPE_DISTORTION, oldamt_raw[lenses[0].sub_headers[2].data_offset : lenses[0].sub_headers[2].data_offset + 6])

    # 3. Parse sample Sigma 24-70mm f/2.8 Adobe .lcp, convert to Sony 9B/8B/6B, verify EVERY curve through REAL cpapp-b.bin!
    sample_lcp = RESEARCH_DIR / "samples/sample_sigma_24_70_f28_dg_dn.lcp"
    entries = parse_lcp_file(sample_lcp)
    converted = [convert_lcp_entry_to_sony(e) for e in entries]
    bpe9_checks = 0
    lcp_metrics = []
    for c in converted:
        assert emu_decode_9b(emu, TYPE_DISTORTION, c.dist_9b) == c.dist_9b_decoded
        assert emu_decode_9b(emu, TYPE_SHADING_LUMA, c.shading_9b) == c.shading_9b_decoded
        assert emu_decode_9b(emu, TYPE_CA_RED, c.ca_r_9b) == c.ca_r_9b_decoded
        assert emu_decode_9b(emu, TYPE_CA_BLUE, c.ca_b_9b) == c.ca_b_9b_decoded
        assert emu_decode_8b_oldamt(emu, TYPE_DISTORTION, c.dist_8b) == c.dist_8b_decoded
        assert emu_decode_8b_oldamt(emu, TYPE_SHADING_LUMA, c.shading_8b) == c.shading_8b_decoded
        assert emu_decode_6b(emu, TYPE_DISTORTION, c.dist_6b) == c.dist_6b_decoded
        bpe9_checks += 4
        lcp_metrics.append({
            "focal_mm": c.entry.focal_length_mm,
            "f_number": round(c.entry.f_number, 1),
            "dist_9b_rmse_pct": round(c.dist_9b_rmse_pct, 4),
            "shading_9b_rmse_ev": round(c.shading_9b_rmse_ev, 4),
            "ca_r_9b_rmse_pct": round(c.ca_r_9b_rmse_pct, 5),
            "ca_b_9b_rmse_pct": round(c.ca_b_9b_rmse_pct, 5),
            "dist_8b_rmse_pct": round(c.dist_8b_rmse_pct, 4),
            "shading_8b_rmse_ev": round(c.shading_8b_rmse_ev, 4),
        })

    # 4. Build an offline in-memory OldAmtCL.bin from the Adobe .lcp and run REAL 0xa8ff6e on it!
    synth_oldamt = build_offline_oldamtcl_from_lcp(lens_id=0x7701, converted_entries=converted, bpe=8)
    # Query at 24mm (z=24), wide-open f/2.8 (delta aperture offset = 0), inf (d=255)
    synth_e2e_24 = emu_run_oldamt_0xa8ff6e(emu, synth_oldamt, lens_id=0x7701, zoom_code=24, aperture_code=0, distance_code=255)
    assert synth_e2e_24["ret"] == 1
    assert synth_e2e_24["distortion"] == converted[0].dist_8b_decoded
    assert synth_e2e_24["shading"] == converted[0].shading_8b_decoded
    # Also test trilinear interpolation mid-focal (37mm, halfway between 24mm and 50mm -> w_zoom=128)
    synth_e2e_37 = emu_run_oldamt_0xa8ff6e(emu, synth_oldamt, lens_id=0x7701, zoom_code=37, aperture_code=0, distance_code=255)
    assert synth_e2e_37["ret"] == 1
    # Verify exact match with our Python trilinear twin
    expected_37_dist = trilinear_interp_0xa8fbc0(
        [converted[0].dist_8b_decoded] * 4 + [converted[2].dist_8b_decoded] * 4,
        w_zoom=128, w_aperture=0, w_distance=0,
    )
    assert synth_e2e_37["distortion"] == expected_37_dist

    # 5. Probe still-photo & mount gates on REAL cpapp-b.bin
    gates = emu_probe_still_gates(emu)

    return {
        "bpe6_bit_exact_checks": bpe6_checks,
        "bpe8_bit_exact_checks": bpe8_checks,
        "bpe9_bit_exact_checks": bpe9_checks,
        "real_oldamt_e2e_pass": True,
        "synth_lcp_oldamt_size_bytes": len(synth_oldamt),
        "synth_lcp_e2e_24mm_dist": synth_e2e_24["distortion"],
        "synth_lcp_e2e_37mm_interp_dist": synth_e2e_37["distortion"],
        "lcp_metrics": lcp_metrics,
        "gates": gates,
    }


if __name__ == "__main__":
    import json
    res = run_full_verification()
    print(json.dumps(res, indent=2))
