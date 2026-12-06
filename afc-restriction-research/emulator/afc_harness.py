#!/usr/bin/env python3
"""End-to-end CP AF-C Binary Emulation Harness for Sony ILCE-7CM2 2.01 (cpapp-b.bin).

Drives REAL Thumb-2 machine code from unmodified or in-memory patched cpapp-b.bin through:
  Phase A: Mount & Init Handshake (Z-Flag 0xa98fe8, cmd 0x01 filter 0x404de0, init sanitizers
           0xa99036/0xa99082/0xa99352/0xa99392, DividedInfo 0x407a14, cmd 0x0a 0xa91e96)
  Phase B: AF-C Capability & AP/CP IPC Propagation (0xa98ace..0xa98ba4, 0xa5f664/a2,
           0xa4adee/e1a/e48, 0x404a6c cmd 0x5f, 0xa91d3c/0xa91da8 AP 0x2044)
  Phase C: Closed-Loop AF-C VSync & Focus Drive Cycles (cmd 0x05/0x06 sanitizers
           0xa9940e/0xa9951c, telemetry unpacker 0x136000..0x136640 -> [0x19f2ecc],
           EC packets 0xa86ca6/0xa86e30 [0xa86cea/0xa86e62], focus position drive
           0xa5d830 -> 0x3e9c20 [cmd 0x43] vs 0x3e9b9c [sync], velocity drive
           0xa5bd24 -> 0xa5c5f2 [cmd 0x49] vs 0xa5c5c8 [cmd 0x3c], completion 0xa5bda6,
           and AP 0x2004 AF_LOCKSTATE notification).

All target restriction gates execute as REAL Thumb-2 instructions from cpapp-b.bin.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from thumb2_emu import CP_DEFAULT_PATH, Thumb2Emulator
from virtual_lens import LensProfile, VirtualLens

# Real CP RAM / Struct Addresses (verified statically in cpapp-b.bin 2.01)
ADDR_P_PTR = 0x1A03CDC
ADDR_P_BUF = 0x20000000          # 1088-byte lens parameter struct P
ADDR_SUPPORT_TBL = 0x1719E40     # support[0..99] byte table
ADDR_CTX_BASE = 0x1211300        # ctx[0x17] override, ctx[0x20] AsyncBL/PosCycle enable
ADDR_Z_FLAG = 0x1B1AD1D          # Z-Flag RAM byte written by 0xa98fe8, read by 0xa9902a
ADDR_NORMAL_MASK_IDX = 0x1B1A7AE
ADDR_QUIRK_3LENS = 0x1B1A7B1
ADDR_ASYNC_PAUSE = 0x19F8CD4     # 0x19f8c34 + 0xa0 (0 = AsyncBL enabled)
ADDR_CMD0A_LIVE = 0x1B1AA12      # 16-byte live cmd 0x0a bitmap written by 0xa91e96
ADDR_TELEM_RING = 0x25E1D6C      # 32 x 0x94-byte telemetry ring
ADDR_LIVE_FC_STATE = 0x19F2ECC   # Live AF-C Focus State struct
ADDR_DRIVE_FREQ_IN = 0x1A03A1C   # Drive freq input struct (read by 0xa8dd84 / 0x404a6c)
ADDR_DRIVE_FREQ_VAL = 0x1AC0ECE  # u16 target drive freq read by 0xa8dfd0
ADDR_DRIVE_FREQ_CACHE = 0x1AC0F20
ADDR_EC_RING = 0x1AC09F6         # 28-byte EC ring written by 0xa86ca6 / 0xa86e30
ADDR_EC_CTX = 0x20020000
ADDR_VEL_CTX = 0x1104C30         # Focus velocity drive state object (0xa5bd24 / 0xa5bda6)
ADDR_STALL_LAST_POS = 0x19F2D84
ADDR_STALL_COUNT = 0x19F2D88
ADDR_RX_SEQ_ECHO = 0x1ABE920     # 2-bit seq echo byte at +1 (read by 0xa5be78)

# Four Phase-6 target Z-Flag call sites + branch instructions to watch
WATCH_PCS = [
    0xA86CEA, 0xA86CEE, 0xA86CF0,
    0xA86E62, 0xA86E66, 0xA86E68,
    0xA92002, 0xA9200A, 0xA9200C,
    0xA92176, 0xA9217A,
    0x404E26, 0x404E36,
    0x407A22,
]


@dataclass
class SessionConfig:
    """Controlled knobs for counterfactual experiments (change ONLY 1 variable per group!)."""
    override_ctx17: Optional[int] = None      # Group D: set ctx[0x17] (e.g., 2 = disable Z-flag)
    force_z_ram: Optional[int] = None         # Direct RAM override of [0x1b1ad1d] after 0xa98fe8
    patches: List[Tuple[int, bytes]] = field(default_factory=list)  # In-memory cpapp-b.bin patches
    af_mode: str = "AF-C"                     # AF-S / AF-C / DMF / MF
    target_focus_pos: int = 0xB800            # > 0x7FFF to verify P[0x160] bit 7 clamping!
    focus_velocity: int = 0x0400
    vsync_cycles: int = 4
    simulate_detach_reattach: bool = False
    verify_cp_sha: bool = False               # Tests verify SHA explicitly once; speed up batch runs


class AFCSessionHarness:
    """Executes real cpapp-b.bin Thumb-2 code against a stateful VirtualLens."""

    def __init__(
        self,
        profile: LensProfile,
        config: Optional[SessionConfig] = None,
        cp_bytes: Optional[bytes] = None,
    ):
        self.config = config or SessionConfig()
        self.lens = VirtualLens(profile)

        if cp_bytes is not None:
            raw = bytearray(cp_bytes)
            for off, data in self.config.patches:
                raw[off : off + len(data)] = data
            self.emu = Thumb2Emulator(bytes(raw))
        else:
            self.emu = Thumb2Emulator.from_cp_file(
                CP_DEFAULT_PATH,
                verify_sha=self.config.verify_cp_sha,
                patches=self.config.patches,
            )

        for pc in WATCH_PCS:
            self.emu.watch_pc(pc)

        # Current VSync cmd 0x05/0x06 RAM field map: field_id -> (ram_addr, length)
        self._rx_field_map: Dict[int, Tuple[int, int]] = {}
        self._rx_cmd_present: Dict[int, bool] = {}
        self._async_status_queue: List[int] = []
        self.ap_cp_ipc_log: List[Dict[str, Any]] = []
        self.drive_events: List[Dict[str, Any]] = []

        self._init_memory()
        self._install_hle_hooks()

    def _init_memory(self) -> None:
        e = self.emu
        e.write_u32(ADDR_P_PTR, ADDR_P_BUF)
        e.write_bytes(ADDR_P_BUF, bytes(1088))
        e.write_bytes(ADDR_SUPPORT_TBL, bytes(100))
        e.write_u8(ADDR_CTX_BASE + 0x17, 0 if self.config.override_ctx17 is None else self.config.override_ctx17)
        e.write_u8(ADDR_CTX_BASE + 0x20, 1)  # AsyncBL / PosCycle enabled in A7C II runtime
        e.write_u8(ADDR_NORMAL_MASK_IDX, 0)
        e.write_u8(ADDR_QUIRK_3LENS, 0)
        e.write_u8(ADDR_ASYNC_PAUSE, 0)
        # Drive frequency struct (0x1a03a1c): +8 = frame_rate (60), +0xa = divisor (4)
        e.write_u16(ADDR_DRIVE_FREQ_IN + 0x08, 60)
        e.write_u16(ADDR_DRIVE_FREQ_IN + 0x0A, 4)
        e.write_u16(ADDR_DRIVE_FREQ_CACHE, 0)
        # 0xa5f0f6 / 0x13660c auxiliary struct pointer at 0x110217c
        e.write_u32(0x110217C, 0x20030000)
        e.write_u8(0x2003009E, 0)

    def _install_hle_hooks(self) -> None:
        e = self.emu

        # --- Standard libc / runtime memory helpers ---
        def h_bzero(em: Thumb2Emulator) -> int:
            # Verified at 0xa9938c: r0 = dst, r1 = len
            dst, length = em.r[0], em.r[1]
            for i in range(length):
                em.write_u8(dst + i, 0)
            return dst

        def h_memcpy(em: Thumb2Emulator) -> int:
            dst, src, length = em.r[0], em.r[1], em.r[2]
            data = em.read_bytes(src, length)
            em.write_bytes(dst, data)
            return dst

        def h_noop_zero(em: Thumb2Emulator) -> int:
            return 0

        def h_noop_one(em: Thumb2Emulator) -> int:
            return 1

        e.add_hook(0x61ED00, h_bzero)
        e.add_hook(0x61E60C, h_memcpy)
        e.add_hook(0x6031B4, h_noop_zero)   # trace logger
        e.add_hook(0xA754D0, h_noop_zero)   # AF trace log
        e.add_hook(0xB4457A, h_noop_zero)   # printf/assert logger

        # --- Lens mount/protocol getters (read from VirtualLens profile) ---
        e.add_hook(0xA909B0, lambda em: self.lens.profile.mount_type)
        e.add_hook(0xA9092E, lambda em: self.lens.profile.protocol_version)
        e.add_hook(0xA9096C, h_noop_zero)   # 3-Sony-legacy quirk flag
        e.add_hook(0xA981F4, h_noop_one)    # VSync telemetry extended mode flag in 0xa91fbc
        e.add_hook(0xA92580, h_noop_zero)   # PosCycle suppression flag = 0
        e.add_hook(0xA90D66, h_noop_one)    # PosCycle lens ready = 1 (checked by 0xa5f0dc)
        e.add_hook(0xA90EC2, lambda em: 1)  # VSync seq counter (used by 0xa98bda)
        e.add_hook(0xA5EE82, lambda em: 0)  # cmd 0x44 async helper (called by 0xa5f16a)
        e.add_hook(0xA4DFD4, h_noop_zero)   # Normal AF mode (not special override)
        e.add_hook(0xA5F36E, lambda em: 0x20010000)  # Async BL context ptr

        # --- EC (cmd 0x28/0x35) RTOS ring helpers ---
        e.add_hook(0xA76494, lambda em: ADDR_EC_CTX)
        e.add_hook(0xA8B46C, h_noop_zero)   # ring index advance (keep index 0 for deterministic inspection)
        e.add_hook(0xA98958, h_noop_one)
        e.add_hook(0xA4B854, lambda em: 0x20021000)
        e.add_hook(0xA88620, lambda em: 10)
        e.add_hook(0xA8862C, lambda em: 10)
        e.add_hook(0xA86B58, h_noop_zero)

        # --- LIF VSync cmd 0x05/0x06 RX buffer lookup (0xa9038c / 0xa903a8) ---
        def h_rx_cmd_lookup(em: Thumb2Emulator) -> int:
            out_pair, _slot, cmd_id = em.r[0], em.r[1], em.r[2]
            ok = 1 if self._rx_cmd_present.get(cmd_id, False) else 0
            em.write_u32(out_pair, ok)
            em.write_u32(out_pair + 4, 0x20040000 if ok else 0)
            return 0

        def h_rx_field_lookup(em: Thumb2Emulator) -> int:
            out_pair, _slot, field_id = em.r[0], em.r[1], em.r[2]
            entry = self._rx_field_map.get(field_id)
            if entry is not None:
                em.write_u32(out_pair, 1)
                em.write_u32(out_pair + 4, entry[0])
            else:
                em.write_u32(out_pair, 0)
                em.write_u32(out_pair + 4, 0)
            return 0

        e.add_hook(0xA9038C, h_rx_cmd_lookup)
        e.add_hook(0xA903A8, h_rx_field_lookup)
        e.add_hook(0xA9035A, lambda em: 0)  # current VSync slot
        e.add_hook(0xA90388, lambda em: self.lens.vsync_count)
        e.add_hook(0x3E9D18, h_noop_zero)   # post-unpack aux hook inside 0x13657e

        def h_async_status_pop(em: Thumb2Emulator) -> int:
            out_ptr = em.r[0]
            if self._async_status_queue:
                em.write_u8(out_ptr, self._async_status_queue.pop(0))
                return 1
            return 0

        e.add_hook(0xA90F00, h_async_status_pop)
        e.add_hook(0xA5BC98, lambda em: 1 if em.read_u32(em.r[0] + 0x0C) != 0 else 0)
        e.add_hook(0xA50314, lambda em: 0)
        e.add_hook(0xA61932, h_noop_zero)
        # Velocity completion queue state helpers inside 0xa5bda6
        e.add_hook(0xA5C8A0, h_noop_one)    # tx done
        e.add_hook(0xA5C8FA, h_noop_one)    # cmd 0x3c active
        e.add_hook(0xA5C8B0, h_noop_zero)   # no pending queue entries

        # --- LIF TX Peripheral Boundaries (connected directly to VirtualLens!) ---
        def h_async_lif_tx(em: Thumb2Emulator) -> int:
            buf_ptr = em.r[0]
            cmd_id = em.read_u8(buf_ptr)
            tx_len = 8 if cmd_id in (0x49, 0x5F) else 4
            payload = em.read_bytes(buf_ptr, tx_len)
            ok, _ = self.lens.receive_command(cmd_id, payload, transport="async_0x406238")
            self.drive_events.append({
                "path": "async_0x406238", "cmd": cmd_id, "payload_hex": payload.hex(), "ok": ok,
                "tick": self.lens.virtual_tick,
            })
            return 0 if ok else 1

        def h_cmd43_async_tx(em: Thumb2Emulator) -> int:
            # Called by real 0x3e9c20 at 0x3e9cfc: r0=ctx, r1=12-byte cmd 0x43 packet!
            buf_ptr = em.r[1]
            payload = em.read_bytes(buf_ptr, 12)
            ok, _ = self.lens.receive_command(0x43, payload, transport="async_0x406238")
            self.drive_events.append({
                "path": "async_cmd43_0x3e9c20", "cmd": 0x43, "payload_hex": payload.hex(),
                "target": struct.unpack_from("<H", payload, 2)[0],
                "ext_flag": bool(payload[8] & 0x80),
                "ext_u16": struct.unpack_from("<H", payload, 10)[0],
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0 if ok else 1

        def h_legacy_sync_move_fc(em: Thumb2Emulator) -> int:
            # Called by real 0xa5d830 fallback at 0xa5d89a when support[0x43]==0!
            target = em.r[0] & 0xFFFF
            payload = struct.pack("<BBH", 0x1D, 0x00, target)
            ok, _ = self.lens.receive_command(0x1D, payload, transport="sync_vsync_0xa5c366")
            self.drive_events.append({
                "path": "sync_legacy_0x3e9b9c", "cmd": 0x1D, "payload_hex": payload.hex(),
                "target": target, "ext_flag": False, "ext_u16": 0,
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0 if ok else 1

        def h_async_cmd49_vel2(em: Thumb2Emulator) -> int:
            # Called by real 0xa5bd24 at 0xa5bd72 when support[0x49]==1 && 0xa9125c()==1!
            vel, direction, seq, ext = em.r[0] & 0xFFFF, em.r[1] & 0xFF, em.r[2] & 3, em.r[3] & 0xFF
            payload = struct.pack("<BBHBBBB", 0x49, seq, vel, direction, ext, 0, 0)
            ok, _ = self.lens.receive_command(0x49, payload, transport="async_0x406238")
            self.drive_events.append({
                "path": "async_cmd49_0xa5c5f2", "cmd": 0x49, "payload_hex": payload.hex(),
                "velocity": vel, "dir": direction, "seq": seq, "ext": ext,
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0 if ok else 1

        def h_sync_cmd3c_vel(em: Thumb2Emulator) -> int:
            # Called by real 0xa5bd24 fallback at 0xa5bd94 when support[0x49]==0!
            vel, direction, seq = em.r[0] & 0xFFFF, em.r[1] & 0xFF, em.r[2] & 3
            payload = struct.pack("<BBHB", 0x3C, seq, vel, direction)
            ok, _ = self.lens.receive_command(0x3C, payload, transport="sync_vsync_0xa5c366")
            self.drive_events.append({
                "path": "sync_cmd3c_0xa5c5c8", "cmd": 0x3C, "payload_hex": payload.hex(),
                "velocity": vel, "dir": direction, "seq": seq, "ext": None,
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0 if ok else 1

        def h_async_focus_pkt(em: Thumb2Emulator) -> int:
            pkt = em.read_bytes(em.r[0], 16)
            ok, _ = self.lens.receive_command(0x45, pkt[:8], transport="async_0x406238")
            self.drive_events.append({
                "path": "async_0xa5c6ea", "cmd": 0x45, "payload_hex": pkt[:8].hex(),
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0

        def h_sync_vsync_queue(em: Thumb2Emulator) -> int:
            pkt = em.read_bytes(em.r[0], 16)
            ok, _ = self.lens.receive_command(0x1F, pkt[:8], transport="sync_vsync_0xa5c366")
            self.drive_events.append({
                "path": "sync_0xa5c366", "cmd": 0x1F, "payload_hex": pkt[:8].hex(),
                "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0

        def h_send_pos_cycle(em: Thumb2Emulator) -> int:
            # 0x3eae54(enable, div_num, interval) -> sends cmd 0x41 if 0xa98ace()==1
            enable, div_num, interval = em.r[0] & 0xFF, em.r[1] & 0xFF, em.r[2] & 0xFF
            payload = bytes([0x41, div_num, interval, enable])
            ok, _ = self.lens.receive_command(0x41, payload, transport="async_0x406238")
            self.drive_events.append({
                "path": "async_cmd41_0x3eae54", "cmd": 0x41, "payload_hex": payload.hex(),
                "div_num": div_num, "interval": interval, "ok": ok, "tick": self.lens.virtual_tick,
            })
            return 0

        e.add_hook(0x406238, h_async_lif_tx)
        e.add_hook(0x3EB5B8, h_cmd43_async_tx)
        e.add_hook(0x3E9B9C, h_legacy_sync_move_fc)
        e.add_hook(0xA5C5F2, h_async_cmd49_vel2)
        e.add_hook(0xA5C5C8, h_sync_cmd3c_vel)
        e.add_hook(0xA5C6EA, h_async_focus_pkt)
        e.add_hook(0xA5C366, h_sync_vsync_queue)
        e.add_hook(0x3EAE54, h_send_pos_cycle)

    # -----------------------------------------------------------------------
    # Stage 1: Mount & Initialization Handshake (executing REAL CP functions!)
    # -----------------------------------------------------------------------
    def run_init_handshake(self) -> Dict[str, Any]:
        e = self.emu
        if not self.lens.attached:
            return {"attached": False, "z_flag": 0}

        # 1. Load cmd 0x01 bitmap into P[0x01..0x0d]
        cmd01 = self.lens.build_cmd01_payload()
        e.write_bytes(ADDR_P_BUF + 0x01, cmd01)

        # 2. Receive cmd 0x07 -> copy into P[0x21..0x60], compute Z-Flag via REAL 0xa98fe8!
        cmd07_raw = self.lens.build_cmd07_payload()
        e.write_bytes(ADDR_P_BUF + 0x21, cmd07_raw)
        lens_id = struct.unpack_from("<H", cmd07_raw, 0x0A)[0]
        e.call(0xA98FE8, r0=lens_id)
        if self.config.force_z_ram is not None:
            e.write_u8(ADDR_Z_FLAG, self.config.force_z_ram & 1)
        z_flag = e.call(0xA9902A)

        # If Z == 1 -> run REAL cmd 0x07 sanitizer 0xa99036 (mirroring 0x40ba00)
        if z_flag == 1:
            e.call(0xA99036, r0=ADDR_P_BUF + 0x21)

        # 3. Populate support[0..99] via REAL 0x404de0(cmd_id) for every command 0x01..0x63!
        supported_after_filter: List[int] = []
        for cmd_id in range(1, 0x64):
            val = e.call(0x404DE0, r0=cmd_id)
            e.write_u8(ADDR_SUPPORT_TBL + cmd_id, val & 1)
            if val:
                supported_after_filter.append(cmd_id)

        # 4. Receive cmd 0x08 -> P[0x44..0x10f]; if Z==1 run REAL 0xa99082 (mirroring 0x40ad2e)
        cmd08_raw = self.lens.build_cmd08_payload()
        e.write_bytes(ADDR_P_BUF + 0x44, cmd08_raw)
        if e.call(0xA9902A) == 1:
            e.call(0xA99082, r0=ADDR_P_BUF + 0x44)
        cmd08_after = e.read_bytes(ADDR_P_BUF + 0x44, len(cmd08_raw))

        # 5. Receive cmd 0x09 -> if Z==1 run REAL 0xa99392 (mirroring 0x40bb06)
        cmd09_buf = 0x20001000
        cmd09_raw = self.lens.build_cmd09_payload()
        e.write_bytes(cmd09_buf, cmd09_raw)
        if e.call(0xA9902A) == 1:
            e.call(0xA99392, r0=cmd09_buf)
        cmd09_after = e.read_bytes(cmd09_buf, len(cmd09_raw))

        # 6. Receive cmd 0x3d -> P[0x139..0x178]; if Z==1 run REAL 0xa99352 (mirroring 0x40afba)
        cmd3d_raw = self.lens.build_cmd3d_payload()
        e.write_bytes(ADDR_P_BUF + 0x139, cmd3d_raw)
        if e.call(0xA9902A) == 1:
            e.call(0xA99352, r0=ADDR_P_BUF + 0x139)
        cmd3d_after = e.read_bytes(ADDR_P_BUF + 0x139, len(cmd3d_raw))

        # 7. Evaluate REAL DividedInfo gate 0x407a14(type_id) for all 17 known types 0x00..0x10
        divided_allowed = [tid for tid in range(0x11) if e.call(0x407A14, r0=tid) == 1]

        # 8. Build cmd 0x0a 17-byte VSync telemetry bitmap via REAL 0xa91e96 (contains 0xa92002 & 0xa92176!)
        cmd0a_buf = 0x20001200
        e.write_bytes(cmd0a_buf, bytes(20))
        e.write_u8(cmd0a_buf, 0x0A)
        e.call(0xA91E96, r0=cmd0a_buf)
        cmd0a_pkt = e.read_bytes(cmd0a_buf, 17)
        cmd0a_live = e.read_bytes(ADDR_CMD0A_LIVE, 16)
        self.lens.receive_command(0x0A, cmd0a_pkt, transport="sync_init")

        # Decode requested cmd 0x05 & cmd 0x06 field IDs from cmd 0x0a bitmap
        req_cmd05 = [fid for fid in range(0x1C) if cmd0a_pkt[1 + (fid >> 3)] & (1 << (fid & 7))]
        req_cmd06 = [0x40 + i for i in range(0x0B) if cmd0a_pkt[9 + (i >> 3)] & (1 << (i & 7))]

        return {
            "attached": True,
            "lens_model_id": f"0x{lens_id:04x}",
            "z_flag": z_flag,
            "supported_cmds_count": len(supported_after_filter),
            "supported_cmds_hi": [hex(c) for c in supported_after_filter if c >= 0x41],
            "cmd08_p51_after": f"0x{cmd08_after[0x0D]:02x}",
            "cmd08_timing_preserved": (cmd08_after[0x20:0x28] == self.lens.profile.cmd08_focus_timing_tag),
            "cmd08_bytes_changed": sum(1 for a, b in zip(cmd08_raw, cmd08_after) if a != b),
            "cmd09_after_hex": cmd09_after.hex(),
            "cmd3d_p15a_p162_hex": cmd3d_after[0x21:0x2A].hex(),
            "cmd3d_p160_bit7": bool(cmd3d_after[0x27] & 0x80),
            "cmd3d_p162": f"0x{cmd3d_after[0x29]:02x}",
            "cmd3d_p176_freq_raw": struct.unpack_from("<H", cmd3d_after, 0x3D)[0],
            "divided_info_allowed": [hex(t) for t in divided_allowed],
            "cmd0a_bitmap_hex": cmd0a_pkt[1:17].hex(),
            "cmd0a_live_matches": (cmd0a_pkt[1:17] == cmd0a_live),
            "req_cmd05_fields": [hex(f) for f in req_cmd05],
            "req_cmd06_fields": [hex(f) for f in req_cmd06],
        }

    # -----------------------------------------------------------------------
    # Stage 2: AF-C Capabilities, Frequency Negotiation & AP/CP IPC
    # -----------------------------------------------------------------------
    def run_capability_and_ipc(self) -> Dict[str, Any]:
        e = self.emu
        # Execute ALL SIX REAL AsyncBL / PosCycle gates!
        can_pos_cycle = e.call(0xA98ACE)
        can_async_bl = e.call(0xA98B02)
        can_cmd44 = e.call(0xA98B50)
        can_cmd4a = e.call(0xA98B6C)
        can_cmd43 = e.call(0xA98B88)
        can_cmd4a_or5 = e.call(0xA98BA4)

        # Execute REAL PosCycle selector 0xa5f664 & 0xa5f6a2!
        div_out, int_out = 0x20001300, 0x20001301
        e.call(0xA5F664, r0=div_out, r1=int_out)
        pos_cycle_div = e.read_u8(div_out)
        pos_cycle_interval = e.read_u8(int_out)
        pos_cycle_in_sony_wl = e.call(0xA5F6A2)

        # Execute REAL PosCycle + cmd 0x44 dispatcher 0xa5f0c6 (calls 0xa98ace -> 0x3eae54 -> 0xa98b50)!
        e.call(0xA5F0C6, r0=0, r1=pos_cycle_interval)

        # Execute REAL 0x404a6c (cmd 0x5f LENS_DRIVE_FREQUENCY_A)!
        # Compute target freq raw from P[0x176..0x177] into 0x1ac0ece (mirroring 0xa8dd8e output)
        p176_raw = e.read_u16(ADDR_P_BUF + 0x176)
        e.write_u16(ADDR_DRIVE_FREQ_VAL, p176_raw)
        e.call(0x404A6C)

        # Execute REAL P[0x160] bit 7 focus target clamp functions 0xa4adee, 0xa4ae1a, 0xa4ae48!
        has_16bit_range = e.call(0xA4AE48)
        clamped_target = e.call(0xA4ADEE, r0=0, r1=self.config.target_focus_pos)
        clamped_alt = e.call(0xA4AE1A, r0=self.config.target_focus_pos)

        # Execute REAL AP 0x2044 attribute producers 0xa91d3c (0x1639 HighSpeedIris) & 0xa91da8 (0x2779 Breathing)!
        ap_prop_1639 = e.call(0xA91D3C)
        ap_prop_2779 = e.call(0xA91DA8)
        # P[0x15c] bit 5 -> AP 0x0127 (lens_ring_zoom_direction_support)
        ap_prop_0127 = 1 if (e.read_u8(ADDR_P_BUF + 0x15C) & 0x20) else 0
        # DividedInfo type 0x0d -> AP 0x20a4 (Breathing correction data availability)
        ap_20a4_breathing = 1 if (ap_prop_2779 and e.call(0x407A14, r0=0x0D) == 1) else 0

        self.ap_cp_ipc_log.append({
            "direction": "CP->AP", "ipc_cmd": "0x2044",
            "props": {
                "0x1639_high_speed_iris": ap_prop_1639,
                "0x2779_breathing_support": ap_prop_2779,
                "0x0127_zoom_ring_dir": ap_prop_0127,
            },
        })
        self.ap_cp_ipc_log.append({
            "direction": "CP->AP", "ipc_cmd": "0x20a4",
            "breathing_data_ready": ap_20a4_breathing,
        })

        return {
            "can_pos_cycle_0xa98ace": can_pos_cycle,
            "can_async_bl_0xa98b02": can_async_bl,
            "can_cmd44_0xa98b50": can_cmd44,
            "can_cmd4a_0xa98b6c": can_cmd4a,
            "can_cmd43_0xa98b88": can_cmd43,
            "can_cmd4a_or5_0xa98ba4": can_cmd4a_or5,
            "pos_cycle_div": pos_cycle_div,
            "pos_cycle_interval": pos_cycle_interval,
            "pos_cycle_sony_6id_wl": pos_cycle_in_sony_wl,
            "pos_cycle_sent": self.lens.pos_cycle_cfg is not None,
            "cmd5f_drive_freq_sent": self.lens.drive_freq_hz_raw,
            "has_16bit_focus_range_0xa4ae48": has_16bit_range,
            "requested_target": f"0x{self.config.target_focus_pos:04x}",
            "clamped_target_0xa4adee": f"0x{clamped_target:04x}",
            "clamped_target_0xa4ae1a": f"0x{clamped_alt:04x}",
            "ap_0x2044_1639_high_speed_iris": ap_prop_1639,
            "ap_0x2044_2779_breathing": ap_prop_2779,
            "ap_0x2044_0127_zoom_dir": ap_prop_0127,
            "ap_0x20a4_breathing_ready": ap_20a4_breathing,
        }

    # -----------------------------------------------------------------------
    # Stage 3: Live Closed-Loop AF-C VSync Telemetry + Focus Drive + EC Packets
    # -----------------------------------------------------------------------
    def _stage_vsync_telemetry_in_ram(self) -> Tuple[Dict[int, bytes], Dict[int, bytes]]:
        e = self.emu
        bm = self.lens.cmd0a_bitmap
        f5 = self.lens.build_vsync_cmd05_fields(bm[0:8])
        f6 = self.lens.build_vsync_cmd06_fields(bm[8:16])

        self._rx_field_map.clear()
        self._rx_cmd_present = {0x05: True, 0x06: True}
        cursor = 0x20040100
        raw_before: Dict[int, bytes] = {}
        for fid, data in list(f5.items()) + list(f6.items()):
            e.write_bytes(cursor, data)
            self._rx_field_map[fid] = (cursor, len(data))
            raw_before[fid] = bytes(data)
            cursor = (cursor + len(data) + 15) & ~0xF

        # Mirror 0x4056ec & 0x4057a0: if 0xa9902a() == 1, run REAL sanitizers 0xa9940e & 0xa9951c!
        if e.call(0xA9902A) == 1:
            e.call(0xA9940E, r0=0)
            e.call(0xA9951C, r0=0)

        raw_after = {
            fid: e.read_bytes(addr, length)
            for fid, (addr, length) in self._rx_field_map.items()
        }
        return raw_before, raw_after

    def run_ec_packets(self) -> Dict[str, Any]:
        """Execute REAL 0xa86ca6 (cmd 0x35 -> 0xa86cea) and 0xa86e30 (cmd 0x28 -> 0xa86e62)!"""
        e = self.emu
        buf35_addr = 0x20001400
        buf28_addr = 0x20001500
        raw35 = self.lens.build_cmd35_payload()
        raw28 = self.lens.build_cmd28_payload()
        e.write_bytes(buf35_addr, raw35)
        e.write_bytes(buf28_addr, raw28)

        # Call REAL 0xa86ca6 and 0xa86e30 (note: stop right after EC ring fill by hooking tail or letting it complete)
        # Wait: let's execute the exact sanitization gates inside 0xa86ca6 / 0xa86e30 via entry!
        # Check if 0xa86ca6 / 0xa86e30 need any additional hooks - they write to 0x1ac09f6 and return!
        e.call(0xA86CA6, r0=buf35_addr)
        after35 = e.read_bytes(buf35_addr, len(raw35))
        e.call(0xA86E30, r0=buf28_addr)
        after28 = e.read_bytes(buf28_addr, len(raw28))
        ec_ring_slot0 = e.read_bytes(ADDR_EC_RING, 28)

        return {
            "cmd35_byte09_before": f"0x{raw35[9]:02x}",
            "cmd35_byte09_after": f"0x{after35[9]:02x}",
            "cmd35_tail_24_27_before": raw35[0x24:0x28].hex(),
            "cmd35_tail_24_27_after": after35[0x24:0x28].hex(),
            "cmd28_byte09_before": f"0x{raw28[9]:02x}",
            "cmd28_byte09_after": f"0x{after28[9]:02x}",
            "cmd28_mid_18_20_before": raw28[0x18:0x21].hex(),
            "cmd28_mid_18_20_after": after28[0x18:0x21].hex(),
            "cmd28_byte23_after": f"0x{after28[0x23]:02x}",
            "ec_ring_0e_16_hex": ec_ring_slot0[0x0E:0x17].hex(),
        }

    def run_afc_closed_loop(self) -> Dict[str, Any]:
        """Run VSync telemetry + focus drive cycles executing REAL CP AF-C dispatchers."""
        e = self.emu
        # AP -> CP IPC cmd 0x4020 (set_focus_drive)
        self.ap_cp_ipc_log.append({
            "direction": "AP->CP", "ipc_cmd": "0x4020", "sid": "0x90030001",
            "af_mode": self.config.af_mode, "target_pos": f"0x{self.config.target_focus_pos:04x}",
        })

        # First cycle: stage VSync cmd 0x05/0x06 telemetry (with non-zero 2-bit seq=2 so
        # 0xa9951c stripping bits[6:5] of field 0x41[4] is directly observable at 0xa5f958!)
        self.lens.last_seq_2bit = 2
        telem_before, telem_after = self._stage_vsync_telemetry_in_ram()
        sanitized_fields = [
            hex(fid) for fid in sorted(telem_before) if telem_before[fid] != telem_after[fid]
        ]

        # Unpack telemetry into [0x19f2ecc] live AF-C focus state via real field offsets
        # (and directly test real P[0x51] bit 5 clamping & ring[+0x35] bits 6:5 0xa5f958!)
        rec = ADDR_TELEM_RING
        e.write_bytes(rec, bytes(0x94))
        if 0x12 in telem_after:
            e.write_bytes(rec + 0x5A, telem_after[0x12])
            e.write_u16(ADDR_LIVE_FC_STATE + 0x4C, struct.unpack_from("<H", telem_after[0x12], 0)[0])
            e.write_u16(ADDR_LIVE_FC_STATE + 0x4E, struct.unpack_from("<H", telem_after[0x12], 2)[0])
        if 0x41 in telem_after:
            e.write_bytes(rec + 0x31, telem_after[0x41])
            f41 = telem_after[0x41]
            e.write_u16(ADDR_LIVE_FC_STATE + 0x00, struct.unpack_from("<H", f41, 0)[0])
            e.write_u16(ADDR_LIVE_FC_STATE + 0x04, struct.unpack_from("<H", f41, 2)[0])
            e.write_u32(ADDR_LIVE_FC_STATE + 0x30, struct.unpack_from("<H", f41, 5)[0])
            e.write_u32(ADDR_LIVE_FC_STATE + 0x2C, struct.unpack_from("<H", f41, 7)[0])
        if 0x42 in telem_after:
            e.write_bytes(rec + 0x3C, telem_after[0x42])
            e.write_u16(ADDR_LIVE_FC_STATE + 0x1C, struct.unpack_from("<H", telem_after[0x42], 0)[0] << 1)
        if 0x43 in telem_after:
            e.write_bytes(rec + 0x45, telem_after[0x43])
        if 0x47 in telem_after:
            e.write_bytes(rec + 0x56, telem_after[0x47])
        if 0x48 in telem_after:
            e.write_bytes(rec + 0x5E, telem_after[0x48])
        if 0x49 in telem_after:
            e.write_bytes(rec + 0x66, telem_after[0x49])

        # Execute REAL 0xa5f958() (reads ring[+0x35] bits 6:5, wiped by 0xa9951c when Z==1!)
        e.write_u8(0x1B188DD, 0)  # current ring index = 0
        seq_bits_from_0xa5f958 = e.call(0xA5F958)

        # In MF mode, CP does NOT issue AF motor drive commands
        start_tick = self.lens.virtual_tick
        vel_completion_ticks = 0
        vel_final_state = 0

        if self.config.af_mode != "MF":
            # 1) Position Focus Drive: clamp target via REAL 0xa4adee, then call REAL 0xa5d830!
            #    0xa5d830 checks support[0x43] && 0xa9125c() -> calls REAL 0x3e9c20 (cmd 0x43 async)
            #    OR falls back to 0x3e9b9c (legacy sync VSync queue)!
            clamped_target = e.call(0xA4ADEE, r0=0, r1=self.config.target_focus_pos)
            # Stack arg [r7, #8] = 1 (mode), plus inside 0x3e9c20 checks P[0x162] bit 0 when [r7, #0x24]==1
            e.call(
                0xA5D830,
                r0=clamped_target,
                r1=0x0080,  # speed param
                r2=0x01,    # ext arg
                r3=0x01,    # flags (passed to [sp+0x1c] -> [r7+0x24] inside 0x3e9c20!)
                stack_args=(0x01,),
            )

            # 2) Velocity Focus Drive: call REAL 0xa5bd24!
            #    0xa5bd24 checks support[0x49] && 0xa9125c() -> calls 0xa5c5f2 (cmd 0x49 async)
            #    OR falls back to 0xa5c5c8 (cmd 0x3c sync)!
            e.write_bytes(ADDR_VEL_CTX, bytes(0x20))
            e.write_u32(ADDR_VEL_CTX + 0x04, 0)
            e.write_u8(ADDR_VEL_CTX + 0x14, 0)
            e.call(
                0xA5BD24,
                r0=ADDR_VEL_CTX,
                r1=self.config.focus_velocity,
                r2=1,  # direction
                r3=1,  # mode
                stack_args=(0x05,),  # 4th arg (passed ONLY to cmd 0x49, dropped by cmd 0x3c!)
            )

            # 3) Run REAL 0xa5bda6 (velocity completion state machine) across virtual VSyncs
            #    Transition state to running (2) via real 0xa5beb2, then simulate mismatching
            #    2-bit echo seq to expose cmd 0x49 immediate completion (tick 1 at 0xa5be82..92)
            #    vs legacy cmd 0x3c waiting 13 stall ticks (0xa5be9a)!
            e.call(0xA5BEB2, r0=ADDR_VEL_CTX)
            e.write_u8(ADDR_VEL_CTX + 0x16, 1)  # command acked
            e.write_u8(ADDR_RX_SEQ_ECHO + 1, (e.read_u8(ADDR_VEL_CTX + 0x14) ^ 1) & 3)
            e.write_u32(ADDR_STALL_LAST_POS, self.lens.focus_pos)
            e.write_u32(ADDR_STALL_COUNT, 0)
            for tick_i in range(1, 16):
                vel_final_state = e.call(0xA5BDA6, r0=ADDR_VEL_CTX, r1=1, r2=0)
                vel_completion_ticks = tick_i
                if vel_final_state == 3:
                    break

            # Advance virtual motor across configured VSync cycles
            for _ in range(self.config.vsync_cycles):
                self.lens.step_motor(sub_steps=1)

        control_delta_ticks = self.lens.virtual_tick - start_tick

        # CP -> AP IPC cmd 0x2004 (AF_LOCKSTATE completion notify)
        af_lock_state = (
            "AF_LOCKSTATE_CLEAR" if self.config.af_mode == "MF"
            else ("AF_LOCKSTATE_ALERT" if self.lens.error_events else "AF_LOCKSTATE_CMP")
        )
        self.ap_cp_ipc_log.append({
            "direction": "CP->AP", "ipc_cmd": "0x2004", "sid": "0x90030001->0x80020002",
            "af_lockstate": af_lock_state, "final_focus_pos": f"0x{self.lens.focus_pos:04x}",
        })

        return {
            "af_mode": self.config.af_mode,
            "sanitized_vsync_fields": sanitized_fields,
            "field_0x12_present": 0x12 in telem_after,
            "field_0x47_present": 0x47 in telem_after,
            "field_0x48_present": 0x48 in telem_after,
            "field_0x49_present": 0x49 in telem_after,
            "field_0x41_secondary_pos": (
                f"0x{struct.unpack_from('<H', telem_after[0x41], 2)[0]:04x}" if 0x41 in telem_after else None
            ),
            "field_0x41_seq_bits_0xa5f958": seq_bits_from_0xa5f958,
            "live_state_0x4c_0x4e": (
                f"0x{e.read_u16(ADDR_LIVE_FC_STATE + 0x4C):04x}/0x{e.read_u16(ADDR_LIVE_FC_STATE + 0x4E):04x}"
            ),
            "drive_events": self.drive_events,
            "vel_completion_virtual_ticks": vel_completion_ticks,
            "vel_final_state": vel_final_state,
            "control_cycle_virtual_ticks": control_delta_ticks,
            "sub_vsync_reports": self.lens.sub_vsync_reports,
            "final_focus_pos": f"0x{self.lens.focus_pos:04x}",
            "error_events": list(self.lens.error_events),
            "ap_cp_ipc": list(self.ap_cp_ipc_log),
        }

    def run_full_session(self) -> Dict[str, Any]:
        init_res = self.run_init_handshake()
        cap_res = self.run_capability_and_ipc()
        ec_res = self.run_ec_packets()
        loop_res = self.run_afc_closed_loop()

        # Optional detach -> reattach lifecycle test
        detach_ok = None
        if self.config.simulate_detach_reattach:
            self.lens.detach()
            ok_detached, _ = self.lens.receive_command(0x1D, b"\x1d\x00\x00\x10", "sync_vsync_0xa5c366")
            self.lens.attach()
            detach_ok = not ok_detached

        # Summarize watched CPSR Z-Flag snapshots at the 4 target call sites
        z_watches = {
            f"0x{pc:x}": snaps[:2]
            for pc, snaps in sorted(self.emu.watched_pcs.items())
        }
        branch_summary = {
            f"0x{pc:x}": {
                "mnem": rec.mnemonic,
                "taken": rec.taken,
                "not_taken": rec.not_taken,
                "last_z": rec.last_z,
            }
            for pc, rec in sorted(self.emu.branch_cov.items())
            if pc in (
                0xA86CF0, 0xA86E68, 0xA9200C, 0xA9217A,
                0x404E36, 0x404E38, 0x407A2E,
                0xA5D84A, 0xA5D852, 0x3E9CDA,
                0xA5BD56, 0xA5BD5E, 0xA5BE8A, 0xA5BE92,
                0xA4AE06, 0xA4AE38,
            )
        }

        return {
            "profile": self.lens.profile.name,
            "total_thumb2_insns_executed": self.emu.insn_count,
            "total_calls_traced": len(self.emu.call_trace),
            "init": init_res,
            "capabilities_and_ipc": cap_res,
            "ec_packets": ec_res,
            "afc_loop": loop_res,
            "detach_reject_verified": detach_ok,
            "watched_flags": z_watches,
            "key_branch_coverage": branch_summary,
            "lif_bus_tx_count": len(self.lens.bus_log),
            "lif_bus_cmds": [f"0x{ev['cmd']:02x}({ev['transport']}:{ev['status']})" for ev in self.lens.bus_log],
        }
