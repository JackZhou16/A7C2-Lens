#!/usr/bin/env python3
"""Phase 6 Automated Regression Test Suite — Sony ILCE-7CM2 2.01 AF-C Restriction Research.

Covers:
  - Firmware integrity & offline patch reversibility / objdump verification
  - Z-Flag classifier (0xa98fe8 / 0xa9902a) & 4 target call sites (0xa86cea/e62/2002/2176)
  - Sony genuine lens invariance under EVERY individual candidate patch (P1a..P4 + P2a+P2b)
  - Sigma third-party lens individual patch verification (never unlocking all gates at once)
  - Double-lock empirical proof on cmd 0x0a (P1a alone vs P1a + upstream caps)
  - Group F unsupported third-party lens safe compatibility fallback under EVERY patch
  - Controlled counterfactual causality (Groups A, B, C, D, Identity Swap S1a, Cap Swap S2a)
  - AF-S / AF-C / DMF / MF mode switching
  - Lens attach / detach / reattach lifecycle
  - Focus drive command & parameter boundary checks (0x7FFF/0xFFFF clamp, negative, 2-bit seq wrap)
  - Iris control & EC status ring preservation
  - Lens telemetry feedback (cmd 0x05/0x06 ROM schema verification + 0xa5f958)
  - Abnormal response, checksum corruption, truncation, NACK, and RX timeout handling
  - AP/CP IPC stability (0x4020, 0x2004, 0x2044, 0x20a4)

Note: Run alongside third-party-lens-research/tests/test_lens_restrictions.py (46 baseline tests).
"""
from __future__ import annotations

import copy
import hashlib
import json
import struct
import sys
from pathlib import Path

import pytest

RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT / "emulator"))
sys.path.insert(0, str(RESEARCH_ROOT / "patches"))

from afc_harness import (
    ADDR_EC_RING,
    ADDR_P_BUF,
    ADDR_SUPPORT_TBL,
    ADDR_VEL_CTX,
    AFCSessionHarness,
    SessionConfig,
)
from patch_registry import (
    BODYDATA_SHA256,
    CANDIDATE_PATCHES,
    CP_BASE,
    CP_PATH,
    CP_SHA256,
    PATCH_DIR,
)
from thumb2_emu import Thumb2Emulator
from virtual_lens import (
    CMD05_FIELD_LENS,
    CMD06_FIELD_LENS,
    decode_lif_frame,
    encode_lif_frame,
    make_legacy_3p_unsupported_profile,
    make_sigma_modern_profile,
    make_sony_gm_profile,
    make_sony_poscycle_whitelist_profile,
)


@pytest.fixture(scope="module")
def cp_bytes() -> bytes:
    if not CP_PATH.is_file():
        pytest.skip(f"Proprietary Sony cpapp-b.bin not present (set A7C2_CP_PATH / A7C2_QEMU_DIR): {CP_PATH}")
    data = CP_PATH.read_bytes()
    assert hashlib.sha256(data).hexdigest() == CP_SHA256
    return data


@pytest.fixture(scope="module")
def baseline_sony(cp_bytes: bytes) -> dict:
    return AFCSessionHarness(make_sony_gm_profile(), SessionConfig(), cp_bytes=cp_bytes).run_full_session()


@pytest.fixture(scope="module")
def baseline_sigma(cp_bytes: bytes) -> dict:
    return AFCSessionHarness(make_sigma_modern_profile(), SessionConfig(), cp_bytes=cp_bytes).run_full_session()


# ===========================================================================
# 1. Firmware Integrity & Offline Patch Artifact Verification
# ===========================================================================
def test_original_firmware_unmodified(cp_bytes: bytes):
    assert len(cp_bytes) == 18_090_880
    assert hashlib.sha256(cp_bytes).hexdigest() == CP_SHA256


