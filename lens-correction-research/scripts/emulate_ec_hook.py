"""Check the still-capture lens-correction hook site (option 2) in Unicorn.

Runs Sony's job_EC_SetLensCorrectParam (0x34d4a0) from the owner's retail 2.01
cpapp-b.bin on synthetic lens state, once natively and once with a simulated
call at 0x34d520 (`addw r0, r8, #0x5ea`, after the 16-point copy loop). The
simulated hook adds fixed deltas to lateral CA R/B and shifts the type-0x03
source before Sony's reciprocal. Offline only; nothing is patched or written.

    python lens-correction-research/scripts/emulate_ec_hook.py --cp cpapp-b.bin
"""
import argparse
import random
import struct
import sys
from pathlib import Path

CP_BASE = 0x108000
STATE, JOB, SENTINEL, STACK = 0x1717510, 0x70010000, 0x70000000, 0x700f0000
HOOK_SITE = 0x34d520
STUBS = (0x627a2c, 0xa8fcb0)  # log formatter; OldAmtCL single-shot update (not used by E-mount)
# job offset -> lens-state offset for straight 16-point copies (verified below)
COPIES = {0x64c: 0xce, 0x66c: 0xae, 0x68c: 0x394, 0x6ac: 0x3b4, 0x6cc: 0x3d4, 0x6f4: 0x3fc}
RECIPROCAL = (0x62c, 0x154)   # job +0x62c = round(0x4000 / |state +0x154|)
CA_DELTA = {0x6ac: 100, 0x6cc: -50}
PUPIL_SHIFT = 10


def reciprocal(value):
    value = abs(value)
    return ((0x4000 + (value >> 1)) // value) & 0xffff if value else 0


def run(cp, state, hook=None):
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn import arm_const as a
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    top = (CP_BASE + len(cp) + 0xfffff) & ~0xfffff
    cpu.mem_map(0, top)
    cpu.mem_write(CP_BASE, cp)
    cpu.mem_map(top, 0x1c00000 - top)
    cpu.mem_map(0x70000000, 0x100000)
    cpu.mem_write(0x19f9250, struct.pack('<I', 0x1900000))   # bank-mode pointer
    cpu.mem_write(0x1900000, struct.pack('<I', 0))           # mode != 2: single bank at STATE
    cpu.mem_write(STATE, state)
    seen = []

    def code(uc, address, size, user):
        if address in STUBS:
            uc.reg_write(a.UC_ARM_REG_PC, uc.reg_read(a.UC_ARM_REG_LR))
        elif address == HOOK_SITE and hook:
            seen.append((uc.reg_read(a.UC_ARM_REG_R5), uc.reg_read(a.UC_ARM_REG_R8)))
            hook(uc, a)
    cpu.hook_add(UC_HOOK_CODE, code)
    cpu.reg_write(a.UC_ARM_REG_SP, STACK)
    cpu.reg_write(a.UC_ARM_REG_LR, SENTINEL | 1)
    cpu.reg_write(a.UC_ARM_REG_R0, JOB)
    cpu.emu_start(0x34d4a0 | 1, SENTINEL, count=200000)
    return bytes(cpu.mem_read(JOB, 0x800)), seen


def simulated_hook(uc, a):
    current, job = uc.reg_read(a.UC_ARM_REG_R5), uc.reg_read(a.UC_ARM_REG_R8)
    for i in range(16):
        for offset, delta in CA_DELTA.items():
            at = job + offset + 2 * i
            value = struct.unpack('<h', uc.mem_read(at, 2))[0] + delta
            uc.mem_write(at, struct.pack('<h', max(-32768, min(32767, value))))
        source = struct.unpack('<h', uc.mem_read(current + 0xe8 + 2 * i, 2))[0]
        shifted = source - PUPIL_SHIFT if source < 0 else source + PUPIL_SHIFT
        uc.mem_write(job + RECIPROCAL[0] + 2 * i, struct.pack('<H', reciprocal(shifted)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--cp', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args(argv)
    cp = args.cp.read_bytes()
    rnd = random.Random(args.seed)
    state = bytes(rnd.getrandbits(8) for _ in range(0x520))
    s16 = lambda off, i: struct.unpack_from('<h', state, off + 2 * i)[0]
    j16 = lambda buf, off, i: struct.unpack_from('<h', buf, off + 2 * i)[0]
    native, _ = run(cp, state)
    mapping = native[0x5ea:0x62c] == state[0x6c:0xae] and all(
        (j16(native, RECIPROCAL[0], i) & 0xffff) == reciprocal(s16(RECIPROCAL[1], i))
        and all(j16(native, job, i) == s16(src, i) for job, src in COPIES.items())
        for i in range(16))
    hooked, seen = run(cp, state, simulated_hook)
    changed = [i for i in range(0x800) if hooked[i] != native[i]]
    fields = all(0x62c <= i < 0x64c or 0x6ac <= i < 0x6ec for i in changed)
    kept = all(j16(hooked, 0x6ac, i) == max(-32768, min(32767, j16(native, 0x6ac, i) + 100)) for i in range(16))
    result = dict(native_mapping=mapping, hook_calls=len(seen),
                  r5_is_state_plus_6c=bool(seen) and seen[0][0] == STATE + 0x6c,
                  r8_is_job=bool(seen) and seen[0][1] == JOB,
                  changed_bytes=len(changed), changes_only_in_type3_and_ca=fields,
                  ca_delta_survives_job=kept)
    print(result)
    return 0 if all(v for k, v in result.items() if k != 'changed_bytes') and len(seen) == 1 else 1


if __name__ == '__main__':
    raise SystemExit(main())
