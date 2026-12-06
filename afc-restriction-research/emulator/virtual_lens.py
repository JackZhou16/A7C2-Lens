#!/usr/bin/env python3
"""Stateful Virtual E-Mount Lens & LIF Bus Simulator for Sony ILCE-7CM2 2.01 AF-C Research.

Implements authentic LIF wire packet framing (0xf0, LE16 len, flags, opaque, payload,
LE16 checksum, 0x55), lens initialization payloads (cmd 0x01/0x07/0x08/0x09/0x3d),
DividedInfo capability bitmaps, VSync cmd 0x05/0x06 telemetry, cmd 0x28/0x35 EC packets,
and stateful virtual focus/iris mechanics with fault injection (checksum errors, timeouts,
unsupported-capability Group F lenses).
"""
from __future__ import annotations

import copy
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Authentic LIF Wire Framing (verified from a7c2-qemu/report/lif-runtime-input-contract)
# Frame: [0xF0, LE16(len), flags, opaque, payload..., LE16(sum), 0x55]
# ---------------------------------------------------------------------------
def lif_checksum(body: bytes) -> int:
    return sum(body) & 0xFFFF


def encode_lif_frame(payload: bytes, flags: int = 0x00, opaque: int = 0x00) -> bytes:
    """Encode an authentic LIF wire frame with 0xF0 start, LE16 length, LE16 checksum, 0x55 end."""
    inner = bytes([flags & 0xFF, opaque & 0xFF]) + payload
    length = len(inner)
    header = bytes([0xF0]) + struct.pack("<H", length) + inner
    csum = lif_checksum(header[1:])
    return header + struct.pack("<H", csum) + bytes([0x55])


def decode_lif_frame(frame: bytes) -> Tuple[bool, Optional[bytes], str]:
    """Validate and decode a LIF wire frame. Returns (ok, payload, reason)."""
    if len(frame) < 8:
        return False, None, "frame_too_short"
    if frame[0] != 0xF0 or frame[-1] != 0x55:
        return False, None, "bad_framing_delimiters"
    length = struct.unpack_from("<H", frame, 1)[0]
    if len(frame) != 1 + 2 + length + 2 + 1:
        return False, None, f"length_mismatch(hdr={length}, actual={len(frame)-6})"
    expected = struct.unpack_from("<H", frame, 3 + length)[0]
    actual = lif_checksum(frame[1 : 3 + length])
    if expected != actual:
        return False, None, f"checksum_mismatch(expected=0x{expected:04x}, actual=0x{actual:04x})"
    payload = frame[5 : 3 + length]
    return True, payload, "ok"


# ---------------------------------------------------------------------------
# Exact cmd 0x05 & cmd 0x06 VSync Schema Tables (cpapp-b.bin 0x1206dfd / 0x1206e7f)
# ---------------------------------------------------------------------------
CMD05_FIELD_LENS: Dict[int, int] = {
    0x00: 8,  0x01: 1,  0x02: 8,  0x03: 3,  0x04: 10, 0x05: 28, 0x06: 2,  0x07: 6,
    0x08: 1,  0x09: 2,  0x0A: 8,  0x0B: 6,  0x0C: 6,  0x0D: 6,  0x0E: 1,  0x0F: 6,
    0x10: 3,  0x11: 3,  0x12: 4,  0x13: 4,  0x14: 4,  0x15: 8,  0x16: 36, 0x17: 40,
    0x18: 8,  0x19: 4,  0x1A: 6,  0x1B: 3,
}

CMD06_FIELD_LENS: Dict[int, int] = {
    0x40: 2,  0x41: 11, 0x42: 9,  0x43: 4,  0x44: 6,  0x45: 7,
    0x46: 45, 0x47: 4,  0x48: 8,  0x49: 8,  0x4A: 24,
}


def build_cmd01_bitmap(supported_cmds: List[int]) -> bytes:
    """Build 13-byte cmd 0x01 bitmap (bit (cmd-1) -> byte (cmd-1)>>3, mask 1<<((cmd-1)&7))."""
    bm = bytearray(13)
    for cmd in supported_cmds:
        if 1 <= cmd <= 0x63:
            idx = cmd - 1
            bm[idx >> 3] |= 1 << (idx & 7)
    return bytes(bm)