@pytest.mark.parametrize("patch_id", list(CANDIDATE_PATCHES.keys()))
def test_offline_patch_artifacts_valid_and_reversible(cp_bytes: bytes, patch_id: str):
    patch = CANDIDATE_PATCHES[patch_id]
    json_file = PATCH_DIR / f"{patch_id}.patch.json"
    hex_file = PATCH_DIR / f"{patch_id}.hexpatch"
    assert json_file.is_file(), f"Missing {json_file}"
    assert hex_file.is_file(), f"Missing {hex_file}"

    doc = json.loads(json_file.read_text())
    assert doc["orig_sha256"] == CP_SHA256
    assert doc["bodydata_sha256"] == BODYDATA_SHA256

    buf = bytearray(cp_bytes)
    for h in patch.hunks:
        assert h.va - CP_BASE == h.file_offset
        orig = bytes.fromhex(h.orig_hex)
        new = bytes.fromhex(h.patched_hex)
        assert len(orig) == len(new)
        assert buf[h.file_offset : h.file_offset + len(orig)] == orig
        buf[h.file_offset : h.file_offset + len(new)] = new
    assert hashlib.sha256(buf).hexdigest() == doc["patched_in_memory_sha256"]

    # Exact rollback restores original SHA256
    for h in patch.hunks:
        orig = bytes.fromhex(h.orig_hex)
        buf[h.file_offset : h.file_offset + len(orig)] = orig
    assert hashlib.sha256(buf).hexdigest() == CP_SHA256


# ===========================================================================
# 2. Z-Flag Classifier & 4 Target Call Sites (Exact Machine-Code Behavior)
# ===========================================================================
@pytest.mark.parametrize(
    "lens_id,expected_z",
    [
        (0x0001, 0),
        (0x8034, 0),
        (0x8130, 0),
        (0x813C, 0),
        (0xBFFE, 0),
        (0xBFFF, 0),
        (0xC000, 1),
        (0xC001, 1),
        (0xCFFE, 1),
        (0xCFFF, 0),  # low 12 bits == 0xFFF excluded!
        (0xD000, 1),
        (0xDFFF, 0),
        (0xEFFF, 0),
        (0xFFFE, 1),
        (0xFFFF, 0),
    ],
)
def test_z_flag_producer_and_getter_exact_boundaries(cp_bytes: bytes, lens_id: int, expected_z: int):
    emu = Thumb2Emulator(cp_bytes)
    emu.write_u8(0x1211317, 0)  # retail ctx[0x17] == 0
    emu.call(0xA98FE8, r0=lens_id)
    assert emu.read_u8(0x1B1AD1D) == expected_z
    # Verify 0xa9902a returns Z WITHOUT modifying CPSR flags!
    emu.N, emu.Z, emu.C, emu.V = 1, 1, 1, 0
    ret = emu.call(0xA9902A, preserve_flags=True)
    assert ret == expected_z
    assert (emu.N, emu.Z, emu.C, emu.V) == (1, 1, 1, 0)


def test_ctx17_engineering_override_modes(cp_bytes: bytes):
    emu = Thumb2Emulator(cp_bytes)
    # mode 1: forces Z=1 even for Sony 0x813c
    emu.write_u8(0x1211317, 1)
    emu.call(0xA98FE8, r0=0x813C)
    assert emu.call(0xA9902A) == 1
    # mode 2: forces Z=0 even for Sigma 0xC001
    emu.write_u8(0x1211317, 2)
    emu.call(0xA98FE8, r0=0xC001)
    assert emu.call(0xA9902A) == 0


