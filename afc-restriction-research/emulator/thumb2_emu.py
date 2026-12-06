#!/usr/bin/env python3
"""Deterministic ARMv7 / Thumb-2 binary subsystem emulator for Sony ILCE-7CM2 2.01 cpapp-b.bin.

Executes REAL unmodified (or in-memory patched) Thumb-2 machine instructions from cpapp-b.bin
with full register state, CPSR N/Z/C/V flags, IT-block execution state, branch coverage
tracking, call tracing, and explicit HLE hooks strictly for RTOS/DMA/UART/libc boundaries.

Scope & Honesty Note:
- This is a deterministic ARMv7 Thumb-2 binary subsystem emulator for offline research,
  NOT a full dual-CPU Linux+RTOS a7c2-qemu system boot and NOT real camera hardware.
- Virtual ticks produced by the harness must NEVER be converted to real-world AF milliseconds.
"""
from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

CP_BASE = 0x108000
_SONY_DIR_ENV = os.environ.get("A7C2_SONY_DIR")
_FALLBACK_QEMU = (
    str(Path(_SONY_DIR_ENV) / "a7c2-qemu")
    if _SONY_DIR_ENV
    else str(Path(__file__).resolve().parents[3] / "a7c2-qemu")
)
_DEFAULT_QEMU_DIR = Path(os.environ.get("A7C2_QEMU_DIR", _FALLBACK_QEMU))
CP_DEFAULT_PATH = Path(
    os.environ.get(
        "A7C2_CP_PATH",
        str(_DEFAULT_QEMU_DIR / "runtime/analysis/menu-root/cp/cpapp-b.bin"),
    )
)
CP_EXPECTED_SHA256 = "f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428"
SENTINEL_LR = 0xFFFFFFFE
MASK32 = 0xFFFFFFFF


class EmuError(RuntimeError):
    pass


class UnimplementedInstruction(EmuError):
    def __init__(self, pc: int, hw1: int, hw2: Optional[int] = None, note: str = ""):
        if hw2 is None:
            msg = f"Unimplemented Thumb16 @ 0x{pc:08x}: {hw1:04x} {note}"
        else:
            msg = f"Unimplemented Thumb32 @ 0x{pc:08x}: {hw1:04x} {hw2:04x} {note}"
        super().__init__(msg)
        self.pc = pc
        self.hw1 = hw1
        self.hw2 = hw2


def s32(x: int) -> int:
    x &= MASK32
    return x - 0x100000000 if x & 0x80000000 else x


def s16(x: int) -> int:
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


def s8(x: int) -> int:
    x &= 0xFF
    return x - 0x100 if x & 0x80 else x


def sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val & (sign - 1)) - (val & sign)


def ror32(val: int, shift: int) -> int:
    shift &= 31
    if shift == 0:
        return val & MASK32
    return ((val >> shift) | ((val << (32 - shift)) & MASK32)) & MASK32


def thumb_expand_imm_c(imm12: int, carry_in: int) -> Tuple[int, int]:
    """ARMv7 ThumbExpandImm_C(imm12, carry_in)."""
    top2 = (imm12 >> 10) & 3
    if top2 == 0:
        sub = (imm12 >> 8) & 3
        b = imm12 & 0xFF
        if sub == 0:
            return b, carry_in
        elif sub == 1:
            return (b << 16) | b, carry_in
        elif sub == 2:
            return (b << 24) | (b << 8), carry_in
        else:
            return (b << 24) | (b << 16) | (b << 8) | b, carry_in
    unrot = 0x80 | (imm12 & 0x7F)
    rot = (imm12 >> 7) & 0x1F
    res = ror32(unrot, rot)
    return res, (res >> 31) & 1


def shift_c(val: int, stype: int, amount: int, carry_in: int) -> Tuple[int, int]:
    val &= MASK32
    if amount == 0:
        return val, carry_in
    if stype == 0:  # LSL
        if amount < 32:
            c = (val >> (32 - amount)) & 1
            return (val << amount) & MASK32, c
        elif amount == 32:
            return 0, val & 1
        return 0, 0
    elif stype == 1:  # LSR
        if amount < 32:
            c = (val >> (amount - 1)) & 1
            return val >> amount, c
        elif amount == 32:
            return 0, (val >> 31) & 1
        return 0, 0
    elif stype == 2:  # ASR
        sv = s32(val)
        if amount < 32:
            c = (val >> (amount - 1)) & 1
            return (sv >> amount) & MASK32, c
        c = (val >> 31) & 1
        return (MASK32 if c else 0), c
    else:  # ROR / RRX
        if amount == 0:
            return val, carry_in
        r = ror32(val, amount)
        return r, (r >> 31) & 1


def add_with_carry(a: int, b: int, carry_in: int) -> Tuple[int, int, int]:
    """Returns (result32, carry_out, overflow)."""
    a &= MASK32
    b &= MASK32
    usum = a + b + (carry_in & 1)
    ssum = s32(a) + s32(b) + (carry_in & 1)
    res = usum & MASK32
    carry = 1 if usum > MASK32 else 0
    overflow = 1 if s32(res) != ssum else 0
    return res, carry, overflow


@dataclass
class BranchRecord:
    pc: int
    mnemonic: str
    taken: int = 0
    not_taken: int = 0
    last_z: int = 0
    last_r0: int = 0


@dataclass
class CallEvent:
    caller_pc: int
    target_va: int
    args: Tuple[int, int, int, int]
    is_hook: bool = False
    ret_r0: Optional[int] = None


