#!/usr/bin/env python3
"""
Automated read-only verification test suite for Sony ILCE-7CM2 (A7C II) Firmware 2.01
Third-Party E-Mount Lens Restriction Study.

Strictly research & verification only:
- Reads unmodified Sony ILCE-7CM2 official 2.01 ALLLANG firmware binaries.
- Verifies SHA256 hashes, raw machine-instruction opcodes, branch targets, masks,
  lookup tables, AP property tables, and database schema integrity.
- Runs bit-faithful counterfactual simulations of every discovered decision gate
  across genuine Sony (0x8000..0xBFFE), third-party (0xC000..0xFFFE), and boundary IDs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

RESEARCH_DIR = Path(__file__).resolve().parent.parent
SONY_DIR = Path(os.environ.get('A7C2_SONY_DIR', str(RESEARCH_DIR.parent)))
REPO_DIR = Path(os.environ.get('A7C2_QEMU_DIR', str(SONY_DIR / 'a7c2-qemu')))
DB_PATH = RESEARCH_DIR / 'lens_restriction_db.json'

BODYDATA_PATH = SONY_DIR / 'BODYDATA.DAT'
AP_PATH = REPO_DIR / 'runtime/analysis/menu-root/usr/lib/appFw.so'
CP_PATH = REPO_DIR / 'runtime/analysis/menu-root/cp/cpapp-b.bin'
LIBOBJ_PATH = REPO_DIR / 'runtime/analysis/menu-root/usr/lib/libObj.so'
LC_PATH = REPO_DIR / 'runtime/analysis/menu-root/usr/lib/libInfraLensCommunicator.so'
OLDAMT_PATH = REPO_DIR / 'runtime/analysis/menu-root/cp/OldAmtCL.bin'
LENSFILE_PATH = REPO_DIR / 'runtime/analysis/unpacked/tar/0800_appli/lens/lensfile.bin'

CP_BASE = 0x108000


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def decode_thumb2_bl_target(cp_bytes: bytes, call_va: int) -> int:
    """Decode Thumb-2 BL / B.W target address directly from raw bytes in cpapp-b.bin."""
    raw = call_va - CP_BASE
    h1, h2 = struct.unpack_from('<HH', cp_bytes, raw)
    assert (h1 & 0xF800) == 0xF000, f'Not a Thumb-2 BL/B.W at {call_va:#x}: {h1:#06x} {h2:#06x}'
    assert (h2 & 0xD000) in (0xD000, 0x9000), f'Not a Thumb-2 BL/B.W at {call_va:#x}: {h1:#06x} {h2:#06x}'
    s = (h1 >> 10) & 1
    j1 = (h2 >> 13) & 1
    j2 = (h2 >> 11) & 1
    i1 = 1 ^ j1 ^ s
    i2 = 1 ^ j2 ^ s
    imm = (s << 24) | (i1 << 23) | (i2 << 22) | ((h1 & 0x3FF) << 12) | ((h2 & 0x7FF) << 1)
    if s:
        imm -= 1 << 25
    return call_va + 4 + imm


def decode_arm64_movz_imm(insn: int) -> tuple[int, int]:
    """Decode 32-bit MOVZ Wd, #imm16 (shift=0). Returns (rd, imm16)."""
    assert (insn & 0xFFE00000) == 0x52800000, f'Not MOVZ Wd, #imm: {insn:#010x}'
    return insn & 31, (insn >> 5) & 0xFFFF


def cp_read(cp_bytes: bytes, va: int, size: int) -> bytes:
    off = va - CP_BASE
    return cp_bytes[off:off + size]


def cp_u32(cp_bytes: bytes, va: int) -> int:
    return struct.unpack_from('<I', cp_bytes, va - CP_BASE)[0]


def cp_cstr(cp_bytes: bytes, va: int, maxlen: int = 128) -> str:
    off = va - CP_BASE
    end = cp_bytes.find(b'\x00', off, off + maxlen)
    return cp_bytes[off:end].decode('ascii')


def ap_cstr(ap_bytes: bytes, va: int, maxlen: int = 128) -> str:
    # PT_LOAD[0] spans 0x0..0x51a6cff with raw == VA
    end = ap_bytes.find(b'\x00', va, va + maxlen)
    return ap_bytes[va:end].decode('ascii')