@dataclass
class LensProfile:
    """Declarative E-Mount lens identity + capabilities + mechanics parameters."""
    name: str
    lens_model_id: int
    mount_type: int = 5                # 5 = Native E-mount (0xa909b0)
    protocol_version: int = 5          # 5 = Modern E-mount protocol (0xa9092e)
    supported_cmds: List[int] = field(default_factory=list)
    divided_info_types: List[int] = field(default_factory=list)
    # cmd 0x3d capability bytes P[0x15a..0x178] (offset 0x21..0x3f within cmd 0x3d response)
    p15a: int = 0x01                   # base cap
    p15b: int = 0x9D                   # bits 7(0x13/19pt), 4(0x12), 3:2(0x0c01 preserved), 0
    p15c: int = 0xA0                   # bit 7 (HighSpeedIris 0x1639), bit 5 (field 0x14 / zoom dir 0x0127)
    p15d: int = 0xB0                   # bit 7 (19pt dist), bit 5 (field 0x4a), bit 4 (field 0x49)
    p15e: int = 0x00
    p15f: int = 0x80                   # bit 7 (HighSpeedIris alt)
    p160: int = 0x80                   # bit 7 (16-bit full 0xFFFF focus range vs 0x7FFF clamp!)
    p161: int = 0x60                   # bit 6 (field 0x18), bit 5 (cmd 0x0a mode)
    p162: int = 0x03                   # bit 0 (cmd 0x43 ext param), bit 1 (PosCycle ext mode)
    p176_max_freq_raw: int = 0x01E0    # P[0x176..0x177] LE16 max lens drive frequency raw
    # cmd 0x08 P[0x44..0x10d] mechanics/capabilities
    p51_cap: int = 0x7F                # P[0x51] = cmd8[0x0d], bit 5 (0x20) enables cmd 0x06 field 0x47
    p52_cap: int = 0x7F                # P[0x52] = cmd8[0x0e]
    p53_cap: int = 0x0F                # P[0x53] = cmd8[0x0f]
    cmd08_focus_timing_tag: bytes = b"\x22\x11\x33\x44\x55\x66\x77\x88"  # placed at cmd8[0x20..0x27]
    # Motor / optical parameters
    focus_near_limit: int = 0x0100
    focus_far_limit: int = 0xD000      # > 0x7FFF to expose P[0x160] bit 7 clamping!
    focus_sensitivity: int = 0x0200    # cmd 0x06 field 0x42 u16[0..1]
    initial_focus_pos: int = 0x4000
    initial_iris_code: int = 0x0028
    # Fault injection knobs (for abnormal response / timeout tests)
    inject_bad_checksum: bool = False
    inject_timeout: bool = False
    inject_nack_status: int = 0


# Full modern command set (0x01..0x63 excluding 0x4d which normal_mask blocks)
MODERN_ALL_CMDS = [c for c in range(1, 0x64) if c != 0x4D]
LEGACY_BASE_CMDS = list(range(1, 0x41)) + [0x4B, 0x4C]


def make_sony_gm_profile() -> LensProfile:
    """Group A: Genuine Sony FE GM lens (LensModelID = 0x813c, full modern AF-C stack)."""
    return LensProfile(
        name="Sony_FE_GM_0x813c",
        lens_model_id=0x813C,
        supported_cmds=list(MODERN_ALL_CMDS),
        divided_info_types=[0x00, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10],
        cmd08_focus_timing_tag=b"\x30\x12\x40\x18\x50\x20\x60\x28",
    )


def make_sigma_modern_profile() -> LensProfile:
    """Group B: Modern Sigma Art/DG DN lens (LensModelID = 0xC001, advertises full modern AF-C stack)."""
    return LensProfile(
        name="Sigma_DG_DN_0xC001",
        lens_model_id=0xC001,
        supported_cmds=list(MODERN_ALL_CMDS),
        divided_info_types=[0x00, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10],
        cmd08_focus_timing_tag=b"\x34\x14\x44\x1A\x54\x22\x64\x2A",
    )


def make_legacy_3p_unsupported_profile() -> LensProfile:
    """Group F: Legacy/basic third-party lens (0xC002) that DOES NOT support extended cmds/telemetry."""
    return LensProfile(
        name="Legacy_3P_Unsupported_0xC002",
        lens_model_id=0xC002,
        protocol_version=2,
        supported_cmds=list(LEGACY_BASE_CMDS),
        divided_info_types=[0x00],
        p15a=0x01,
        p15b=0x0C,
        p15c=0x00,
        p15d=0x00,
        p15e=0x00,
        p15f=0x00,
        p160=0x00,          # 15-bit focus range only!
        p161=0x00,
        p162=0x00,
        p176_max_freq_raw=0x0000,
        p51_cap=0x56,       # bit 5 = 0 (no field 0x47)
        p52_cap=0x7D,
        p53_cap=0x07,
        focus_far_limit=0x7000,
        cmd08_focus_timing_tag=b"\x16\x00\x00\x00\x00\x00\x00\x00",
    )