def test_four_target_callsites_flags_and_branches(baseline_sony: dict, baseline_sigma: dict):
    # Target 1 (0xa86cea): cmp r0,#1 @ 0xa86cee -> bne @ 0xa86cf0 (Sony taken Z=0, Sigma not-taken Z=1)
    assert baseline_sony["key_branch_coverage"]["0xa86cf0"]["taken"] == 1
    assert baseline_sony["key_branch_coverage"]["0xa86cf0"]["last_z"] == 0
    assert baseline_sigma["key_branch_coverage"]["0xa86cf0"]["not_taken"] == 1
    assert baseline_sigma["key_branch_coverage"]["0xa86cf0"]["last_z"] == 1

    # Target 2 (0xa86e62): cmp r0,#1 @ 0xa86e66 -> bne @ 0xa86e68 (Sony taken Z=0, Sigma not-taken Z=1)
    assert baseline_sony["key_branch_coverage"]["0xa86e68"]["taken"] == 1
    assert baseline_sigma["key_branch_coverage"]["0xa86e68"]["not_taken"] == 1

    # Target 3 (0xa92002): cmp r0,#0 @ 0xa9200a -> bne.w @ 0xa9200c (Sony not-taken Z=1, Sigma taken Z=0)
    assert baseline_sony["key_branch_coverage"]["0xa9200c"]["not_taken"] == 1
    assert baseline_sony["key_branch_coverage"]["0xa9200c"]["last_z"] == 1
    assert baseline_sigma["key_branch_coverage"]["0xa9200c"]["taken"] == 1
    assert baseline_sigma["key_branch_coverage"]["0xa9200c"]["last_z"] == 0

    # Target 4 (0xa92176): cbnz r0 @ 0xa9217a (tests r0 directly, NOT CPSR Z-flag!)
    assert baseline_sony["key_branch_coverage"]["0xa9217a"]["mnem"] == "cbnz"
    assert baseline_sony["key_branch_coverage"]["0xa9217a"]["not_taken"] == 1
    assert baseline_sigma["key_branch_coverage"]["0xa9217a"]["taken"] == 1


# ===========================================================================
# 3. Sony Genuine Lens Behavior 100% Unchanged Under EVERY Candidate Patch
# ===========================================================================
ALL_PATCH_VARIANTS = list(CANDIDATE_PATCHES.keys()) + ["P2a+P2b"]


def _get_edits(variant: str):
    if variant == "P2a+P2b":
        return (
            CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits()
            + CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()
        )
    return CANDIDATE_PATCHES[variant].to_raw_edits()


@pytest.mark.parametrize("variant", ALL_PATCH_VARIANTS)
def test_sony_genuine_lens_unchanged_under_every_patch(
    cp_bytes: bytes, baseline_sony: dict, variant: str
):
    patched_sony = AFCSessionHarness(
        make_sony_gm_profile(),
        SessionConfig(patches=_get_edits(variant)),
        cp_bytes=cp_bytes,
    ).run_full_session()

    assert patched_sony["init"] == baseline_sony["init"]
    assert patched_sony["capabilities_and_ipc"] == baseline_sony["capabilities_and_ipc"]
    assert patched_sony["ec_packets"] == baseline_sony["ec_packets"]
    assert patched_sony["afc_loop"] == baseline_sony["afc_loop"]
    assert patched_sony["lif_bus_cmds"] == baseline_sony["lif_bus_cmds"]


# ===========================================================================
# 4. Individual Candidate Patch Verification on Sigma (0xC001)
# ===========================================================================
def test_sigma_p1a_alone_proves_double_lock(cp_bytes: bytes, baseline_sigma: dict):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P1a_cmd0a_telemetry_gates"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    # Z=1 still set; 0xa9200c & 0xa9217a no longer branch, YET cmd 0x0a stays identical due to upstream double-lock!
    assert res["init"]["z_flag"] == 1
    assert res["init"]["cmd0a_bitmap_hex"] == baseline_sigma["init"]["cmd0a_bitmap_hex"]
    assert "0x12" not in res["init"]["req_cmd05_fields"]
    assert "0x48" not in res["init"]["req_cmd06_fields"]
    assert "0x49" not in res["init"]["req_cmd06_fields"]