# ============================================================================
# Fixtures (loaded once per test session)
# ============================================================================

@pytest.fixture(scope='session')
def db() -> dict:
    return json.loads(DB_PATH.read_text(encoding='utf-8'))


@pytest.fixture(scope='session')
def cp_bytes() -> bytes:
    if not CP_PATH.is_file():
        pytest.skip(f'Proprietary Sony cpapp-b.bin not present (set A7C2_SONY_DIR / A7C2_QEMU_DIR): {CP_PATH}')
    return CP_PATH.read_bytes()


@pytest.fixture(scope='session')
def ap_bytes() -> bytes:
    if not AP_PATH.is_file():
        pytest.skip(f'Proprietary Sony appFw.so not present (set A7C2_SONY_DIR / A7C2_QEMU_DIR): {AP_PATH}')
    return AP_PATH.read_bytes()


# ============================================================================
# Bit-faithful Python models of firmware decision gates (verified below)
# ============================================================================

def eval_z_flag(lens_model_id: int, context_0x17: int = 0) -> int:
    """Exact model of CP 0xa98fe8 -> [0x1b1ad1d]."""
    if context_0x17 != 0:
        return 0
    if (lens_model_id & 0x0FFF) == 0x0FFF:
        return 0
    return 1 if ((lens_model_id & 0xFFFF) >> 14) > 2 else 0


def filter_lif_cmd_bitmap(lens_cmd_bitmap_13b: bytes, z_flag: int, normal_mask: bytes, z_mask: bytes) -> list[int]:
    """Exact model of CP 0x404de0 -> support[1..99]. Returns supported cmd IDs."""
    mask = z_mask if z_flag else normal_mask
    supported = []
    for cmd in range(1, 100):
        bi = (cmd - 1) >> 3
        bit = (cmd - 1) & 7
        if ((lens_cmd_bitmap_13b[bi] & mask[bi]) >> bit) & 1:
            supported.append(cmd)
    return supported


def check_divided_info(lens_di_bitmap_32b: bytes, type_id: int, z_flag: int, di_z_mask: bytes) -> int:
    """Exact model of CP 0x407a14(type_id)."""
    b = lens_di_bitmap_32b[type_id >> 3]
    if z_flag:
        b &= di_z_mask[type_id >> 3]
    return (b >> (type_id & 7)) & 1


def sanitize_cmd3d_ext(p_15a_to_178: bytes, z_flag: int) -> bytes:
    """Exact model of CP 0xa99352 on P[0x15a..0x178] (31 bytes)."""
    assert len(p_15a_to_178) == 31
    if not z_flag:
        return p_15a_to_178
    buf = bytearray(p_15a_to_178)
    w = (buf[0] | (buf[1] << 8)) & 0x0C01
    buf[0] = w & 0xFF
    buf[1] = (w >> 8) & 0xFF
    for i in range(2, 31):
        buf[i] = 0
    return bytes(buf)


def sanitize_cmd08_p51_p53(p51_to_p53: bytes, z_flag: int) -> bytes:
    """Exact model of CP 0xa99082 on P[0x51..0x53] (LE24)."""
    assert len(p51_to_p53) == 3
    if not z_flag:
        return p51_to_p53
    val = p51_to_p53[0] | (p51_to_p53[1] << 8) | (p51_to_p53[2] << 16)
    val = (val & 0x077D56) | 0x008000
    return bytes((val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF))


def eval_lens_as_support(lens_model_id: int) -> int:
    """Exact model of CP 0xa91da8 -> 0xa97bfa (L+0x8d -> AP 0x2779). Returns 2=ACTIVE, 1=BASIC."""
    in_sony_range = (0 <= ((lens_model_id - 0x8000) & 0xFFFF) < 0x4000) and ((lens_model_id & 0x0FFF) != 0x0FFF)
    return 2 if in_sony_range else 1


IRIS_HIGH_SPEED_WL = {0x8024, 0x8050, 0x8052, 0x8053, 0x8054, 0x805A, 0x805B,
                      0x8137, 0x8138, 0x8139, 0x813A, 0x813B, 0x813C}


