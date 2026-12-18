"""Offline inspection of the 2.01 lens-correction data and CP gates.

Reads the owner's own retail 2.01 files; ships no firmware bytes and never
opens USB. Usage:

    python lens-correction-research/scripts/inspect_lens_correction.py --cp cpapp-b.bin \
        [--oldamtcl OldAmtCL.bin] [--lensfile lensfile.bin] [--emulate]

--emulate needs `unicorn` and runs Sony's focal-length/distance code
converters used by the OldAmtCL lookup.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

CP_BASE = 0x108000
CP_SHA256 = 'f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428'

# Pinned retail 2.01 windows (address, hex). Each is described in the report.
PINS = {
    # [0x19f9970] > 3 && [0x19f996c] == 5 (LA-EA A-mount): gates every OldAmtCL lookup
    'amount_gate_a84c90': (0xa84c90, '49f6701049f66c120021c0f29f10c0f29f12006803284ff0'
                                     '0000c8bf01201268052a08bf012108407047'),
    # E-mount LIF 6B/9B selector: only body type, mount protocol and P[0x52]&0x60
    'lif_fullframe_gate_a981f4': (0xa981f4, '47f27810c0f21010006801281ad180b56f46f8f7d3fb20f0'
                                            '01000428bde8804010d143f6dc404ff4c041c0f2a0100068'
                                            '90f8520001ea00210020b1f5c04f08bf0120704700207047'),
    # tbb table: LIF curve type 0x02..0x18 -> 0x20-byte slot in the lens state
    'curve_slot_table_40455a': (0x40455a, '0c1a1d202326292c2f3235383b3e4144474a4d666f7881'),
    # native-E test (0xa84c50) before the LIF path; else falls to the A-mount path
    'native_e_branch_402f54': (0x402f54, '81f27cf6012840f0'),
    'amount_branch_4031de': (0x4031de, '81f257f5012841d1'),
    # job_EC_SetLensCorrectParam: r6 = job + 0x6f4, r5 = 0xa76422() (lens state + 0x6c)
    'ec_job_34d4ba': (0x34d4ba, '08f2f46628f3b0f7054600204ff48041'),
    # PID_SET_MANUAL_LENS_CORRECTION handler stores byte 0 at settings + 0xcc9
    'manual_handler_3581da': (0x3581da, '85f8c92c'),
    # OldAmtCL lookup: only the "II" magic is checked, no checksum
    'oldamtcl_magic_a8ff98': (0xa8ff98, '018844f6491291427dd1'),
}

SLOT_BASE = 0x1717510           # up to three banks of 0x520 bytes; lens ID at +0x422
CURVE_TYPES = {0x02: 'luminance shading', 0x03: 'exit-pupil-like curve (engine takes 0x4000/|v|)',
               0x15: 'distortion', 0x16: 'lateral CA red', 0x17: 'lateral CA blue',
               0x18: 'extended'}
MANUAL_FIELDS = ('manual_lens_correction_sw', 'color_shd_B_level', 'color_shd_mid_level',
                 'shd_level', 'shd_mid_level', 'chroma_aberr_R_level',
                 'chroma_aberr_B_level', 'distortion_level', 'distortion_mid_level')


def check_cp(cp):
    sha = hashlib.sha256(cp).hexdigest()
    pins = {}
    for name, (addr, expected) in PINS.items():
        raw = bytes.fromhex(expected)
        got = cp[addr - CP_BASE:addr - CP_BASE + len(raw)]
        pins[name] = got == raw
    table = cp[0x40455a - CP_BASE:0x40455a - CP_BASE + 23]
    slots = {}
    for index, byte in enumerate(table):
        target = 0x40455a + 2 * byte
        lo, hi = struct.unpack_from('<HH', cp, target - CP_BASE)
        # add.w r0, r4, #const (T3): decode ThumbExpandImm
        imm12 = ((lo >> 10) & 1) << 11 | ((hi >> 12) & 7) << 8 | (hi & 0xff)
        if imm12 >> 10:
            value, rotate = 0x80 | (imm12 & 0x7f), imm12 >> 7
            imm = ((value >> rotate) | (value << (32 - rotate))) & 0xffffffff
        else:
            imm = imm12 & 0xff  # the dispatcher only uses rotated constants
        slots['0x%02x' % (index + 2)] = '0x%x' % imm
    return dict(sha256=sha, retail_201=sha == CP_SHA256, pins=pins,
                lif_type_to_slot_offset=slots)


def parse_oldamtcl(raw):
    magic, version, count, field = struct.unpack_from('<4H', raw, 0)
    if magic != 0x4949:
        raise ValueError('OldAmtCL magic is not "II"')
    lenses = []
    for index in range(count):
        lens_id, flags, offset = struct.unpack_from('<HHI', raw, 8 + 8 * index)
        tables = []
        for bit in range(5):
            if not flags & (1 << bit):
                continue
            at = offset + 0x40 * len(tables)
            sub = raw[at:at + 0x40]
            bpe = sub[4]
            (n_ap,), (n_zoom,), (n_dist,) = (struct.unpack_from('<H', sub, at_)
                                             for at_ in (6, 0x18, 0x2a))
            tables.append(dict(sub_type=struct.unpack_from('<H', sub, 2)[0], bytes_per_point=bpe,
                               apertures=list(sub[8:8 + n_ap]), zoom_codes=list(sub[0x1a:0x1a + n_zoom]),
                               distance_codes=list(sub[0x2c:0x2c + n_dist]),
                               data_offset=struct.unpack_from('<I', sub, 0x3c)[0]))
        lenses.append(dict(lens_id='0x%04x' % lens_id, flags='0x%x' % flags, tables=tables))
    return dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest(), version='0x%x' % version,
                header_field='0x%x' % field, lenses=lenses)


def parse_lensfile(raw):
    count = struct.unpack_from('<I', raw, 0)[0]
    names = [raw[4 + 16 * i:20 + 16 * i].split(b'\0')[0].decode('ascii') for i in range(count)]
    sizes = struct.unpack_from('<%dI' % count, raw, 4 + 16 * count)
    offsets = struct.unpack_from('<%dI' % count, raw, 4 + 20 * count)
    entries = [dict(name=n, size=s, offset=o, magic=raw[o:o + 2].decode('latin1'))
               for n, s, o in zip(names, sizes, offsets)]
    return dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest(), entries=entries)


def emulate_codes(cp):
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    cpu.mem_map(0, (CP_BASE + len(cp) + 0xfffff) & ~0xfffff)
    cpu.mem_write(CP_BASE, cp)
    cpu.mem_map(0x70000000, 0x100000)

    def call(function, value):
        cpu.reg_write(UC_ARM_REG_SP, 0x700f0000)
        cpu.reg_write(UC_ARM_REG_LR, 0x70000001)
        cpu.reg_write(UC_ARM_REG_R0, value)
        cpu.emu_start(function | 1, 0x70000000, count=20000)
        return cpu.reg_read(UC_ARM_REG_R0)
    return dict(focal_mm_to_zoom_code={f: call(0xa4e554, f) for f in (16, 24, 35, 50, 85, 105, 200)},
                distance_raw_to_code={d: call(0xa4e53e, d) for d in (0x80, 0x100, 0x200, 0x400)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--cp', type=Path, required=True)
    parser.add_argument('--oldamtcl', type=Path)
    parser.add_argument('--lensfile', type=Path)
    parser.add_argument('--emulate', action='store_true')
    args = parser.parse_args(argv)
    cp = args.cp.read_bytes()
    report = dict(schema='a7c2-lens-correction-inspection/1', camera_io=False, cp=check_cp(cp),
                  curve_types={'0x%02x' % k: v for k, v in CURVE_TYPES.items()},
                  manual_fields={'0x%x' % (0xcc9 + i): n for i, n in enumerate(MANUAL_FIELDS)},
                  lens_state='0x%x' % SLOT_BASE)
    if args.oldamtcl:
        report['oldamtcl'] = parse_oldamtcl(args.oldamtcl.read_bytes())
    if args.lensfile:
        report['lensfile'] = parse_lensfile(args.lensfile.read_bytes())
    if args.emulate:
        report['emulation'] = emulate_codes(cp)
    json.dump(report, sys.stdout, indent=1)
    print()
    return 0 if all(report['cp']['pins'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