def test_sigma_p1a_with_upstream_caps_unlocks_all_7_cmd0a_fields(cp_bytes: bytes):
    """Proves BOTH halves of the double-lock: when P[0x15a..161] & support[0x5a] survive, P1a unlocks all 7 bits."""
    # Patch P1a + bypass 0x40afba (skip 0xa99352) + enable 0x5a in z_mask -> run 0xa91e96
    h = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P1a_cmd0a_telemetry_gates"].to_raw_edits()),
        cp_bytes=cp_bytes,
    )
    h.run_init_handshake()
    # Now restore lens's real cmd 0x3d capability bytes & support[0x5a]=1 while keeping Z=1!
    raw3d = h.lens.build_cmd3d_payload()
    h.emu.write_bytes(ADDR_P_BUF + 0x139, raw3d)
    h.emu.write_u8(ADDR_SUPPORT_TBL + 0x5A, 1)
    assert h.emu.call(0xA9902A) == 1
    cmd0a_buf = 0x20001800
    h.emu.write_bytes(cmd0a_buf, bytes(20))
    h.emu.write_u8(cmd0a_buf, 0x0A)
    h.emu.call(0xA91E96, r0=cmd0a_buf)
    pkt = h.emu.read_bytes(cmd0a_buf, 17)
    req5 = {fid for fid in range(0x1C) if pkt[1 + (fid >> 3)] & (1 << (fid & 7))}
    req6 = {0x40 + i for i in range(0x0B) if pkt[9 + (i >> 3)] & (1 << (i & 7))}
    assert {0x12, 0x13, 0x14, 0x18}.issubset(req5)
    assert {0x48, 0x49, 0x4A}.issubset(req6)