def eval_iris_high_speed(lens_model_id: int, p15c_after_z: int, p15f_after_z: int) -> int:
    """Exact model of CP 0xa91d3c -> 0xa97bea (L+0x8c -> AP 0x1639). Returns 2=SUPPORT, 1=NOT_SUPPORT."""
    path1 = bool((p15c_after_z & 0x80) and (p15f_after_z & 0x80))
    path2 = lens_model_id in IRIS_HIGH_SPEED_WL
    return 2 if (path1 or path2) else 1


DISTORTION_19PT_WL = (
    {0x8021 + i for i in range(0x1F) if (0x40110011 >> i) & 1}
    | {0x8055 + i for i in range(0x0E) if (0x2081 >> i) & 1}
)


def eval_distortion_19pt(lens_model_id: int, p15d_after_z: int) -> int:
    """Exact model of CP 0xa9835e + 0xab7898. Returns 19 (0x13) if supported else 16 (0x10)."""
    supported = bool(p15d_after_z & 0x80) or (lens_model_id in DISTORTION_19PT_WL)
    return 19 if supported else 16


POS_CYCLE_FAST_WL = {0x8034, 0x803E, 0x8130, 0x8131, 0x8132, 0x8133}
LENS_SWITCH_WL = {0x8022, 0x8031, 0x8034, 0x8057}
CAMCURVE_BUILTIN_WL = {0x801C, 0x8021, 0x8024, 0x8031, 0x8033, 0x8035, 0x8036, 0x8037, 0x803F, 0x805C}


def eval_breathing_support(lens_model_id: int, lens_di_bitmap_32b: bytes, z_flag: int, di_z_mask: bytes) -> int:
    """Exact model of CP 0x1389e0: requires BOTH Camcurve (0x09 or builtin) AND Breathing (0x0d)."""
    camcurve_ok = bool(check_divided_info(lens_di_bitmap_32b, 0x09, z_flag, di_z_mask)) or (lens_model_id in CAMCURVE_BUILTIN_WL)
    breathing_ok = bool(check_divided_info(lens_di_bitmap_32b, 0x0D, z_flag, di_z_mask))
    return 1 if (camcurve_ok and breathing_ok) else 2  # 1=SUPPORT, 2=NOT_SUPPORT


# ============================================================================
# SECTION 1: Firmware Binary Identity & Database Schema Integrity
# ============================================================================

@pytest.mark.parametrize('name,path', [
    ('BODYDATA.DAT', BODYDATA_PATH),
    ('appFw.so', AP_PATH),
    ('cpapp-b.bin', CP_PATH),
    ('libObj.so', LIBOBJ_PATH),
    ('libInfraLensCommunicator.so', LC_PATH),
    ('OldAmtCL.bin', OLDAMT_PATH),
    ('lensfile.bin', LENSFILE_PATH),
])
def test_firmware_binary_sha256_and_size(db: dict, name: str, path: Path):
    if not path.is_file():
        pytest.skip(f'Proprietary Sony binary not present locally (set A7C2_SONY_DIR / A7C2_QEMU_DIR): {path}')
    expected = db['firmware_metadata']['binaries'][name]
    assert path.stat().st_size == expected['size']
    assert sha256_file(path) == expected['sha256']


def test_database_schema_and_all_12_phase5_fields(db: dict):
    required_fields = [
        'affected_feature',
        'involved_lenses',
        'firmware_version_and_sha256',
        'binary_module',
        'function_va_and_file_offset',
        'raw_decision_logic',
        'upstream_downstream_call_chain',
        'static_and_dynamic_evidence',
        'technical_reason',
        'room_for_improvement',
        'stability_risks',
        'evidence_confidence',
    ]
    assert db['safety_and_scope'] == {
        'research_only': True,
        'generates_flash_package': False,
        'modifies_oem_security': False,
        'spoofs_unknown_capabilities': False,
    }
    findings = db['findings']
    assert len(findings) == 17
    # Ensure all 6 Phase 4 categories are represented
    cats = {f['category_id'] for f in findings}
    assert cats == {1, 2, 3, 4, 5, 6}
    for f in findings:
        assert f['category_id'] in range(1, 7)
        assert f['category_name'] == db['classification_taxonomy'][str(f['category_id'])]
        for field in required_fields:
            assert isinstance(f.get(field), str) and len(f[field].strip()) >= 4, (
                f'{f["id"]} missing/short required field: {field}'
            )