def make_sony_poscycle_whitelist_profile() -> LensProfile:
    """Sony lens inside 0xa5f664 6-ID PosCycle interval=1 whitelist (0x8130)."""
    p = make_sony_gm_profile()
    p.name = "Sony_PosCycleWL_0x8130"
    p.lens_model_id = 0x8130
    return p


class VirtualLens:
    """Stateful virtual lens responding on a simulated LIF UART bus."""

    def __init__(self, profile: LensProfile):
        self.profile = copy.deepcopy(profile)
        self.attached: bool = True
        self.focus_pos: int = profile.initial_focus_pos
        self.target_pos: int = profile.initial_focus_pos
        self.velocity: int = 0
        self.motor_state: int = 0        # 0=idle, 1=moving, 2=arrived, 3=limit/error
        self.last_seq_2bit: int = 0
        self.iris_code: int = profile.initial_iris_code
        self.pos_cycle_cfg: Optional[Tuple[int, int]] = None
        self.drive_freq_hz_raw: Optional[int] = None
        self.cmd0a_bitmap: bytes = bytes(16)
        # Bus log: list of dicts recording every TX/RX transaction + virtual tick
        self.bus_log: List[Dict[str, object]] = []
        self.virtual_tick: int = 0       # 1 VSync = 16 virtual sub-ticks (NOT real ms!)
        self.vsync_count: int = 0
        self.sub_vsync_reports: int = 0
        self.error_events: List[str] = []

    def detach(self) -> None:
        self.attached = False
        self.motor_state = 0
        self.velocity = 0

    def attach(self) -> None:
        self.attached = True

    def build_cmd01_payload(self) -> bytes:
        return build_cmd01_bitmap(self.profile.supported_cmds)

    def build_cmd07_payload(self) -> bytes:
        """64-byte cmd 0x07 response; LensModelID at offset +0x0a..+0x0b (copied to P[0x2b..0x2c])."""
        buf = bytearray(0x40)
        buf[0x00] = 0x07
        struct.pack_into("<H", buf, 0x0A, self.profile.lens_model_id)
        buf[0x15] = 0x55  # markers cleaned by 0xa99036 when Z==1
        buf[0x16] = 0xAA
        return bytes(buf)

    def build_cmd08_payload(self) -> bytes:
        """204-byte cmd 0x08 response copied to P[0x44..0x10f]."""
        buf = bytearray(0xCC)
        buf[0x00] = 0x08
        buf[0x05] = 0x11
        buf[0x06] = 0x22
        buf[0x07] = 0x33
        buf[0x09] = 0x02  # P[0x4d]
        buf[0x0A] = 0x02  # P[0x4e]
        buf[0x0D] = self.profile.p51_cap  # P[0x51] (bit 5 -> field 0x47!)
        buf[0x0E] = self.profile.p52_cap  # P[0x52]
        buf[0x0F] = self.profile.p53_cap  # P[0x53]
        buf[0x10] = 0xFF  # P[0x54]
        buf[0x17] = 0x77  # P[0x5b]
        buf[0x18:0x1C] = struct.pack("<I", 0x00010203)  # P[0x5c..0x5f] (Breathing/optics id)
        buf[0x20 : 0x20 + len(self.profile.cmd08_focus_timing_tag)] = self.profile.cmd08_focus_timing_tag
        # Fill distinct non-zero pattern across 0x28..0xc9 so sanitization overwrites are 100% measurable
        for i in range(0x28, 0xCA):
            buf[i] = ((i * 7) ^ 0xA5) & 0xFF
        return bytes(buf)

    def build_cmd09_payload(self) -> bytes:
        """16-byte cmd 0x09 response."""
        buf = bytearray(0x10)
        buf[0] = 0x09
        for i in range(1, 0x10):
            buf[i] = 0xFF
        return bytes(buf)

    def build_cmd3d_payload(self) -> bytes:
        """64-byte cmd 0x3d response copied to P[0x139..0x178].
        buf[0x01..0x20] -> P[0x13a..0x159] (256-bit DividedInfo bitmap)
        buf[0x21..0x3f] -> P[0x15a..0x178] (extended capability bytes)
        """
        buf = bytearray(0x40)
        buf[0x00] = 0x3D
        for tid in self.profile.divided_info_types:
            if 0 <= tid <= 255:
                buf[1 + (tid >> 3)] |= 1 << (tid & 7)
        buf[0x21] = self.profile.p15a
        buf[0x22] = self.profile.p15b
        buf[0x23] = self.profile.p15c
        buf[0x24] = self.profile.p15d
        buf[0x25] = self.profile.p15e
        buf[0x26] = self.profile.p15f
        buf[0x27] = self.profile.p160
        buf[0x28] = self.profile.p161
        buf[0x29] = self.profile.p162
        # P[0x163..0x16a] (buf[0x2a..0x31]) capability bitmap
        for i in range(0x2A, 0x32):
            buf[i] = 0xFF if self.profile.p162 else 0x00
        buf[0x32] = 0xFF if self.profile.p162 else 0x00  # P[0x16b]
        struct.pack_into("<H", buf, 0x3D, self.profile.p176_max_freq_raw)  # P[0x176..0x177]
        return bytes(buf)

    def build_cmd28_payload(self) -> bytes:
        """36-byte cmd 0x28 LENS_EC packet."""
        buf = bytearray(0x24)
        buf[0x00] = 0x28
        buf[0x09] = 0xFA  # bit 0=0, bits 7:3 set -> 0xa993ca strips to (0xFA & 6) | 1 = 0x03!
        struct.pack_into("<H", buf, 0x0A, self.iris_code)
        for i in range(0x18, 0x21):
            buf[i] = 0x40 + (i - 0x18)
        buf[0x23] = 0x5A
        return bytes(buf)

    def build_cmd35_payload(self) -> bytes:
        """40-byte cmd 0x35 LENS_EC packet."""
        buf = bytearray(0x28)
        buf[0x00] = 0x35
        buf[0x09] = 0xFC  # bit 0=0, bits 7:3 set -> 0xa993f4 strips to (0xFC & 6) | 1 = 0x05!
        struct.pack_into("<H", buf, 0x0A, self.iris_code)
        buf[0x24:0x28] = bytes([0xA1, 0xB2, 0xC3, 0xD4])
        return bytes(buf)

    def build_vsync_cmd05_fields(self, requested_bitmap_8b: bytes) -> Dict[int, bytearray]:
        """Generate cmd 0x05 fields matching the bitmap requested in cmd 0x0a[1..8]."""
        fields: Dict[int, bytearray] = {}
        for fid, flen in CMD05_FIELD_LENS.items():
            if requested_bitmap_8b[fid >> 3] & (1 << (fid & 7)):
                data = bytearray(flen)
                if fid == 0x00:
                    struct.pack_into("<HHHH", data, 0, 0x1010, 0x2020, 0x3030, 0x4040)
                elif fid == 0x03:
                    data[:] = bytes([0x11, 0x22, 0xFF])
                elif fid == 0x04:
                    struct.pack_into("<HBBHHH", data, 0, self.focus_pos, 0xFF, 0x01, 0x0800, 0x0900, 0x0A00)
                elif fid == 0x05:
                    for i in range(flen):
                        data[i] = (0x30 + i) & 0xFF
                elif fid == 0x07:
                    data[:] = bytes([0x12, 0x34, 0xFF, 0xFF, 0xFF, 0x56])
                elif fid == 0x08:
                    data[0] = 0xFF  # sanitizer masks &= 0x33
                elif fid == 0x09:
                    data[:] = bytes([0xBE, 0xEF])  # sanitizer zeroes!
                elif fid == 0x12:
                    # 4B field gated by 0xa92002 -> ring[+0x5a..0x5d] -> [0x19f2ecc + 0x4c/0x4e]
                    struct.pack_into("<HH", data, 0, 0x1234, 0x5678)
                elif fid == 0x13:
                    struct.pack_into("<HH", data, 0, 0x1919, 0x2929)
                elif fid == 0x14:
                    struct.pack_into("<HH", data, 0, 0x1414, 0x2424)
                elif fid == 0x18:
                    data[:] = bytes([0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88])
                else:
                    for i in range(flen):
                        data[i] = ((fid << 4) | (i & 0xF)) & 0xFF
                fields[fid] = data
        return fields

    def build_vsync_cmd06_fields(self, requested_bitmap_8b: bytes) -> Dict[int, bytearray]:
        """Generate cmd 0x06 fields (0x40..0x4a) matching cmd 0x0a[9..16]."""
        fields: Dict[int, bytearray] = {}
        for fid, flen in CMD06_FIELD_LENS.items():
            bit_idx = fid - 0x40
            if requested_bitmap_8b[bit_idx >> 3] & (1 << (bit_idx & 7)):
                data = bytearray(flen)
                if fid == 0x40:
                    struct.pack_into("<H", data, 0, 0xFFFF)  # sanitizer masks &= 0x067f
                elif fid == 0x41:
                    # [0..1]=CurrentFcPos, [2..3]=SecondaryPos(zeroed by Z=1!), [4]=flags+seq(bits6:5 zeroed by Z=1!),
                    # [5..6]=NearLimit, [7..8]=FarLimit, [9..10]=RefScale
                    struct.pack_into("<H", data, 0, self.focus_pos)
                    struct.pack_into("<H", data, 2, (self.focus_pos ^ 0x0055) & 0xFFFF)
                    data[4] = 0x10 | ((self.last_seq_2bit & 3) << 5) | 0x81
                    struct.pack_into("<H", data, 5, self.profile.focus_near_limit)
                    struct.pack_into("<H", data, 7, self.profile.focus_far_limit)
                    struct.pack_into("<H", data, 9, 0x1000)
                elif fid == 0x42:
                    # [0..1]=FocusSensitivity, [2]=mode, [3..6]=ext(zeroed by Z=1!), [7..8]=param
                    struct.pack_into("<H", data, 0, self.profile.focus_sensitivity)
                    data[2] = 0x05
                    data[3:7] = bytes([0xAA, 0xBB, 0xCC, 0xDD])
                    struct.pack_into("<H", data, 7, 0x0400)
                elif fid == 0x43:
                    # [0]=ext(zeroed by Z=1!), [1..2]=aux, [3]=motor_state in bits[6:4] + flags
                    data[0] = 0x99
                    data[1] = 0x11
                    data[2] = 0x22
                    data[3] = ((self.motor_state & 7) << 4) | 0x8F  # sanitizer masks &= 0x73
                elif fid == 0x44:
                    data[:] = bytes([0x44, 0x45, 0x46, 0x47, 0x48, 0x49])  # all 6B zeroed by Z=1!
                elif fid == 0x45:
                    data[:] = bytes([0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57])
                elif fid == 0x47:
                    # Dynamic focus end-stop clamps (gated by P[0x51] bit 5!)
                    struct.pack_into("<HH", data, 0, self.profile.focus_near_limit + 0x20, self.profile.focus_far_limit - 0x20)
                elif fid == 0x48:
                    # 8B (4x u16) gated by 0xa92176 & support[0x5a]
                    struct.pack_into("<HHHH", data, 0, 0x4801, 0x4802, 0x4803, 0x4804)
                elif fid == 0x49:
                    # 8B (4x u16) gated by 0xa92176 & P[0x15d] bit 4
                    struct.pack_into("<HHHH", data, 0, 0x4901, 0x4902, 0x4903, 0x4904)
                elif fid == 0x4A:
                    for i in range(flen):
                        data[i] = (0xA0 + i) & 0xFF
                else:
                    for i in range(flen):
                        data[i] = (0x60 + i) & 0xFF
                fields[fid] = data
        return fields

    def receive_command(self, cmd_id: int, payload: bytes, transport: str) -> Tuple[bool, bytes]:
        """Process a LIF TX command from CP over authentic wire framing."""
        if not self.attached:
            self.error_events.append(f"cmd_0x{cmd_id:02x}_lens_detached")
            return False, b""

        wire_tx = encode_lif_frame(payload, flags=0x01 if transport == "async_0x406238" else 0x00)
        if self.profile.inject_bad_checksum:
            corrupted = bytearray(wire_tx)
            corrupted[-2] ^= 0xFF
            ok, _, reason = decode_lif_frame(bytes(corrupted))
            self.error_events.append(f"cmd_0x{cmd_id:02x}_{reason}")
            self.bus_log.append({
                "tick": self.virtual_tick, "cmd": cmd_id, "transport": transport,
                "tx_len": len(payload), "status": reason, "wire_hex": corrupted.hex(),
            })
            return False, b""

        if self.profile.inject_timeout:
            self.error_events.append(f"cmd_0x{cmd_id:02x}_rx_timeout")
            self.bus_log.append({
                "tick": self.virtual_tick, "cmd": cmd_id, "transport": transport,
                "tx_len": len(payload), "status": "timeout", "wire_hex": wire_tx.hex(),
            })
            return False, b""

        ok, decoded, reason = decode_lif_frame(wire_tx)
        assert ok and decoded == payload, f"Internal LIF frame error: {reason}"

        # Reject command if lens does not support it (emulates real lens NACK for unsupported cmd!)
        if cmd_id not in self.profile.supported_cmds and cmd_id != 0x01:
            self.error_events.append(f"cmd_0x{cmd_id:02x}_unsupported_nack")
            self.bus_log.append({
                "tick": self.virtual_tick, "cmd": cmd_id, "transport": transport,
                "tx_len": len(payload), "status": "unsupported_nack", "wire_hex": wire_tx.hex(),
            })
            return False, bytes([cmd_id, 0xFF])

        # Apply command semantics
        if cmd_id == 0x43 and len(payload) >= 12:  # Async BL:MOVE_FC
            target = struct.unpack_from("<H", payload, 2)[0]
            self.target_pos = max(self.profile.focus_near_limit, min(self.profile.focus_far_limit, target))
            self.motor_state = 1
            self.virtual_tick += 1  # Async sub-VSync dispatch = 1 virtual sub-tick
        elif cmd_id == 0x1D and len(payload) >= 4:  # Legacy Sync Focus Move
            target = struct.unpack_from("<H", payload, 2)[0]
            self.target_pos = max(self.profile.focus_near_limit, min(self.profile.focus_far_limit, target))
            self.motor_state = 1
            # Sync VSync queue waits until next VSync boundary (16 virtual sub-ticks)
            self.virtual_tick += 16
        elif cmd_id == 0x49 and len(payload) >= 4:  # AsyncBL_MoveFcVel2
            vel = struct.unpack_from("<H", payload, 2)[0]
            self.velocity = vel
            self.last_seq_2bit = payload[1] & 3
            self.motor_state = 1 if vel else 2
            self.virtual_tick += 1
        elif cmd_id == 0x3C and len(payload) >= 4:  # Legacy Sync MoveFcVel
            vel = struct.unpack_from("<H", payload, 2)[0]
            self.velocity = vel
            self.last_seq_2bit = payload[1] & 3
            self.motor_state = 1 if vel else 2
            self.virtual_tick += 16
        elif cmd_id == 0x41 and len(payload) >= 4:  # Send Pos Cycle
            self.pos_cycle_cfg = (payload[1], payload[2])
            self.virtual_tick += 1
        elif cmd_id == 0x5F and len(payload) >= 4:  # LENS_DRIVE_FREQUENCY_A
            self.drive_freq_hz_raw = struct.unpack_from("<H", payload, 2)[0]
            self.virtual_tick += 1
        elif cmd_id == 0x0A and len(payload) >= 17:
            self.cmd0a_bitmap = bytes(payload[1:17])
            self.virtual_tick += 1
        else:
            self.virtual_tick += 1

        self.bus_log.append({
            "tick": self.virtual_tick,
            "cmd": cmd_id,
            "transport": transport,
            "tx_len": len(payload),
            "tx_hex": payload.hex(),
            "status": "ok" if self.profile.inject_nack_status == 0 else f"nack_0x{self.profile.inject_nack_status:02x}",
        })
        if self.profile.inject_nack_status != 0:
            self.error_events.append(f"cmd_0x{cmd_id:02x}_nack_0x{self.profile.inject_nack_status:02x}")
            return False, bytes([cmd_id, self.profile.inject_nack_status])
        return True, bytes([cmd_id, 0x00, 0x00, 0x00])

    def step_motor(self, sub_steps: int = 1) -> None:
        """Advance virtual focus motor state towards target_pos or by velocity."""
        if not self.attached:
            return
        for _ in range(sub_steps):
            if self.motor_state == 1:
                if self.velocity > 0:
                    nxt = min(self.profile.focus_far_limit, self.focus_pos + self.velocity)
                    self.focus_pos = nxt
                    if nxt >= self.profile.focus_far_limit:
                        self.motor_state = 3
                else:
                    diff = self.target_pos - self.focus_pos
                    if abs(diff) <= 0x800:
                        self.focus_pos = self.target_pos
                        self.motor_state = 2  # arrived
                    else:
                        self.focus_pos += 0x800 if diff > 0 else -0x800
            if self.pos_cycle_cfg is not None:
                self.sub_vsync_reports += self.pos_cycle_cfg[0]
        self.vsync_count += 1