def test_sigma_p1b_alone_lifts_ec_sanitizers_only(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P1b_ec_packet_gates"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["ec_packets"]["cmd35_byte09_after"] == "0xfc"
    assert res["ec_packets"]["cmd35_tail_24_27_after"] == "a1b2c3d4"
    assert res["ec_packets"]["cmd28_byte09_after"] == "0xfa"
    assert res["ec_packets"]["cmd28_mid_18_20_after"] == "404142434445464748"
    assert res["ec_packets"]["ec_ring_0e_16_hex"] == "404142434445464748"
    # AF-C async gates remain untouched by P1b
    assert res["capabilities_and_ipc"]["can_async_bl_0xa98b02"] == 0


def test_sigma_p2a_alone_unlocks_afc_async_suite_data_only(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["init"]["lens_model_id"] == "0xc001"
    # Exactly 13 high commands: 0x41..0x4c + 0x5f (non-AF-C 0x4e..0x5e, 0x60..0x63 remain blocked!)
    expected_hi = [hex(c) for c in list(range(0x41, 0x4D)) + [0x5F]]
    assert res["init"]["supported_cmds_hi"] == expected_hi
    # All 6 AsyncBL/PosCycle gates now return 1!
    caps = res["capabilities_and_ipc"]
    assert caps["can_pos_cycle_0xa98ace"] == 1
    assert caps["can_async_bl_0xa98b02"] == 1
    assert caps["can_cmd44_0xa98b50"] == 1
    assert caps["can_cmd4a_0xa98b6c"] == 1
    assert caps["can_cmd43_0xa98b88"] == 1
    assert caps["can_cmd4a_or5_0xa98ba4"] == 1
    assert caps["pos_cycle_sent"] is True
    # Focus drives now use async 0x43 & 0x49 instead of sync 0x1d & 0x3c!
    drive_cmds = [ev["cmd"] for ev in res["afc_loop"]["drive_events"]]
    assert 0x41 in drive_cmds and 0x43 in drive_cmds and 0x49 in drive_cmds
    assert 0x1D not in drive_cmds and 0x3C not in drive_cmds
    assert res["afc_loop"]["vel_completion_virtual_ticks"] == 1
    assert res["afc_loop"]["vel_final_state"] == 3
    assert res["afc_loop"]["control_cycle_virtual_ticks"] == 2
    # Non-AF-C AP props stay untouched
    assert caps["ap_0x2044_1639_high_speed_iris"] == 0
    assert caps["ap_0x2044_2779_breathing"] == 0
    assert caps["ap_0x2044_0127_zoom_dir"] == 0


def test_sigma_p2b_alone_unlocks_16bit_range_and_cmd3d_afc_caps(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["init"]["cmd3d_p160_bit7"] is True
    assert res["init"]["cmd3d_p162"] == "0x03"
    assert res["init"]["cmd3d_p176_freq_raw"] == 0x01E0
    assert res["capabilities_and_ipc"]["has_16bit_focus_range_0xa4ae48"] == 1
    assert res["capabilities_and_ipc"]["clamped_target_0xa4adee"] == "0xb800"
    assert res["capabilities_and_ipc"]["clamped_target_0xa4ae1a"] == "0xb800"
    # Non-AF-C cmd 0x3d bits remain zeroed!
    assert res["capabilities_and_ipc"]["ap_0x2044_1639_high_speed_iris"] == 0
    assert res["capabilities_and_ipc"]["ap_0x2044_0127_zoom_dir"] == 0


def test_sigma_p2a_p2b_recommended_pair_full_afc_async(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=_get_edits("P2a+P2b")),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["init"]["lens_model_id"] == "0xc001"
    assert res["capabilities_and_ipc"]["cmd5f_drive_freq_sent"] == 480
    assert res["capabilities_and_ipc"]["clamped_target_0xa4adee"] == "0xb800"
    cmd43_evs = [ev for ev in res["afc_loop"]["drive_events"] if ev["cmd"] == 0x43]
    assert len(cmd43_evs) == 1
    assert cmd43_evs[0]["target"] == 0xB800
    assert cmd43_evs[0]["ext_flag"] is True


def test_sigma_p3_alone_restores_cmd06_field41_feedback(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P3_cmd06_afc_feedback"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["afc_loop"]["field_0x41_secondary_pos"] == "0x4055"
    assert res["afc_loop"]["field_0x41_seq_bits_0xa5f958"] == 2
    # Other cmd 0x06 fields (0x40, 0x42, 0x43, 0x44) remain sanitized!
    assert "0x44" in res["afc_loop"]["sanitized_vsync_fields"]


def test_sigma_p4_local_z_proxy_preserves_global_z_flag(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P4_local_z_proxy_cmd_filter"].to_raw_edits()),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["init"]["z_flag"] == 1
    assert res["init"]["lens_model_id"] == "0xc001"
    assert len(res["init"]["supported_cmds_hi"]) == 34  # broader than P2a's 13
    assert res["ec_packets"]["cmd28_mid_18_20_after"] == "000000000000000000"  # other Z gates intact


# ===========================================================================
# 5. Group F Safe Compatibility Fallback Under EVERY Patch
# ===========================================================================
@pytest.mark.parametrize("variant", ALL_PATCH_VARIANTS)
def test_group_f_unsupported_lens_safe_fallback_under_every_patch(cp_bytes: bytes, variant: str):
    res = AFCSessionHarness(
        make_legacy_3p_unsupported_profile(),
        SessionConfig(patches=_get_edits(variant)),
        cp_bytes=cp_bytes,
    ).run_full_session()
    # Unsupported lens NEVER gets sent async commands 0x41/0x43/0x49/0x5f!
    assert res["init"]["supported_cmds_hi"] == ["0x4b", "0x4c"]
    assert res["capabilities_and_ipc"]["can_pos_cycle_0xa98ace"] == 0
    assert res["capabilities_and_ipc"]["can_async_bl_0xa98b02"] == 0
    assert res["capabilities_and_ipc"]["can_cmd43_0xa98b88"] == 0
    assert res["capabilities_and_ipc"]["pos_cycle_sent"] is False
    assert res["capabilities_and_ipc"]["cmd5f_drive_freq_sent"] is None
    assert res["capabilities_and_ipc"]["clamped_target_0xa4adee"] == "0x7fff"
    # Safely falls back to legacy sync 0x1d & 0x3c with ZERO bus errors/NACKs!
    assert res["afc_loop"]["error_events"] == []
    drive_cmds = [ev["cmd"] for ev in res["afc_loop"]["drive_events"]]
    assert drive_cmds == [0x1D, 0x3C]


# ===========================================================================
# 6. Controlled Counterfactual Causality (Groups C, D, Identity & Cap Swaps)
# ===========================================================================
def test_counterfactual_groups_c_d_and_swaps(cp_bytes: bytes, baseline_sony: dict, baseline_sigma: dict):
    # Group C: Sigma params + ONLY LensModelID -> 0x813c
    c_prof = copy.deepcopy(make_sigma_modern_profile())
    c_prof.lens_model_id = 0x813C
    res_c = AFCSessionHarness(c_prof, SessionConfig(), cp_bytes=cp_bytes).run_full_session()
    assert res_c["init"]["z_flag"] == 0
    assert res_c["capabilities_and_ipc"] == baseline_sony["capabilities_and_ipc"]

    # Group D: Sigma params + real ID 0xC001 + ONLY ctx[0x17]=2 (Z=0)
    res_d = AFCSessionHarness(
        make_sigma_modern_profile(), SessionConfig(override_ctx17=2), cp_bytes=cp_bytes
    ).run_full_session()
    assert res_d["init"]["lens_model_id"] == "0xc001"
    assert res_d["init"]["z_flag"] == 0
    # ALL 17 Z-Flag-gated AF-C / capability metrics match Sony Group A identically!
    d_non_breathing = {
        k: v for k, v in res_d["capabilities_and_ipc"].items()
        if k not in ("ap_0x2044_2779_breathing", "ap_0x20a4_breathing_ready")
    }
    a_non_breathing = {
        k: v for k, v in baseline_sony["capabilities_and_ipc"].items()
        if k not in ("ap_0x2044_2779_breathing", "ap_0x20a4_breathing_ready")
    }
    assert d_non_breathing == a_non_breathing
    # Meanwhile 0xa91da8 (Breathing Comp) checks P[0x2c] < 0xC0 directly (independent of Z-Flag!),
    # proving Group D preserves real LensModelID 0xC001 without spoofing!
    assert res_d["capabilities_and_ipc"]["ap_0x2044_2779_breathing"] == 0
    assert res_d["capabilities_and_ipc"]["ap_0x20a4_breathing_ready"] == 0

    # Swap S1a: Sony capabilities + Sigma ID 0xC001 -> degrades identically to Group B!
    s1a = copy.deepcopy(make_sony_gm_profile())
    s1a.lens_model_id = 0xC001
    res_s1a = AFCSessionHarness(s1a, SessionConfig(), cp_bytes=cp_bytes).run_full_session()
    assert res_s1a["init"]["z_flag"] == 1
    assert res_s1a["capabilities_and_ipc"] == baseline_sigma["capabilities_and_ipc"]

    # Swap S2a: Sony ID 0x813c + Legacy unsupported capabilities -> stays Z=0 but safely uses sync!
    s2a = copy.deepcopy(make_legacy_3p_unsupported_profile())
    s2a.lens_model_id = 0x813C
    res_s2a = AFCSessionHarness(s2a, SessionConfig(), cp_bytes=cp_bytes).run_full_session()
    assert res_s2a["init"]["z_flag"] == 0
    assert res_s2a["capabilities_and_ipc"]["can_async_bl_0xa98b02"] == 0
    assert [ev["cmd"] for ev in res_s2a["afc_loop"]["drive_events"]] == [0x1D, 0x3C]


# ===========================================================================
# 7. AF-S / AF-C / DMF / MF Switching & Lens Attach/Detach Lifecycle
# ===========================================================================
@pytest.mark.parametrize("af_mode", ["AF-S", "AF-C", "DMF", "MF"])
def test_af_mode_switching_under_p2a_p2b(cp_bytes: bytes, af_mode: str):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(af_mode=af_mode, patches=_get_edits("P2a+P2b")),
        cp_bytes=cp_bytes,
    ).run_full_session()
    ipc_2004 = [m for m in res["afc_loop"]["ap_cp_ipc"] if m["ipc_cmd"] == "0x2004"][-1]
    focus_cmds = [ev["cmd"] for ev in res["afc_loop"]["drive_events"] if ev["cmd"] in (0x1D, 0x3C, 0x43, 0x49)]
    if af_mode == "MF":
        assert focus_cmds == []
        assert ipc_2004["af_lockstate"] == "AF_LOCKSTATE_CLEAR"
    else:
        assert focus_cmds == [0x43, 0x49]
        assert ipc_2004["af_lockstate"] == "AF_LOCKSTATE_CMP"


def test_lens_init_detach_reattach_lifecycle(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(simulate_detach_reattach=True, patches=_get_edits("P2a+P2b")),
        cp_bytes=cp_bytes,
    ).run_full_session()
    assert res["detach_reject_verified"] is True


# ===========================================================================
# 8. Focus Command / Parameter Boundaries, Seq Wrap & PosCycle 6-ID Whitelist
# ===========================================================================
def test_focus_range_clamp_boundaries_0xa4adee_0xa4ae1a(cp_bytes: bytes):
    h = AFCSessionHarness(make_sigma_modern_profile(), SessionConfig(), cp_bytes=cp_bytes)
    h.run_init_handshake()
    # Unpatched Z=1 -> P[0x160] bit 7 == 0 -> clamps to [0, 0x7FFF]
    assert h.emu.call(0xA4ADEE, r0=0, r1=0xFFFFFFFF) == 0  # -1 -> 0
    assert h.emu.call(0xA4ADEE, r0=0, r1=0x00007FFF) == 0x7FFF
    assert h.emu.call(0xA4ADEE, r0=0, r1=0x00008000) == 0x7FFF
    assert h.emu.call(0xA4AE1A, r0=0x0000FFFF) == 0x7FFF

    # Patched P2b -> P[0x160] bit 7 == 1 -> full [0, 0xFFFF]
    h2 = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()),
        cp_bytes=cp_bytes,
    )
    h2.run_init_handshake()
    assert h2.emu.call(0xA4ADEE, r0=0, r1=0xFFFFFFFF) == 0
    assert h2.emu.call(0xA4ADEE, r0=0, r1=0x00008000) == 0x8000
    assert h2.emu.call(0xA4ADEE, r0=0, r1=0x0000FFFF) == 0xFFFF
    assert h2.emu.call(0xA4AE1A, r0=0x00012345) == 0xFFFF


def test_velocity_drive_2bit_sequence_wrap(cp_bytes: bytes):
    h = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits()),
        cp_bytes=cp_bytes,
    )
    h.run_init_handshake()
    h.emu.write_bytes(ADDR_VEL_CTX, bytes(0x20))
    seqs = []
    for i in range(5):
        h.emu.call(0xA5BD24, r0=ADDR_VEL_CTX, r1=0x0200 + i, r2=1, r3=1, stack_args=(0x03,))
        seqs.append(h.emu.read_u8(ADDR_VEL_CTX + 0x14))
    assert seqs == [1, 2, 3, 0, 1]