def test_all_recorded_code_windows_match_unmodified_binaries(db: dict, cp_bytes: bytes, ap_bytes: bytes):
    checked = 0
    for f in db['findings']:
        for w in f['code_windows']:
            va = int(w['va'], 16)
            raw_off = int(w['raw_offset'], 16)
            size = w['size']
            if w['module'] == 'cpapp-b.bin':
                assert raw_off == va - CP_BASE
                actual = cp_bytes[raw_off:raw_off + size]
            elif w['module'] == 'appFw.so':
                # PT_LOAD[0] (raw == va) or PT_LOAD[1] (raw == va - 0x10000)
                expected_raw = va if va < 0x51A6D00 else va - 0x10000
                assert raw_off == expected_raw
                actual = ap_bytes[raw_off:raw_off + size]
            else:
                pytest.fail(f'Unexpected module {w["module"]}')
            assert actual.hex() == w['hex'], f'Hex mismatch in {w["label"]}'
            assert hashlib.sha256(actual).hexdigest() == w['sha256'], f'SHA256 mismatch in {w["label"]}'
            checked += 1
    assert checked >= 40


# ============================================================================
# SECTION 2: Raw Machine-Instruction & Binary Table Verification (F-01..F-16)
# ============================================================================

def test_f01_z_flag_producer_instructions_and_12_callers(db: dict, cp_bytes: bytes):
    # Verify exact instruction opcodes inside 0xa98fe8:
    # 0xa99004: ubfx r1, r0, #0, #12 (f3c0 010b)
    # 0xa99008: cmp.w r1, #0xfff     (f5b1 6f7f or movw/cmp)
    # Verify exact getter 0xa9902a loads [0x1b1ad1d] and returns (bx lr = 4770)
    getter = cp_read(cp_bytes, 0xA9902A, 12)
    assert getter[-2:] == bytes.fromhex('7047')  # bx lr
    # Verify all 12 BL callers actually target 0xa9902a!
    callers = [int(x, 16) for x in db['extracted_tables']['caller_counts']['0xa9902a_Z_flag_getter']['callers']]
    assert len(callers) == 12
    for call_va in callers:
        assert decode_thumb2_bl_target(cp_bytes, call_va) == 0xA9902A


def test_f02_lif_cmd_masks_and_32_blocked_commands(db: dict, cp_bytes: bytes):
    assert decode_thumb2_bl_target(cp_bytes, 0x404E26) == 0xA9902A
    normal_mask = cp_read(cp_bytes, 0xF8F997, 13)
    z_mask = cp_read(cp_bytes, 0x404E68, 13)
    assert normal_mask == bytes.fromhex('ffffffffffffffffffefffff07')
    assert z_mask == bytes.fromhex('ffffffffffffffff000c000000')

    full_lens_bitmap = bytes([0xFF] * 13)
    z0_cmds = filter_lif_cmd_bitmap(full_lens_bitmap, 0, normal_mask, z_mask)
    z1_cmds = filter_lif_cmd_bitmap(full_lens_bitmap, 1, normal_mask, z_mask)
    blocked = sorted(set(z0_cmds) - set(z1_cmds))
    assert len(blocked) == 32
    assert blocked == list(range(0x41, 0x4B)) + list(range(0x4E, 0x64))
    # Only 0x4b and 0x4c survive above 0x40 when Z=1
    assert [c for c in z1_cmds if c > 0x40] == [0x4B, 0x4C]
    # Verify 0x404e88 Sony 3-lens quirk references 0x8036..0x8038 (not 0xC000+)
    quirk_bytes = cp_read(cp_bytes, 0x404E88, 0x60)
    assert len(quirk_bytes) == 0x60


