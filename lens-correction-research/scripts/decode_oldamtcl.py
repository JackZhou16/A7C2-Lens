"""Decode OldAmtCL.bin grid points with Sony's own CP curve decoders.

Runs 0xa864f2 (6-byte records) and 0xa8656c (8-byte records) from the
owner's retail 2.01 cpapp-b.bin in Unicorn. Offline only; ships no bytes.

    python lens-correction-research/scripts/decode_oldamtcl.py --cp cpapp-b.bin --oldamtcl OldAmtCL.bin \
        [--lens 0x3f] [--all-points]
"""
import argparse
import json
import struct
import sys
from pathlib import Path

CP_BASE = 0x108000
OUT, SENTINEL, STACK = 0x70080000, 0x70000000, 0x700f0000
# OldAmtCL sub_type -> CP curve type(s); CA holds an R plane then a B plane.
TYPES = {0x01: (0x02,), 0x02: (0x16, 0x17), 0x04: (0x15,), 0x08: (0x03,), 0x10: (0x18,)}


class Decoder:
    def __init__(self, cp):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
        from unicorn import arm_const as a
        self.a = a
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.cpu.mem_map(0, (CP_BASE + len(cp) + 0xfffff) & ~0xfffff)
        self.cpu.mem_write(CP_BASE, cp)
        self.cpu.mem_map(0x70000000, 0x100000)

    def _call(self, function, regs, stack):
        a, cpu = self.a, self.cpu
        cpu.mem_write(OUT, bytes(64))
        cpu.mem_write(STACK, struct.pack('<%dI' % len(stack), *stack))
        cpu.reg_write(a.UC_ARM_REG_SP, STACK)
        cpu.reg_write(a.UC_ARM_REG_LR, SENTINEL | 1)
        for reg, value in zip((a.UC_ARM_REG_R0, a.UC_ARM_REG_R1, a.UC_ARM_REG_R2, a.UC_ARM_REG_R3), regs):
            cpu.reg_write(reg, value)
        cpu.emu_start(function | 1, SENTINEL, count=100000)
        return list(struct.unpack('<16h', cpu.mem_read(OUT, 32)))

    def decode(self, curve_type, record):
        if len(record) == 6:   # 0xa8fb04: r2,r3 = rec[0..1]; stack = rec[2..5]
            return self._call(0xa864f2, (OUT, curve_type, record[0], record[1]), record[2:6])
        if len(record) == 8:   # 0xa8fb62: r2,r3 = rec[2..3]; stack = rec[4..7], rec[0], rec[1]
            return self._call(0xa8656c, (OUT, curve_type, record[2], record[3]),
                              (*record[4:8], record[0], record[1]))
        raise ValueError('unsupported record size %d' % len(record))


def subtables(raw, offset, flags):
    for index in range(bin(flags & 0x1f).count('1')):
        sub = raw[offset + 0x40 * index:offset + 0x40 * (index + 1)]
        sub_type = struct.unpack_from('<H', sub, 2)[0]
        if sub_type not in TYPES:
            return
        n_ap, n_zoom, n_dist = (struct.unpack_from('<H', sub, at)[0] for at in (6, 0x18, 0x2a))
        yield dict(sub_type=sub_type, bpe=sub[4], n_ap=n_ap, n_zoom=n_zoom, n_dist=n_dist,
                   apertures=list(sub[8:8 + n_ap]), zoom_codes=list(sub[0x1a:0x1a + n_zoom]),
                   distance_codes=list(sub[0x2c:0x2c + n_dist]),
                   data=struct.unpack_from('<I', sub, 0x3c)[0])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--cp', type=Path, required=True)
    parser.add_argument('--oldamtcl', type=Path, required=True)
    parser.add_argument('--lens', type=lambda v: int(v, 0))
    parser.add_argument('--all-points', action='store_true', help='every grid point, not only corners')
    args = parser.parse_args(argv)
    decoder = Decoder(args.cp.read_bytes())
    raw = args.oldamtcl.read_bytes()
    count = struct.unpack_from('<H', raw, 4)[0]
    report = []
    for index in range(count):
        lens_id, flags, offset = struct.unpack_from('<HHI', raw, 8 + 8 * index)
        if args.lens is not None and lens_id != args.lens:
            continue
        entry = dict(lens_id='0x%04x' % lens_id, flags='0x%x' % flags, tables=[])
        for sub in subtables(raw, offset, flags):
            points = []
            grid = sub['n_ap'] * sub['n_zoom'] * sub['n_dist']
            for plane, curve_type in enumerate(TYPES[sub['sub_type']]):
                for iz in range(sub['n_zoom']):
                    for ia in range(sub['n_ap']):
                        for idist in range(sub['n_dist']):
                            corner = iz in (0, sub['n_zoom'] - 1) and ia in (0, sub['n_ap'] - 1) and idist == 0
                            if not (args.all_points or corner):
                                continue
                            at = sub['data'] + (plane * grid + (iz * sub['n_ap'] + ia) * sub['n_dist'] + idist) * sub['bpe']
                            points.append(dict(type='0x%02x' % curve_type, zoom=iz, aperture=ia, distance=idist,
                                               curve=decoder.decode(curve_type, raw[at:at + sub['bpe']])))
            entry['tables'].append(dict(sub, points=points))
        report.append(entry)
    json.dump(report, sys.stdout, indent=1)
    print()


if __name__ == '__main__':
    raise SystemExit(main())