def test_sony_6id_poscycle_whitelist_selector(cp_bytes: bytes):
    res_wl = AFCSessionHarness(make_sony_poscycle_whitelist_profile(), SessionConfig(), cp_bytes=cp_bytes).run_full_session()
    res_gm = AFCSessionHarness(make_sony_gm_profile(), SessionConfig(), cp_bytes=cp_bytes).run_full_session()
    assert res_wl["capabilities_and_ipc"]["pos_cycle_sony_6id_wl"] == 1
    assert res_wl["capabilities_and_ipc"]["pos_cycle_interval"] == 1
    assert res_gm["capabilities_and_ipc"]["pos_cycle_sony_6id_wl"] == 0
    assert res_gm["capabilities_and_ipc"]["pos_cycle_interval"] == 2


# ===========================================================================
# 9. Iris Control & ROM Schema Verification (cmd 0x05 / 0x06)
# ===========================================================================
def test_iris_code_preserved_across_all_patches(cp_bytes: bytes):
    for variant in ALL_PATCH_VARIANTS:
        prof = make_sigma_modern_profile()
        prof.initial_iris_code = 0x1234
        h = AFCSessionHarness(prof, SessionConfig(patches=_get_edits(variant)), cp_bytes=cp_bytes)
        h.run_init_handshake()
        h.run_ec_packets()
        assert h.emu.read_u16(ADDR_EC_RING) == 0x1234