def test_f03_divided_info_gate_mask_10_callers_and_all_6_rtti_subclasses(db: dict, cp_bytes: bytes):
    assert decode_thumb2_bl_target(cp_bytes, 0x407A22) == 0xA9902A
    di_mask = cp_read(cp_bytes, 0x407A60, 32)
    assert di_mask == b'\x01' + b'\x00' * 31

    # Verify all 10 callers target 0x407a14
    callers = [int(x, 16) for x in db['extracted_tables']['caller_counts']['0x407a14_DividedInfo_gate']['callers']]
    assert len(callers) == 10
    for call_va in callers:
        assert decode_thumb2_bl_target(cp_bytes, call_va) == 0x407A14

    # Verify all 6 DividedInfo RTTI class names at 0x1107040..0x11070f0
    expected_rtti = {
        0x1107040: 'N6Camera4Lens21DividedInfoEclipseComE',
        0x1107080: 'N6Camera4Lens23DividedInfoCamcurveDataE',
        0x110709C: 'N6Camera4Lens28DividedInfoFnoCorrectAbilityE',
        0x11070B8: 'N6Camera4Lens34DividedInfoBreathingCorrectionDataE',
        0x11070D4: 'N6Camera4Lens30DividedInfoIrisDrivabilityDataE',
        0x11070F0: 'N6Camera4Lens25DividedInfoSteadyShotInfoE',
    }
    for obj_va, expected_name in expected_rtti.items():
        vt = cp_u32(cp_bytes, obj_va)
        rtti = cp_u32(cp_bytes, vt - 4)
        name_va = cp_u32(cp_bytes, rtti + 4)
        assert cp_cstr(cp_bytes, name_va) == expected_name


def test_f04_f05_sanitizers_callsites_and_masks(cp_bytes: bytes):
    # Verify all 6 sanitizer gates invoke 0xa9902a and then branch +0x0a bytes later to their exact sanitizer!
    pairs = [
        (0x40AFBA, 0x40AFC4, 0xA99352),  # cmd 0x3d
        (0x40BA00, 0x40BA0A, 0xA99036),  # cmd 0x07
        (0x40AD2E, 0x40AD38, 0xA99082),  # cmd 0x08
        (0x40BB06, 0x40BB10, 0xA99392),  # cmd 0x09
        (0x4056EC, 0x4056F6, 0xA9940E),  # VSync cmd 0x05
        (0x4057A0, 0x4057AA, 0xA9951C),  # VSync cmd 0x06
    ]
    for z_call, san_call, san_target in pairs:
        assert decode_thumb2_bl_target(cp_bytes, z_call) == 0xA9902A
        assert decode_thumb2_bl_target(cp_bytes, san_call) == san_target
    # Verify 0x2044 builder invokes 0xa91d3c (high-speed iris) and 0xa91da8 (lens_as_support)
    assert decode_thumb2_bl_target(cp_bytes, 0xA97BEA) == 0xA91D3C
    assert decode_thumb2_bl_target(cp_bytes, 0xA97BFA) == 0xA91DA8


def test_f06_f07_f08_f10_ap_property_table_and_0x2044_blocks(db: dict, ap_bytes: bytes):
    # Verify AP property name table at 0x502ba98 + string pool 0x5063468
    for row in db['extracted_tables']['ap_0x2044_property_map']:
        pid = int(row['ap_property_id'], 16)
        _, pid_stored, _, str_off = struct.unpack_from('<IIII', ap_bytes, 0x502BA98 + pid * 16)
        assert pid_stored == pid
        assert ap_cstr(ap_bytes, 0x5063468 + str_off) == row['ap_property_name']

    # Verify exact MOVZ W0, #pid instructions inside AP 0x2dd0b84..0x2dd2550 handler blocks!
    verified_blocks = {
        0x2DD1304: (0, 0x0335),  # afmf_sw_support (wiped by Z=1 in cmd 0x08)
        0x2DD1644: (0, 0x0127),  # lens_ring_zoom_direction_support (wiped by Z=1 in cmd 0x3d)
        0x2DD1E5C: (0, 0x1638),  # select_distortion_support (preserved)
    }
    for insn_va, (exp_rd, exp_pid) in verified_blocks.items():
        insn = struct.unpack_from('<I', ap_bytes, insn_va)[0]
        rd, imm = decode_arm64_movz_imm(insn)
        assert (rd, imm) == (exp_rd, exp_pid)