class Thumb2Emulator:
    """Self-contained ARMv7 Thumb-2 CPU emulator backed by real cpapp-b.bin bytes."""

    PAGE_SHIFT = 12
    PAGE_SIZE = 1 << 12

    def __init__(
        self,
        rom_bytes: bytes,
        rom_base: int = CP_BASE,
        max_steps: int = 200_000,
    ):
        self.rom = bytearray(rom_bytes)
        self.rom_base = rom_base
        self.rom_end = rom_base + len(self.rom)
        self.max_steps = max_steps

        # Writable sparse RAM pages (overlaying non-ROM RAM, and writable data inside CP if modified)
        self.pages: Dict[int, bytearray] = {}
        # Registers r0..r15 (r13=sp, r14=lr, r15=pc)
        self.r: List[int] = [0] * 16
        # CPSR flags
        self.N = 0
        self.Z = 0
        self.C = 0
        self.V = 0
        # IT block queue: list of condition codes (0..15) for upcoming 1..4 instructions
        self.it_queue: List[int] = []

        # Hooks: va (even) -> callable(emu) -> Optional[int] (if returns int, sets r0 and returns via lr)
        self.hooks: Dict[int, Callable[["Thumb2Emulator"], Optional[int]]] = {}

        # Instrumentation
        self.insn_count: int = 0
        self.call_trace: List[CallEvent] = []
        self.branch_cov: Dict[int, BranchRecord] = {}
        self.watched_pcs: Dict[int, List[Dict[str, int]]] = {}
        self._watch_set: set[int] = set()

        # Default stack
        self.r[13] = 0x2F010000

    @classmethod
    def from_cp_file(
        cls,
        path: Path = CP_DEFAULT_PATH,
        verify_sha: bool = True,
        patches: Optional[List[Tuple[int, bytes]]] = None,
    ) -> "Thumb2Emulator":
        raw = bytearray(path.read_bytes())
        if verify_sha:
            got = hashlib.sha256(raw).hexdigest()
            if got != CP_EXPECTED_SHA256:
                raise EmuError(f"cpapp-b.bin SHA256 mismatch: {got}")
        if patches:
            for file_off, new_bytes in patches:
                raw[file_off : file_off + len(new_bytes)] = new_bytes
        return cls(bytes(raw), rom_base=CP_BASE)

    def watch_pc(self, pc: int) -> None:
        self._watch_set.add(pc & ~1)

    def add_hook(self, va: int, fn: Callable[["Thumb2Emulator"], Optional[int]]) -> None:
        self.hooks[va & ~1] = fn

    # --- Memory Access ---
    def _get_page_for_write(self, page_idx: int) -> bytearray:
        pg = self.pages.get(page_idx)
        if pg is None:
            pg = bytearray(self.PAGE_SIZE)
            base = page_idx << self.PAGE_SHIFT
            # Copy overlapping ROM/DATA bytes into writable page on first write (CoW)
            lo = max(base, self.rom_base)
            hi = min(base + self.PAGE_SIZE, self.rom_end)
            if lo < hi:
                pg[lo - base : hi - base] = self.rom[lo - self.rom_base : hi - self.rom_base]
            self.pages[page_idx] = pg
        return pg

    def read_u8(self, addr: int) -> int:
        addr &= MASK32
        pg = self.pages.get(addr >> self.PAGE_SHIFT)
        if pg is not None:
            return pg[addr & 0xFFF]
        if self.rom_base <= addr < self.rom_end:
            return self.rom[addr - self.rom_base]
        return 0

    def write_u8(self, addr: int, val: int) -> None:
        addr &= MASK32
        pg = self._get_page_for_write(addr >> self.PAGE_SHIFT)
        pg[addr & 0xFFF] = val & 0xFF

    def read_bytes(self, addr: int, size: int) -> bytes:
        return bytes(self.read_u8(addr + i) for i in range(size))

    def write_bytes(self, addr: int, data: bytes | bytearray) -> None:
        for i, b in enumerate(data):
            self.write_u8(addr + i, b)

    def read_u16(self, addr: int) -> int:
        return self.read_u8(addr) | (self.read_u8(addr + 1) << 8)

    def write_u16(self, addr: int, val: int) -> None:
        self.write_u8(addr, val & 0xFF)
        self.write_u8(addr + 1, (val >> 8) & 0xFF)

    def read_u32(self, addr: int) -> int:
        return (
            self.read_u8(addr)
            | (self.read_u8(addr + 1) << 8)
            | (self.read_u8(addr + 2) << 16)
            | (self.read_u8(addr + 3) << 24)
        )

    def write_u32(self, addr: int, val: int) -> None:
        self.write_u8(addr, val & 0xFF)
        self.write_u8(addr + 1, (val >> 8) & 0xFF)
        self.write_u8(addr + 2, (val >> 16) & 0xFF)
        self.write_u8(addr + 3, (val >> 24) & 0xFF)

    def fetch_hw(self, pc: int) -> int:
        if self.rom_base <= pc <= self.rom_end - 2:
            pg = self.pages.get(pc >> self.PAGE_SHIFT)
            if pg is None:
                off = pc - self.rom_base
                return self.rom[off] | (self.rom[off + 1] << 8)
        return self.read_u16(pc)

    # --- Flags & Conditions ---
    def set_nz(self, val: int) -> None:
        val &= MASK32
        self.N = (val >> 31) & 1
        self.Z = 1 if val == 0 else 0

    def cond_passed(self, cond: int) -> bool:
        c = cond & 0xF
        if c == 0:   return self.Z == 1                       # EQ
        if c == 1:   return self.Z == 0                       # NE
        if c == 2:   return self.C == 1                       # CS / HS
        if c == 3:   return self.C == 0                       # CC / LO
        if c == 4:   return self.N == 1                       # MI
        if c == 5:   return self.N == 0                       # PL
        if c == 6:   return self.V == 1                       # VS
        if c == 7:   return self.V == 0                       # VC
        if c == 8:   return self.C == 1 and self.Z == 0       # HI
        if c == 9:   return self.C == 0 or self.Z == 1        # LS
        if c == 10:  return self.N == self.V                  # GE
        if c == 11:  return self.N != self.V                  # LT
        if c == 12:  return self.Z == 0 and self.N == self.V  # GT
        if c == 13:  return self.Z == 1 or self.N != self.V   # LE
        return True                                           # AL

    def _record_branch(self, pc: int, mnem: str, taken: bool) -> None:
        rec = self.branch_cov.get(pc)
        if rec is None:
            rec = BranchRecord(pc=pc, mnemonic=mnem)
            self.branch_cov[pc] = rec
        if taken:
            rec.taken += 1
        else:
            rec.not_taken += 1
        rec.last_z = self.Z
        rec.last_r0 = self.r[0]

    def _do_call(self, caller_pc: int, target: int, next_pc: int) -> None:
        target_even = target & ~1
        ev = CallEvent(
            caller_pc=caller_pc,
            target_va=target_even,
            args=(self.r[0], self.r[1], self.r[2], self.r[3]),
            is_hook=(target_even in self.hooks),
        )
        self.call_trace.append(ev)
        if target_even in self.hooks:
            self.r[14] = (next_pc | 1) & MASK32
            ret = self.hooks[target_even](self)
            if ret is not None:
                self.r[0] = ret & MASK32
            ev.ret_r0 = self.r[0]
            self.r[15] = next_pc & ~1
        else:
            self.r[14] = (next_pc | 1) & MASK32
            self.r[15] = target_even

    def _do_tail_branch(self, caller_pc: int, target: int) -> None:
        target_even = target & ~1
        if target_even in self.hooks:
            ev = CallEvent(
                caller_pc=caller_pc,
                target_va=target_even,
                args=(self.r[0], self.r[1], self.r[2], self.r[3]),
                is_hook=True,
            )
            self.call_trace.append(ev)
            ret = self.hooks[target_even](self)
            if ret is not None:
                self.r[0] = ret & MASK32
            ev.ret_r0 = self.r[0]
            self.r[15] = self.r[14] & ~1
        else:
            self.r[15] = target_even

    # --- Public Entrypoint ---
    def call(
        self,
        func_va: int,
        r0: int = 0,
        r1: int = 0,
        r2: int = 0,
        r3: int = 0,
        stack_args: Tuple[int, ...] = (),
        sp_base: int = 0x2F010000,
        preserve_flags: bool = False,
    ) -> int:
        self.r[0] = r0 & MASK32
        self.r[1] = r1 & MASK32
        self.r[2] = r2 & MASK32
        self.r[3] = r3 & MASK32
        sp = sp_base - 4 * len(stack_args)
        for idx, val in enumerate(stack_args):
            self.write_u32(sp + 4 * idx, val)
        self.r[13] = sp
        self.r[14] = SENTINEL_LR | 1
        self.r[15] = func_va & ~1
        self.it_queue.clear()
        if not preserve_flags:
            self.N = self.Z = self.C = self.V = 0

        ev = CallEvent(
            caller_pc=0,
            target_va=func_va & ~1,
            args=(self.r[0], self.r[1], self.r[2], self.r[3]),
            is_hook=((func_va & ~1) in self.hooks),
        )
        self.call_trace.append(ev)

        if (func_va & ~1) in self.hooks:
            ret = self.hooks[func_va & ~1](self)
            if ret is not None:
                self.r[0] = ret & MASK32
            ev.ret_r0 = self.r[0]
            return self.r[0]

        steps = 0
        while self.r[15] != SENTINEL_LR:
            if steps >= self.max_steps:
                raise EmuError(f"Step limit {self.max_steps} exceeded at PC=0x{self.r[15]:08x}")
            self.step()
            steps += 1
        ev.ret_r0 = self.r[0]
        return self.r[0]

    # --- Fetch-Decode-Execute ---
    def step(self) -> None:
        pc = self.r[15] & ~1
        if pc in self._watch_set:
            self.watched_pcs.setdefault(pc, []).append(
                {
                    "r0": self.r[0],
                    "r1": self.r[1],
                    "r2": self.r[2],
                    "r3": self.r[3],
                    "r4": self.r[4],
                    "N": self.N,
                    "Z": self.Z,
                    "C": self.C,
                    "V": self.V,
                }
            )

        hw1 = self.fetch_hw(pc)
        is_32 = (hw1 & 0xF800) in (0xE800, 0xF000, 0xF800)
        in_it = len(self.it_queue) > 0
        it_cond = self.it_queue.pop(0) if in_it else 14

        if in_it and not self.cond_passed(it_cond):
            self.r[15] = pc + (4 if is_32 else 2)
            self.insn_count += 1
            return

        self.insn_count += 1
        if is_32:
            hw2 = self.fetch_hw(pc + 2)
            self._exec_thumb32(pc, hw1, hw2, in_it)
        else:
            self._exec_thumb16(pc, hw1, in_it)

    # --- Thumb-16 Execution ---
    def _exec_thumb16(self, pc: int, hw: int, in_it: bool) -> None:
        next_pc = pc + 2
        op_top = hw >> 10
        setflags = not in_it

        # Shift / Add / Sub / Mov / Cmp (00xxxx)
        if (hw >> 14) == 0:
            op = (hw >> 11) & 7
            if op in (0, 1, 2):  # LSL/LSR/ASR imm5
                imm5 = (hw >> 6) & 0x1F
                rm = (hw >> 3) & 7
                rd = hw & 7
                amt = 32 if (op != 0 and imm5 == 0) else imm5
                res, c = shift_c(self.r[rm], op, amt, self.C)
                self.r[rd] = res
                if setflags:
                    self.set_nz(res)
                    if amt != 0:
                        self.C = c
                self.r[15] = next_pc
                return
            elif op == 3:  # ADD/SUB reg / imm3
                sub_op = (hw >> 9) & 3
                rn = (hw >> 3) & 7
                rd = hw & 7
                rm_imm = (hw >> 6) & 7
                op2 = self.r[rm_imm] if sub_op in (0, 1) else rm_imm
                is_sub = sub_op in (1, 3)
                res, c, v = add_with_carry(self.r[rn], (~op2) & MASK32 if is_sub else op2, 1 if is_sub else 0)
                self.r[rd] = res
                if setflags:
                    self.set_nz(res)
                    self.C, self.V = c, v
                self.r[15] = next_pc
                return
            elif op == 4:  # MOVS Rd, #imm8
                rd = (hw >> 8) & 7
                imm8 = hw & 0xFF
                self.r[rd] = imm8
                if setflags:
                    self.set_nz(imm8)
                self.r[15] = next_pc
                return
            elif op == 5:  # CMP Rn, #imm8
                rn = (hw >> 8) & 7
                imm8 = hw & 0xFF
                res, c, v = add_with_carry(self.r[rn], (~imm8) & MASK32, 1)
                self.set_nz(res)
                self.C, self.V = c, v
                self.r[15] = next_pc
                return
            elif op in (6, 7):  # ADDS / SUBS Rdn, #imm8
                rd = (hw >> 8) & 7
                imm8 = hw & 0xFF
                is_sub = op == 7
                res, c, v = add_with_carry(self.r[rd], (~imm8) & MASK32 if is_sub else imm8, 1 if is_sub else 0)
                self.r[rd] = res
                if setflags:
                    self.set_nz(res)
                    self.C, self.V = c, v
                self.r[15] = next_pc
                return

        # Data-processing register (010000)
        if op_top == 0b010000:
            dp = (hw >> 6) & 0xF
            rm = (hw >> 3) & 7
            rdn = hw & 7
            a, b = self.r[rdn], self.r[rm]
            if dp == 0:    res = a & b; self.r[rdn] = res; setflags and self.set_nz(res)
            elif dp == 1:  res = a ^ b; self.r[rdn] = res; setflags and self.set_nz(res)
            elif dp == 2:  # LSL
                sh = b & 0xFF
                res, c = shift_c(a, 0, sh, self.C)
                self.r[rdn] = res
                if setflags:
                    self.set_nz(res)
                    if sh: self.C = c
            elif dp == 3:  # LSR
                sh = b & 0xFF
                res, c = shift_c(a, 1, sh, self.C)
                self.r[rdn] = res
                if setflags:
                    self.set_nz(res)
                    if sh: self.C = c
            elif dp == 4:  # ASR
                sh = b & 0xFF
                res, c = shift_c(a, 2, sh, self.C)
                self.r[rdn] = res
                if setflags:
                    self.set_nz(res)
                    if sh: self.C = c
            elif dp == 5:  # ADC
                res, c, v = add_with_carry(a, b, self.C)
                self.r[rdn] = res
                if setflags: self.set_nz(res); self.C, self.V = c, v
            elif dp == 6:  # SBC
                res, c, v = add_with_carry(a, (~b) & MASK32, self.C)
                self.r[rdn] = res
                if setflags: self.set_nz(res); self.C, self.V = c, v
            elif dp == 7:  # ROR
                sh = b & 0xFF
                res, c = shift_c(a, 3, sh, self.C)
                self.r[rdn] = res
                if setflags:
                    self.set_nz(res)
                    if sh: self.C = c
            elif dp == 8:  # TST
                self.set_nz(a & b)
            elif dp == 9:  # RSB #0 (NEG)
                res, c, v = add_with_carry((~b) & MASK32, 0, 1)
                self.r[rdn] = res
                if setflags: self.set_nz(res); self.C, self.V = c, v
            elif dp == 10:  # CMP
                res, c, v = add_with_carry(a, (~b) & MASK32, 1)
                self.set_nz(res); self.C, self.V = c, v
            elif dp == 11:  # CMN
                res, c, v = add_with_carry(a, b, 0)
                self.set_nz(res); self.C, self.V = c, v
            elif dp == 12:  # ORR
                res = a | b; self.r[rdn] = res; setflags and self.set_nz(res)
            elif dp == 13:  # MUL
                res = (a * b) & MASK32; self.r[rdn] = res; setflags and self.set_nz(res)
            elif dp == 14:  # BIC
                res = a & ((~b) & MASK32); self.r[rdn] = res; setflags and self.set_nz(res)
            elif dp == 15:  # MVN
                res = (~b) & MASK32; self.r[rdn] = res; setflags and self.set_nz(res)
            self.r[15] = next_pc
            return

        # Special data / branch exchange (010001)
        if op_top == 0b010001:
            op = (hw >> 8) & 3
            rm = (hw >> 3) & 0xF
            rdn = ((hw >> 4) & 8) | (hw & 7)
            val_m = (pc + 4) if rm == 15 else self.r[rm]
            if op == 0:  # ADD high reg
                val_d = (pc + 4) if rdn == 15 else self.r[rdn]
                res = (val_d + val_m) & MASK32
                if rdn == 15:
                    self.r[15] = res & ~1
                else:
                    self.r[rdn] = res
                    self.r[15] = next_pc
                return
            elif op == 1:  # CMP high reg
                res, c, v = add_with_carry(self.r[rdn], (~val_m) & MASK32, 1)
                self.set_nz(res); self.C, self.V = c, v
                self.r[15] = next_pc
                return
            elif op == 2:  # MOV high reg
                if rdn == 15:
                    self.r[15] = val_m & ~1
                else:
                    self.r[rdn] = val_m
                    self.r[15] = next_pc
                return
            elif op == 3:  # BX / BLX
                link = (hw >> 7) & 1
                if link:
                    self._do_call(pc, val_m, next_pc)
                else:
                    if (val_m & ~1) == SENTINEL_LR:
                        self.r[15] = SENTINEL_LR
                    else:
                        self._do_tail_branch(pc, val_m)
                return

        # LDR literal (01001)
        if (hw >> 11) == 0b01001:
            rt = (hw >> 8) & 7
            imm8 = hw & 0xFF
            base = (pc + 4) & ~3
            self.r[rt] = self.read_u32(base + (imm8 << 2))
            self.r[15] = next_pc
            return

        # Load/Store register offset (0101)
        if (hw >> 12) == 0b0101:
            op = (hw >> 9) & 7
            rm = (hw >> 6) & 7
            rn = (hw >> 3) & 7
            rt = hw & 7
            addr = (self.r[rn] + self.r[rm]) & MASK32
            if op == 0:   self.write_u32(addr, self.r[rt])
            elif op == 1: self.write_u16(addr, self.r[rt])
            elif op == 2: self.write_u8(addr, self.r[rt])
            elif op == 3: self.r[rt] = s8(self.read_u8(addr)) & MASK32
            elif op == 4: self.r[rt] = self.read_u32(addr)
            elif op == 5: self.r[rt] = self.read_u16(addr)
            elif op == 6: self.r[rt] = self.read_u8(addr)
            elif op == 7: self.r[rt] = s16(self.read_u16(addr)) & MASK32
            self.r[15] = next_pc
            return

        # Load/Store word/byte imm5 (011x)
        if (hw >> 13) == 0b011:
            is_byte = (hw >> 12) & 1
            is_load = (hw >> 11) & 1
            imm5 = (hw >> 6) & 0x1F
            rn = (hw >> 3) & 7
            rt = hw & 7
            addr = (self.r[rn] + (imm5 if is_byte else (imm5 << 2))) & MASK32
            if is_load:
                self.r[rt] = self.read_u8(addr) if is_byte else self.read_u32(addr)
            else:
                if is_byte: self.write_u8(addr, self.r[rt])
                else: self.write_u32(addr, self.r[rt])
            self.r[15] = next_pc
            return

        # Load/Store halfword imm5 (1000x)
        if (hw >> 12) == 0b1000:
            is_load = (hw >> 11) & 1
            imm5 = (hw >> 6) & 0x1F
            rn = (hw >> 3) & 7
            rt = hw & 7
            addr = (self.r[rn] + (imm5 << 1)) & MASK32
            if is_load: self.r[rt] = self.read_u16(addr)
            else: self.write_u16(addr, self.r[rt])
            self.r[15] = next_pc
            return

        # Load/Store SP-relative (1001x)
        if (hw >> 12) == 0b1001:
            is_load = (hw >> 11) & 1
            rt = (hw >> 8) & 7
            imm8 = hw & 0xFF
            addr = (self.r[13] + (imm8 << 2)) & MASK32
            if is_load: self.r[rt] = self.read_u32(addr)
            else: self.write_u32(addr, self.r[rt])
            self.r[15] = next_pc
            return

        # ADR (10100) & ADD SP+imm (10101)
        if (hw >> 12) == 0b1010:
            is_sp = (hw >> 11) & 1
            rd = (hw >> 8) & 7
            imm8 = hw & 0xFF
            base = self.r[13] if is_sp else ((pc + 4) & ~3)
            self.r[rd] = (base + (imm8 << 2)) & MASK32
            self.r[15] = next_pc
            return

        # Miscellaneous 16-bit (1011)
        if (hw >> 12) == 0b1011:
            # ADD/SUB SP, #imm7
            if (hw >> 8) == 0xB0:
                is_sub = (hw >> 7) & 1
                imm = (hw & 0x7F) << 2
                self.r[13] = (self.r[13] - imm if is_sub else self.r[13] + imm) & MASK32
                self.r[15] = next_pc
                return
            # CBZ / CBNZ (1011 x0x1)
            if (hw & 0xF500) == 0xB100:
                nz = (hw >> 11) & 1
                i = (hw >> 9) & 1
                imm5 = (hw >> 3) & 0x1F
                rn = hw & 7
                imm = (i << 6) | (imm5 << 1)
                cond_ok = (self.r[rn] != 0) if nz else (self.r[rn] == 0)
                self._record_branch(pc, "cbnz" if nz else "cbz", cond_ok)
                self.r[15] = (pc + 4 + imm) & MASK32 if cond_ok else next_pc
                return
            # SXTH/SXTB/UXTH/UXTB (1011 0010)
            if (hw >> 8) == 0xB2:
                op = (hw >> 6) & 3
                rm = (hw >> 3) & 7
                rd = hw & 7
                v = self.r[rm]
                if op == 0:   self.r[rd] = s16(v) & MASK32
                elif op == 1: self.r[rd] = s8(v) & MASK32
                elif op == 2: self.r[rd] = v & 0xFFFF
                elif op == 3: self.r[rd] = v & 0xFF
                self.r[15] = next_pc
                return
            # PUSH (1011 010)
            if (hw >> 9) == 0b1011010:
                m = (hw >> 8) & 1
                regs = [i for i in range(8) if (hw >> i) & 1]
                if m:
                    regs.append(14)
                sp = (self.r[13] - 4 * len(regs)) & MASK32
                self.r[13] = sp
                for idx, rnum in enumerate(regs):
                    self.write_u32(sp + 4 * idx, self.r[rnum])
                self.r[15] = next_pc
                return
            # POP (1011 110)
            if (hw >> 9) == 0b1011110:
                p = (hw >> 8) & 1
                regs = [i for i in range(8) if (hw >> i) & 1]
                sp = self.r[13]
                for idx, rnum in enumerate(regs):
                    self.r[rnum] = self.read_u32(sp + 4 * idx)
                off = 4 * len(regs)
                if p:
                    ret_pc = self.read_u32(sp + off)
                    self.r[13] = (sp + off + 4) & MASK32
                    self.r[15] = ret_pc & ~1
                else:
                    self.r[13] = (sp + off) & MASK32
                    self.r[15] = next_pc
                return
            # REV/REV16/REVSH (1011 1010)
            if (hw >> 8) == 0xBA:
                op = (hw >> 6) & 3
                rm = (hw >> 3) & 7
                rd = hw & 7
                v = self.r[rm]
                if op == 0:  # REV
                    self.r[rd] = ((v & 0xFF) << 24) | ((v & 0xFF00) << 8) | ((v >> 8) & 0xFF00) | ((v >> 24) & 0xFF)
                elif op == 1:  # REV16
                    self.r[rd] = ((v & 0x00FF00FF) << 8) | ((v >> 8) & 0x00FF00FF)
                elif op == 3:  # REVSH
                    h = ((v & 0xFF) << 8) | ((v >> 8) & 0xFF)
                    self.r[rd] = s16(h) & MASK32
                else:
                    raise UnimplementedInstruction(pc, hw)
                self.r[15] = next_pc
                return
            # IT / NOP / hints (1011 1111)
            if (hw >> 8) == 0xBF:
                mask = hw & 0xF
                firstcond = (hw >> 4) & 0xF
                if mask == 0:
                    # NOP / YIELD / WFE / WFI / SEV
                    self.r[15] = next_pc
                    return
                # IT block decoding
                fc0 = firstcond & 1
                queue = [firstcond]
                if mask == 0x8:
                    pass
                elif (mask & 0x7) == 0x4:
                    queue.append((firstcond & 0xE) | ((mask >> 3) & 1))
                elif (mask & 0x3) == 0x2:
                    queue.append((firstcond & 0xE) | ((mask >> 3) & 1))
                    queue.append((firstcond & 0xE) | ((mask >> 2) & 1))
                else:
                    queue.append((firstcond & 0xE) | ((mask >> 3) & 1))
                    queue.append((firstcond & 0xE) | ((mask >> 2) & 1))
                    queue.append((firstcond & 0xE) | ((mask >> 1) & 1))
                self.it_queue = queue
                self._record_branch(pc, f"it(cond={firstcond})", self.cond_passed(firstcond))
                self.r[15] = next_pc
                return

        # STMIA / LDMIA (1100)
        if (hw >> 12) == 0b1100:
            is_load = (hw >> 11) & 1
            rn = (hw >> 8) & 7
            regs = [i for i in range(8) if (hw >> i) & 1]
            addr = self.r[rn]
            if is_load:
                for rnum in regs:
                    self.r[rnum] = self.read_u32(addr)
                    addr = (addr + 4) & MASK32
                if rn not in regs:
                    self.r[rn] = addr
            else:
                for rnum in regs:
                    self.write_u32(addr, self.r[rnum])
                    addr = (addr + 4) & MASK32
                self.r[rn] = addr
            self.r[15] = next_pc
            return

        # Conditional Branch B<c> (1101)
        if (hw >> 12) == 0b1101:
            cond = (hw >> 8) & 0xF
            if cond < 14:
                imm8 = sign_extend(hw & 0xFF, 8) << 1
                taken = self.cond_passed(cond)
                self._record_branch(pc, f"b_cond_{cond}", taken)
                self.r[15] = (pc + 4 + imm8) & MASK32 if taken else next_pc
                return

        # Unconditional Branch B (11100)
        if (hw >> 11) == 0b11100:
            imm11 = sign_extend(hw & 0x7FF, 11) << 1
            self.r[15] = (pc + 4 + imm11) & MASK32
            return

        raise UnimplementedInstruction(pc, hw)

    # --- Thumb-32 Execution ---
    def _exec_thumb32(self, pc: int, hw1: int, hw2: int, in_it: bool) -> None:
        next_pc = pc + 4
        op1 = (hw1 >> 11) & 3
        op2 = (hw1 >> 4) & 0x7F
        op = (hw2 >> 15) & 1

        # ------------------------------------------------------------------
        # Group op1 == 01 (hw1: 1110 1...)
        # ------------------------------------------------------------------
        if op1 == 1:
            # Load/Store multiple (00x x1x0) -> PUSH.W / POP.W / LDM / STM
            if (op2 & 0x64) == 0x00:
                opc = (hw1 >> 7) & 3
                w = (hw1 >> 5) & 1
                l = (hw1 >> 4) & 1
                rn = hw1 & 0xF
                regs = [i for i in range(16) if (hw2 >> i) & 1]
                base = self.r[rn]
                if opc == 1:  # LDM.W / STM.W (IA) / POP.W
                    addr = base
                    for rnum in regs:
                        if l:
                            val = self.read_u32(addr)
                            if rnum == 15:
                                self.r[15] = val & ~1
                            else:
                                self.r[rnum] = val
                        else:
                            self.write_u32(addr, self.r[rnum])
                        addr = (addr + 4) & MASK32
                    if w and not (l and rn in regs):
                        self.r[rn] = addr
                    if not (l and 15 in regs):
                        self.r[15] = next_pc
                    return
                elif opc == 2:  # STMDB / LDMDB / PUSH.W
                    addr = (base - 4 * len(regs)) & MASK32
                    new_base = addr
                    for rnum in regs:
                        if l:
                            val = self.read_u32(addr)
                            if rnum == 15:
                                self.r[15] = val & ~1
                            else:
                                self.r[rnum] = val
                        else:
                            self.write_u32(addr, self.r[rnum])
                        addr = (addr + 4) & MASK32
                    if w and not (l and rn in regs):
                        self.r[rn] = new_base
                    if not (l and 15 in regs):
                        self.r[15] = next_pc
                    return

            # Load/Store dual, table branch (00x x1x1)
            if (op2 & 0x64) == 0x04:
                # TBB / TBH: 1110 1000 1101 Rn | 1111 0000 000H Rm
                if (hw1 & 0xFFF0) == 0xE8D0 and (hw2 & 0xFFE0) == 0xF000:
                    rn = hw1 & 0xF
                    rm = hw2 & 0xF
                    is_h = (hw2 >> 4) & 1
                    base = (pc + 4) if rn == 15 else self.r[rn]
                    idx = self.r[rm]
                    off = self.read_u16(base + (idx << 1)) if is_h else self.read_u8(base + idx)
                    self.r[15] = (pc + 4 + (off << 1)) & MASK32
                    return
                # LDRD / STRD (immediate): 1110 100 P U 1 W L Rn | Rt Rt2 imm8
                if (hw1 & 0xFE40) == 0xE840 and ((hw1 >> 8) & 1 or (hw1 >> 5) & 1):
                    p = (hw1 >> 8) & 1
                    u = (hw1 >> 7) & 1
                    w = (hw1 >> 5) & 1
                    l = (hw1 >> 4) & 1
                    rn = hw1 & 0xF
                    rt = (hw2 >> 12) & 0xF
                    rt2 = (hw2 >> 8) & 0xF
                    imm32 = (hw2 & 0xFF) << 2
                    base = ((pc + 4) & ~3) if rn == 15 else self.r[rn]
                    off_addr = (base + imm32) & MASK32 if u else (base - imm32) & MASK32
                    addr = off_addr if p else base
                    if l:
                        self.r[rt] = self.read_u32(addr)
                        self.r[rt2] = self.read_u32((addr + 4) & MASK32)
                    else:
                        self.write_u32(addr, self.r[rt])
                        self.write_u32((addr + 4) & MASK32, self.r[rt2])
                    if w:
                        self.r[rn] = off_addr
                    self.r[15] = next_pc
                    return

            # Data-processing shifted register (010xxxx)
            if (op2 & 0x60) == 0x20:
                dp = (hw1 >> 5) & 0xF
                s_bit = (hw1 >> 4) & 1
                rn = hw1 & 0xF
                imm3 = (hw2 >> 12) & 7
                rd = (hw2 >> 8) & 0xF
                imm2 = (hw2 >> 6) & 3
                stype = (hw2 >> 4) & 3
                rm = hw2 & 0xF
                sh_amt = (imm3 << 2) | imm2
                if stype in (1, 2) and sh_amt == 0:
                    sh_amt = 32
                if stype == 3 and sh_amt == 0:  # RRX
                    op2_val = ((self.C << 31) | (self.r[rm] >> 1)) & MASK32
                    sh_c = self.r[rm] & 1
                else:
                    op2_val, sh_c = shift_c(self.r[rm], stype, sh_amt, self.C)

                # PKHBT / PKHTB: dp == 6 (1110 1010 1100)
                if dp == 6 and s_bit == 0:
                    tb = (hw2 >> 5) & 1
                    sh = (imm3 << 2) | imm2
                    if tb:
                        shifted = (s32(self.r[rm]) >> (32 if sh == 0 else sh)) & MASK32
                        self.r[rd] = (self.r[rn] & 0xFFFF0000) | (shifted & 0xFFFF)
                    else:
                        shifted = (self.r[rm] << sh) & MASK32
                        self.r[rd] = (self.r[rn] & 0xFFFF) | (shifted & 0xFFFF0000)
                    self.r[15] = next_pc
                    return

                a = self.r[rn]
                if dp == 0:  # AND / TST
                    res = a & op2_val
                    if rd != 15: self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C = sh_c
                elif dp == 1:  # BIC
                    res = a & ((~op2_val) & MASK32)
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C = sh_c
                elif dp == 2:  # ORR / MOV / LSL / LSR / ASR / ROR
                    res = op2_val if rn == 15 else (a | op2_val)
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C = sh_c
                elif dp == 3:  # ORN / MVN
                    res = ((~op2_val) & MASK32) if rn == 15 else (a | ((~op2_val) & MASK32))
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C = sh_c
                elif dp == 4:  # EOR / TEQ
                    res = a ^ op2_val
                    if rd != 15: self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C = sh_c
                elif dp == 8:  # ADD / CMN
                    res, c, v = add_with_carry(a, op2_val, 0)
                    if rd != 15: self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C, self.V = c, v
                elif dp == 10:  # ADC
                    res, c, v = add_with_carry(a, op2_val, self.C)
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C, self.V = c, v
                elif dp == 11:  # SBC
                    res, c, v = add_with_carry(a, (~op2_val) & MASK32, self.C)
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C, self.V = c, v
                elif dp == 13:  # SUB / CMP
                    res, c, v = add_with_carry(a, (~op2_val) & MASK32, 1)
                    if rd != 15: self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C, self.V = c, v
                elif dp == 14:  # RSB
                    res, c, v = add_with_carry((~a) & MASK32, op2_val, 1)
                    self.r[rd] = res
                    if s_bit: self.set_nz(res); self.C, self.V = c, v
                else:
                    raise UnimplementedInstruction(pc, hw1, hw2, f"dp_shreg dp={dp}")
                self.r[15] = next_pc
                return

        # ------------------------------------------------------------------
        # Group op1 == 10 (hw1: 1111 0...)
        # ------------------------------------------------------------------
        if op1 == 2:
            if op == 0:
                # Data-processing modified immediate (op2 & 0x20 == 0)
                if (op2 & 0x20) == 0:
                    i = (hw1 >> 10) & 1
                    dp = (hw1 >> 5) & 0xF
                    s_bit = (hw1 >> 4) & 1
                    rn = hw1 & 0xF
                    imm3 = (hw2 >> 12) & 7
                    rd = (hw2 >> 8) & 0xF
                    imm8 = hw2 & 0xFF
                    imm12 = (i << 11) | (imm3 << 8) | imm8
                    imm32, sh_c = thumb_expand_imm_c(imm12, self.C)
                    a = self.r[rn]
                    if dp == 0:  # AND / TST
                        res = a & imm32
                        if rd != 15: self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C = sh_c
                    elif dp == 1:  # BIC
                        res = a & ((~imm32) & MASK32)
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C = sh_c
                    elif dp == 2:  # ORR / MOV
                        res = imm32 if rn == 15 else (a | imm32)
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C = sh_c
                    elif dp == 3:  # ORN / MVN
                        res = ((~imm32) & MASK32) if rn == 15 else (a | ((~imm32) & MASK32))
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C = sh_c
                    elif dp == 4:  # EOR / TEQ
                        res = a ^ imm32
                        if rd != 15: self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C = sh_c
                    elif dp == 8:  # ADD / CMN
                        res, c, v = add_with_carry(a, imm32, 0)
                        if rd != 15: self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C, self.V = c, v
                    elif dp == 10:  # ADC
                        res, c, v = add_with_carry(a, imm32, self.C)
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C, self.V = c, v
                    elif dp == 11:  # SBC
                        res, c, v = add_with_carry(a, (~imm32) & MASK32, self.C)
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C, self.V = c, v
                    elif dp == 13:  # SUB / CMP
                        res, c, v = add_with_carry(a, (~imm32) & MASK32, 1)
                        if rd != 15: self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C, self.V = c, v
                    elif dp == 14:  # RSB
                        res, c, v = add_with_carry((~a) & MASK32, imm32, 1)
                        self.r[rd] = res
                        if s_bit: self.set_nz(res); self.C, self.V = c, v
                    else:
                        raise UnimplementedInstruction(pc, hw1, hw2, f"dp_modimm dp={dp}")
                    self.r[15] = next_pc
                    return

                # Data-processing plain binary immediate (op2 & 0x20 == 0x20)
                else:
                    sub = (hw1 >> 4) & 0x1F
                    i = (hw1 >> 10) & 1
                    rn = hw1 & 0xF
                    imm3 = (hw2 >> 12) & 7
                    rd = (hw2 >> 8) & 0xF
                    imm8 = hw2 & 0xFF
                    if sub in (0x00, 0x0A):  # ADDW / SUBW / ADR.W
                        imm12 = (i << 11) | (imm3 << 8) | imm8
                        base = ((pc + 4) & ~3) if rn == 15 else self.r[rn]
                        self.r[rd] = (base + imm12 if sub == 0 else base - imm12) & MASK32
                        self.r[15] = next_pc
                        return
                    elif sub == 0x04:  # MOVW
                        imm16 = (rn << 12) | (i << 11) | (imm3 << 8) | imm8
                        self.r[rd] = imm16
                        self.r[15] = next_pc
                        return
                    elif sub == 0x0C:  # MOVT
                        imm16 = (rn << 12) | (i << 11) | (imm3 << 8) | imm8
                        self.r[rd] = (self.r[rd] & 0xFFFF) | (imm16 << 16)
                        self.r[15] = next_pc
                        return
                    elif sub in (0x14, 0x1C):  # SBFX / UBFX
                        lsb = (imm3 << 2) | ((hw2 >> 6) & 3)
                        widthm1 = hw2 & 0x1F
                        width = widthm1 + 1
                        bits = (self.r[rn] >> lsb) & ((1 << width) - 1)
                        if sub == 0x14:
                            self.r[rd] = sign_extend(bits, width) & MASK32
                        else:
                            self.r[rd] = bits
                        self.r[15] = next_pc
                        return
                    elif sub == 0x16:  # BFI / BFC
                        lsb = (imm3 << 2) | ((hw2 >> 6) & 3)
                        msb = hw2 & 0x1F
                        width = msb - lsb + 1
                        mask = ((1 << width) - 1) << lsb
                        src = 0 if rn == 15 else ((self.r[rn] & ((1 << width) - 1)) << lsb)
                        self.r[rd] = (self.r[rd] & (~mask & MASK32)) | src
                        self.r[15] = next_pc
                        return
                    raise UnimplementedInstruction(pc, hw1, hw2, f"plain_imm sub={sub:#x}")

            # op == 1: Branches & Misc Control
            else:
                op2_hi = (hw2 >> 12) & 7
                # Conditional branch B<c>.W (op2_hi in (0, 2) and (hw1>>6)&0xf < 14)
                if (op2_hi & 5) == 0 and ((hw1 >> 6) & 0xF) < 14:
                    s = (hw1 >> 10) & 1
                    cond = (hw1 >> 6) & 0xF
                    imm6 = hw1 & 0x3F
                    j1 = (hw2 >> 13) & 1
                    j2 = (hw2 >> 11) & 1
                    imm11 = hw2 & 0x7FF
                    imm = (s << 20) | (j2 << 19) | (j1 << 18) | (imm6 << 12) | (imm11 << 1)
                    off = sign_extend(imm, 21)
                    taken = self.cond_passed(cond)
                    self._record_branch(pc, f"b_w_cond_{cond}", taken)
                    self.r[15] = (pc + 4 + off) & MASK32 if taken else next_pc
                    return
                # Unconditional B.W (op2_hi in (1, 3))
                if (op2_hi & 5) == 1:
                    s = (hw1 >> 10) & 1
                    imm10 = hw1 & 0x3FF
                    j1 = (hw2 >> 13) & 1
                    j2 = (hw2 >> 11) & 1
                    imm11 = hw2 & 0x7FF
                    i1 = (~(j1 ^ s)) & 1
                    i2 = (~(j2 ^ s)) & 1
                    imm = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | (imm11 << 1)
                    off = sign_extend(imm, 25)
                    self._do_tail_branch(pc, (pc + 4 + off) & MASK32)
                    return
                # BL (op2_hi in (5, 7)) & BLX (op2_hi in (4, 6))
                if (op2_hi & 4) == 4:
                    is_blx = (op2_hi & 1) == 0
                    s = (hw1 >> 10) & 1
                    imm10 = hw1 & 0x3FF
                    j1 = (hw2 >> 13) & 1
                    j2 = (hw2 >> 11) & 1
                    imm11 = hw2 & 0x7FF
                    i1 = (~(j1 ^ s)) & 1
                    i2 = (~(j2 ^ s)) & 1
                    if is_blx:
                        imm = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | ((imm11 & ~1) << 1)
                        off = sign_extend(imm, 25)
                        target = (((pc + 4) & ~3) + off) & MASK32
                    else:
                        imm = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | (imm11 << 1)
                        off = sign_extend(imm, 25)
                        target = (pc + 4 + off) & MASK32
                    self._do_call(pc, target, next_pc)
                    return
                # NOP.W / hints
                if hw1 == 0xF3AF and (hw2 & 0xFF00) == 0x8000:
                    self.r[15] = next_pc
                    return

        # ------------------------------------------------------------------
        # Group op1 == 11 (hw1: 1111 1...)
        # ------------------------------------------------------------------
        if op1 == 3:
            # Store single data item (op2 & 0x71 == 0x00)
            if (op2 & 0x71) == 0x00:
                size = (hw1 >> 5) & 3  # 0=B, 1=H, 2=W
                rn = hw1 & 0xF
                rt = (hw2 >> 12) & 0xF
                if (hw1 >> 7) & 1:  # Imm12 positive offset
                    addr = (self.r[rn] + (hw2 & 0xFFF)) & MASK32
                    wb = False
                    wb_addr = addr
                elif (hw2 & 0x0800):  # Imm8 with P/U/W
                    p = (hw2 >> 10) & 1
                    u = (hw2 >> 9) & 1
                    w = (hw2 >> 8) & 1
                    imm8 = hw2 & 0xFF
                    base = self.r[rn]
                    off_addr = (base + imm8) & MASK32 if u else (base - imm8) & MASK32
                    addr = off_addr if p else base
                    wb = bool(w)
                    wb_addr = off_addr
                else:  # Register shifted offset
                    rm = hw2 & 0xF
                    sh = (hw2 >> 4) & 3
                    addr = (self.r[rn] + ((self.r[rm] << sh) & MASK32)) & MASK32
                    wb = False
                    wb_addr = addr
                if size == 0:   self.write_u8(addr, self.r[rt])
                elif size == 1: self.write_u16(addr, self.r[rt])
                elif size == 2: self.write_u32(addr, self.r[rt])
                else: raise UnimplementedInstruction(pc, hw1, hw2, "str_size")
                if wb:
                    self.r[rn] = wb_addr
                self.r[15] = next_pc
                return

            # Load single data item (op2 & 0x67 in {1, 3, 5})
            if (op2 & 0x61) == 0x01 and (op2 & 0x06) != 0x06:
                is_signed = (hw1 >> 8) & 1
                size = (hw1 >> 5) & 3  # 0=B, 1=H, 2=W
                rn = hw1 & 0xF
                rt = (hw2 >> 12) & 0xF
                if rn == 15:  # Literal
                    u = (hw1 >> 7) & 1
                    imm12 = hw2 & 0xFFF
                    base = (pc + 4) & ~3
                    addr = (base + imm12) & MASK32 if u else (base - imm12) & MASK32
                    wb = False
                    wb_addr = addr
                elif (hw1 >> 7) & 1:  # Imm12
                    addr = (self.r[rn] + (hw2 & 0xFFF)) & MASK32
                    wb = False
                    wb_addr = addr
                elif (hw2 & 0x0800):  # Imm8 P/U/W
                    p = (hw2 >> 10) & 1
                    u = (hw2 >> 9) & 1
                    w = (hw2 >> 8) & 1
                    imm8 = hw2 & 0xFF
                    base = self.r[rn]
                    off_addr = (base + imm8) & MASK32 if u else (base - imm8) & MASK32
                    addr = off_addr if p else base
                    wb = bool(w)
                    wb_addr = off_addr
                else:  # Register shifted offset
                    rm = hw2 & 0xF
                    sh = (hw2 >> 4) & 3
                    addr = (self.r[rn] + ((self.r[rm] << sh) & MASK32)) & MASK32
                    wb = False
                    wb_addr = addr

                if rt == 15 and size == 2:
                    val = self.read_u32(addr)
                    if wb: self.r[rn] = wb_addr
                    self.r[15] = val & ~1
                    return
                if rt != 15:  # rt==15 on byte/halfword is PLD/PLI hint
                    if size == 0:
                        raw = self.read_u8(addr)
                        self.r[rt] = (s8(raw) & MASK32) if is_signed else raw
                    elif size == 1:
                        raw = self.read_u16(addr)
                        self.r[rt] = (s16(raw) & MASK32) if is_signed else raw
                    elif size == 2:
                        self.r[rt] = self.read_u32(addr)
                if wb:
                    self.r[rn] = wb_addr
                self.r[15] = next_pc
                return

            # Data-processing register (1111 1010 ...) -> shifts, UXTB/UXTH/UXTAB/SXTB/SXTH/CLZ/RBIT
            if (op2 & 0x70) == 0x20:
                dp1 = (hw1 >> 4) & 0xF
                rn = hw1 & 0xF
                rd = (hw2 >> 8) & 0xF
                dp2 = (hw2 >> 4) & 0xF
                rm = hw2 & 0xF
                # Register-controlled shifts: LSL.W / LSR.W / ASR.W / ROR.W (dp1 in 0..7, dp2 == 0)
                if dp1 <= 7 and dp2 == 0:
                    stype = dp1 >> 1
                    s_bit = dp1 & 1
                    sh = self.r[rm] & 0xFF
                    res, c = shift_c(self.r[rn], stype, sh, self.C)
                    self.r[rd] = res
                    if s_bit:
                        self.set_nz(res)
                        if sh: self.C = c
                    self.r[15] = next_pc
                    return
                # Extend & Add (dp1 in 0..5, (dp2 & 0x8) == 0x8)
                if dp1 <= 5 and (dp2 & 0x8) == 0x8:
                    rot = ((dp2 >> 0) & 3) * 8  # wait: bits[5:4] of hw2
                    rot = ((hw2 >> 4) & 3) * 8
                    rv = ror32(self.r[rm], rot)
                    if dp1 == 0:   ext = s16(rv) & MASK32           # SXTH / SXTAH
                    elif dp1 == 1: ext = rv & 0xFFFF                # UXTH / UXTAH
                    elif dp1 == 4: ext = s8(rv) & MASK32            # SXTB / SXTAB
                    elif dp1 == 5: ext = rv & 0xFF                  # UXTB / UXTAB
                    else: raise UnimplementedInstruction(pc, hw1, hw2, f"ext dp1={dp1}")
                    self.r[rd] = ext if rn == 15 else ((self.r[rn] + ext) & MASK32)
                    self.r[15] = next_pc
                    return
                # CLZ: hw1 = 0xfabn, hw2 = 0xfd8m
                if dp1 == 0xB and dp2 == 0x8:
                    v = self.r[rm]
                    self.r[rd] = 32 if v == 0 else (32 - v.bit_length())
                    self.r[15] = next_pc
                    return

            # Multiply / MLA / MLS / SMULBB / SMLABB (1111 1011 0...)
            if (op2 & 0x78) == 0x30:
                m_op1 = (hw1 >> 4) & 7
                rn = hw1 & 0xF
                ra = (hw2 >> 12) & 0xF
                rd = (hw2 >> 8) & 0xF
                m_op2 = (hw2 >> 4) & 0xF
                rm = hw2 & 0xF
                if m_op1 == 0 and m_op2 == 0:  # MUL / MLA
                    prod = (self.r[rn] * self.r[rm]) & MASK32
                    self.r[rd] = prod if ra == 15 else ((prod + self.r[ra]) & MASK32)
                    self.r[15] = next_pc
                    return
                if m_op1 == 0 and m_op2 == 1:  # MLS
                    self.r[rd] = (self.r[ra] - self.r[rn] * self.r[rm]) & MASK32
                    self.r[15] = next_pc
                    return
                if m_op1 == 1 and (m_op2 & 0xC) == 0:  # SMLAxy / SMULxy
                    n_hi = (m_op2 >> 1) & 1
                    m_hi = m_op2 & 1
                    op_n = s16((self.r[rn] >> (16 if n_hi else 0)) & 0xFFFF)
                    op_m = s16((self.r[rm] >> (16 if m_hi else 0)) & 0xFFFF)
                    prod = op_n * op_m
                    self.r[rd] = (prod if ra == 15 else (prod + s32(self.r[ra]))) & MASK32
                    self.r[15] = next_pc
                    return

            # Long Multiply / Divide (1111 1011 1...)
            if (op2 & 0x78) == 0x38:
                m_op1 = (hw1 >> 4) & 7
                rn = hw1 & 0xF
                rdlo = (hw2 >> 12) & 0xF
                rdhi = (hw2 >> 8) & 0xF
                m_op2 = (hw2 >> 4) & 0xF
                rm = hw2 & 0xF
                if m_op1 == 0 and m_op2 == 0:  # SMULL
                    prod = s32(self.r[rn]) * s32(self.r[rm])
                    self.r[rdlo] = prod & MASK32
                    self.r[rdhi] = (prod >> 32) & MASK32
                    self.r[15] = next_pc
                    return
                if m_op1 == 2 and m_op2 == 0:  # UMULL
                    prod = self.r[rn] * self.r[rm]
                    self.r[rdlo] = prod & MASK32
                    self.r[rdhi] = (prod >> 32) & MASK32
                    self.r[15] = next_pc
                    return
                if m_op1 == 1 and m_op2 == 0xF:  # SDIV
                    denom = s32(self.r[rm])
                    self.r[rdhi] = 0 if denom == 0 else int(s32(self.r[rn]) / denom) & MASK32
                    self.r[15] = next_pc
                    return
                if m_op1 == 3 and m_op2 == 0xF:  # UDIV
                    denom = self.r[rm]
                    self.r[rdhi] = 0 if denom == 0 else (self.r[rn] // denom) & MASK32
                    self.r[15] = next_pc
                    return

        raise UnimplementedInstruction(pc, hw1, hw2)