def test_rom_cmd05_cmd06_schema_tables_match(cp_bytes: bytes):
    # Verify exact 2-byte (field_id, length) ROM schema tables at 0x1206dfd (cmd 0x05) & 0x1206e7f (cmd 0x06)
    off05 = 0x1206DFD - CP_BASE
    for idx, (fid, expected_len) in enumerate(sorted(CMD05_FIELD_LENS.items())):
        assert cp_bytes[off05 + idx * 2] == fid
        assert cp_bytes[off05 + idx * 2 + 1] == expected_len
    off06 = 0x1206E7F - CP_BASE
    for idx, (fid, expected_len) in enumerate(sorted(CMD06_FIELD_LENS.items())):
        assert cp_bytes[off06 + idx * 2] == fid
        assert cp_bytes[off06 + idx * 2 + 1] == expected_len
    assert cp_bytes[off06 + len(CMD06_FIELD_LENS) * 2] == 0x80
    assert sum(CMD05_FIELD_LENS.values()) == 225
    assert sum(CMD06_FIELD_LENS.values()) == 128


# ===========================================================================
# 10. Abnormal Responses, Checksum Errors, Timeouts & AP/CP IPC Stability
# ===========================================================================
def test_lif_wire_framing_error_detection():
    payload = bytes([0x43, 0x00, 0x00, 0xB8, 0x00, 0x00, 0x00, 0x01, 0x80, 0x00, 0x01, 0x00])
    frame = encode_lif_frame(payload, flags=0x01, opaque=0x02)
    ok, dec, reason = decode_lif_frame(frame)
    assert ok and dec == payload and reason == "ok"

    # Corrupt checksum
    bad_csum = bytearray(frame)
    bad_csum[-2] ^= 0x01
    ok2, _, r2 = decode_lif_frame(bytes(bad_csum))
    assert not ok2 and "checksum_mismatch" in r2

    # Bad delimiter
    bad_delim = bytearray(frame)
    bad_delim[-1] = 0x00
    ok3, _, r3 = decode_lif_frame(bytes(bad_delim))
    assert not ok3 and r3 == "bad_framing_delimiters"

    # Truncated frame
    ok4, _, r4 = decode_lif_frame(frame[:4])
    assert not ok4 and r4 == "frame_too_short"