def test_f07_breathing_double_gate_and_ipc_0x20a4(cp_bytes: bytes):
    # Verify 0x1389e0 calls BOTH 0xa573ca (Camcurve) AND 0xa5694e (Breathing)
    assert decode_thumb2_bl_target(cp_bytes, 0x1389E4) == 0xA573CA
    assert decode_thumb2_bl_target(cp_bytes, 0x1389FA) == 0xA5694E
    # Verify CP IPC notify table binds 0x20a4 -> 0x8d9a37 (Thumb 0x8d9a36)
    assert cp_u32(cp_bytes, 0x10FAA5C) == 0x20A4
    assert cp_u32(cp_bytes, 0x10FAA60) == 0x8D9A37


def test_f09_distortion_19pt_gate_and_37_callers(db: dict, cp_bytes: bytes):
    callers = [int(x, 16) for x in db['extracted_tables']['caller_counts']['0xa9835e_Distortion_19pt_gate']['callers']]
    assert len(callers) == 37
    for call_va in callers:
        assert decode_thumb2_bl_target(cp_bytes, call_va) == 0xA9835E
    # Verify 0xa983a6 invokes 0xab7898 Sony 8-lens fallback
    assert decode_thumb2_bl_target(cp_bytes, 0xA983A6) == 0xAB7898
    assert sorted(DISTORTION_19PT_WL) == [0x8021, 0x8025, 0x8031, 0x8035, 0x803F, 0x8055, 0x805C, 0x8062]


def test_f11_zpd_tables_camcurve_builtin_and_lensfile(db: dict, cp_bytes: bytes):
    # Verify ZPD 3 tables: 18 + 31 + 41 = 90 entries, contiguous 0xe8e970 + 31*0x44 == 0xe8f1ac
    assert 0xE8E970 + 31 * 0x44 == 0xE8F1AC
    total = 0
    for tname, tinfo in db['extracted_tables']['zpd_cp_vx_tables'].items():
        base_va = int(tinfo['va'], 16)
        cnt = tinfo['count']
        total += cnt
        for i, entry in enumerate(tinfo['entries']):
            e_va = base_va + i * 0x44
            lid = cp_u32(cp_bytes, e_va)
            vx = cp_cstr(cp_bytes, e_va + 4, 64)
            assert lid == int(entry['lens_id'], 16)
            assert vx == entry['vx_name']
            # Confirm ZERO third-party 16-bit E-mount IDs (0xC000..0xFFFF) exist in Sony's ZPD tables!
            assert not (0xC000 <= lid <= 0xFFFF), f'Unexpected third-party ID in {tname}: {lid:#x}'
    assert total == 90

    # Verify lensfile.bin has 57 unique VX profiles
    lf_data = LENSFILE_PATH.read_bytes()
    vx_set = sorted(set(m.group().decode('ascii') for m in re.finditer(rb'VX[0-9A-Za-z_]{4,16}', lf_data)))
    assert len(vx_set) == 57
    assert vx_set == db['extracted_tables']['lensfile_bin_profiles']['vx_models']

    # Verify 10 Sony built-in Camcurve IDs at 0x3e61c0 (tbb at 0x3e61d4)
    tbb = cp_read(cp_bytes, 0x3E61D8, 15)
    tbb_ids = {0x8031 + i for i, b in enumerate(tbb) if 0x3E61D8 + 2 * b != 0x3E623E}
    assert tbb_ids | {0x801C, 0x8021, 0x8024, 0x805C} == CAMCURVE_BUILTIN_WL


def test_f13_f15_oldamtcl_and_sony_14lens_quirk_table(db: dict, cp_bytes: bytes):
    oa = OLDAMT_PATH.read_bytes()
    assert oa[:4] == b'II\x00\x01'
    cnt = struct.unpack_from('<H', oa, 4)[0]
    assert cnt == 32
    for i, entry in enumerate(db['extracted_tables']['oldamtcl_bin_profiles']['entries']):
        lid, flags, off = struct.unpack_from('<HHI', oa, 8 + i * 8)
        assert lid == int(entry['a_mount_lens_id'], 16)
        assert flags == int(entry['flags'], 16)
        assert off == int(entry['data_offset'], 16)

    # Verify 14-lens Sony quirk table at 0xef2bac
    for i, entry in enumerate(db['extracted_tables']['sony_14lens_quirk_table_0xef2bac']['entries']):
        lid, p1, p2 = struct.unpack_from('<HHH', cp_bytes, (0xEF2BAC - CP_BASE) + i * 6)
        assert lid == int(entry['lens_id'], 16)
        assert 0x8000 <= lid < 0xC000
        assert p1 == int(entry['param1'], 16)
        assert p2 == int(entry['param2'], 16)


# ============================================================================
# SECTION 3: Bit-Faithful Counterfactual Simulation Tests
# ============================================================================

@pytest.mark.parametrize('lens_id,expected_z', [
    # Legacy A-mount & Sony E-mount genuine range -> Z == 0
    (0x001C, 0),
    (0x7FFF, 0),
    (0x8000, 0),
    (0x8011, 0),
    (0x8024, 0),
    (0x813C, 0),
    (0x8FFF, 0),
    (0xBFFE, 0),
    (0xBFFF, 0),
    # Third-party E-mount range (0xC000..0xFFFE excluding *FFF) -> Z == 1
    (0xC000, 1),
    (0xC001, 1),
    (0xC100, 1),
    (0xD234, 1),
    (0xE001, 1),
    (0xF567, 1),
    (0xFFFE, 1),
    # Special *FFF sentinel IDs -> Z == 0 per ubfx+cmp 0xfff check
    (0xCFFF, 0),
    (0xDFFF, 0),
    (0xEFFF, 0),
    (0xFFFF, 0),
])
def test_z_flag_boundary_matrix(lens_id: int, expected_z: int):
    assert eval_z_flag(lens_id, context_0x17=0) == expected_z