@pytest.mark.parametrize("fault_kind", ["checksum", "timeout", "nack"])
def test_abnormal_response_and_timeout_handling(cp_bytes: bytes, fault_kind: str):
    prof = make_sigma_modern_profile()
    if fault_kind == "checksum":
        prof.inject_bad_checksum = True
    elif fault_kind == "timeout":
        prof.inject_timeout = True
    else:
        prof.inject_nack_status = 0xEE

    res = AFCSessionHarness(
        prof, SessionConfig(patches=_get_edits("P2a+P2b")), cp_bytes=cp_bytes
    ).run_full_session()
    assert len(res["afc_loop"]["error_events"]) > 0
    ipc_2004 = [m for m in res["afc_loop"]["ap_cp_ipc"] if m["ipc_cmd"] == "0x2004"][-1]
    assert ipc_2004["af_lockstate"] == "AF_LOCKSTATE_ALERT"


def test_ap_cp_ipc_stability_under_recommended_patch(cp_bytes: bytes):
    res = AFCSessionHarness(
        make_sigma_modern_profile(),
        SessionConfig(patches=_get_edits("P2a+P2b")),
        cp_bytes=cp_bytes,
    ).run_full_session()
    ipc = res["afc_loop"]["ap_cp_ipc"]
    cmds = [m["ipc_cmd"] for m in ipc]
    assert cmds == ["0x2044", "0x20a4", "0x4020", "0x2004"]
    assert ipc[0]["props"] == {
        "0x1639_high_speed_iris": 0,
        "0x2779_breathing_support": 0,
        "0x0127_zoom_ring_dir": 0,
    }
    assert ipc[1]["breathing_data_ready"] == 0
    assert ipc[3]["af_lockstate"] == "AF_LOCKSTATE_CMP"