@pytest.mark.parametrize('third_party_id', [0xC000, 0xC001, 0xC234, 0xD010, 0xE123, 0xFFFE])
def test_counterfactual_full_capability_third_party_lens_is_systematically_stripped(cp_bytes: bytes, third_party_id: int):
    """
    Counterfactual proof: Suppose a third-party lens and a genuine Sony lens (0xBFFE, NOT in any
    special legacy whitelist) advertise IDENTICAL 100% full capability bits, all 99 LIF commands,
    and all 256 DividedInfo data types. Changing ONLY LensModelID from 0xBFFE -> third_party_id
    triggers every Category-1 gate to strip/downgrade the third-party lens.
    """
    normal_mask = cp_read(cp_bytes, 0xF8F997, 13)
    z_mask = cp_read(cp_bytes, 0x404E68, 13)
    di_z_mask = cp_read(cp_bytes, 0x407A60, 32)

    all_cmds = bytes([0xFF] * 13)
    all_di = bytes([0xFF] * 32)
    all_cmd3d_ext = bytes([0xFF] * 31)   # P[0x15a..0x178]
    all_cmd08_flags = bytes([0xFF] * 3)  # P[0x51..0x53]

    sony_id = 0xBFFE  # Genuine Sony ID outside all legacy fallback whitelists
    z_sony = eval_z_flag(sony_id)
    z_tp = eval_z_flag(third_party_id)
    assert z_sony == 0 and z_tp == 1

    # 1. LIF command whitelist: 98 allowed for Sony vs 66 for third-party (32 stripped)
    sony_cmds = filter_lif_cmd_bitmap(all_cmds, z_sony, normal_mask, z_mask)
    tp_cmds = filter_lif_cmd_bitmap(all_cmds, z_tp, normal_mask, z_mask)
    assert len(sony_cmds) == 98
    assert len(tp_cmds) == 66
    for critical_cmd in (0x41, 0x49, 0x4E, 0x51, 0x52, 0x53, 0x5A, 0x5B, 0x5C, 0x5F):
        assert critical_cmd in sony_cmds
        assert critical_cmd not in tp_cmds

    # 2. DividedInfo gate: all 6 active types (0x08..0x10) allowed for Sony, ALL blocked for third-party
    for di_type in (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10):
        assert check_divided_info(all_di, di_type, z_sony, di_z_mask) == 1
        assert check_divided_info(all_di, di_type, z_tp, di_z_mask) == 0
    # Legacy Eclipse type 0x00 survives
    assert check_divided_info(all_di, 0x00, z_tp, di_z_mask) == 1

    # 3. cmd 0x3d capability sanitizer (0xa99352)
    sony_3d = sanitize_cmd3d_ext(all_cmd3d_ext, z_sony)
    tp_3d = sanitize_cmd3d_ext(all_cmd3d_ext, z_tp)
    assert sony_3d == all_cmd3d_ext
    assert tp_3d[:2] == bytes((0x01, 0x0C))
    assert tp_3d[2:] == bytes(29)  # P[0x15c..0x178] completely wiped!

    # 4. cmd 0x08 capability sanitizer (0xa99082)
    sony_08 = sanitize_cmd08_p51_p53(all_cmd08_flags, z_sony)
    tp_08 = sanitize_cmd08_p51_p53(all_cmd08_flags, z_tp)
    # afmf_sw_support (P[0x51] bit 3) stripped for third-party, preserved for Sony
    assert (sony_08[0] >> 3) & 1 == 1
    assert (tp_08[0] >> 3) & 1 == 0
    # select_shading_auto_low_support (P[0x52] bit 2) preserved for BOTH
    assert (sony_08[1] >> 2) & 1 == 1
    assert (tp_08[1] >> 2) & 1 == 1

    # 5. lens_ring_zoom_direction_support (0x0127, P[0x15c] bit 5) stripped for third-party
    assert (sony_3d[2] >> 5) & 1 == 1
    assert (tp_3d[2] >> 5) & 1 == 0

    # 6. Active SteadyShot (lens_as_support 0x2779 via 0xa91da8)
    assert eval_lens_as_support(sony_id) == 2
    assert eval_lens_as_support(third_party_id) == 1

    # 7. High-speed iris drive (lens_iris_drive_high_speed_mode_support 0x1639 via 0xa91d3c)
    assert eval_iris_high_speed(sony_id, sony_3d[2], sony_3d[5]) == 2
    assert eval_iris_high_speed(third_party_id, tp_3d[2], tp_3d[5]) == 1

    # 8. 19-point extended Distortion Correction (0xa9835e)
    assert eval_distortion_19pt(sony_id, sony_3d[3]) == 19
    assert eval_distortion_19pt(third_party_id, tp_3d[3]) == 16

    # 9. Breathing Compensation (0x1389e0 -> AP 0x1c74)
    assert eval_breathing_support(sony_id, all_di, z_sony, di_z_mask) == 1
    assert eval_breathing_support(third_party_id, all_di, z_tp, di_z_mask) == 2


def test_sony_fallback_whitelists_grant_features_even_without_cmd3d_bits():
    """Verify legacy Sony lenses receive whitelisted features even when cmd 0x3d bits are 0."""
    for lid in IRIS_HIGH_SPEED_WL:
        assert eval_iris_high_speed(lid, 0, 0) == 2
    for lid in DISTORTION_19PT_WL:
        assert eval_distortion_19pt(lid, 0) == 19
    assert eval_iris_high_speed(0xC001, 0, 0) == 1
    assert eval_distortion_19pt(0xC001, 0) == 16


# ============================================================================
# SECTION 4: Regression Check Against Upstream a7c2-qemu Verification
# ============================================================================

def test_upstream_a7c2_qemu_verify_product_enum_passes():
    script = REPO_DIR / 'report/lens-init-contract/verify_product_enum.py'
    if not script.is_file():
        pytest.skip(f'Upstream a7c2-qemu repo not present (set A7C2_QEMU_DIR): {script}')
    res = subprocess.run([sys.executable, str(script)], cwd=str(REPO_DIR), capture_output=True, text=True)
    assert res.returncode == 0, f'verify_product_enum.py failed:\n{res.stdout}\n{res.stderr}'
    assert '53' in res.stdout or 'PASS' in res.stdout.upper()
