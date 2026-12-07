#!/usr/bin/env python3
"""Phase 7 automated verification suite:
- Original firmware binary integrity (cpapp-b.bin, OldAmtCL.bin, lensfile.bin) & clean a7c2-qemu repo
- lensfile.bin ZPD-only ('LF'/'ED') verification
- OldAmtCL.bin 32-lens binary parser verification
- Bit-exact Thumb-2 binary execution of unmodified cpapp-b.bin:
    * 0xa864f2 -> 0xa8e8e0 (6-byte curve decoder)
    * 0xa86526 -> 0xa8ed3e (9-byte Full-Frame LIF curve decoder)
    * 0xa8656c -> 0xa8ed3e (8-byte Full-Frame OldAmtCL.bin decoder)
    * 0xa8fbc0 (Q0.8 3D trilinear interpolator)
    * 0xa8ff6e -> 0x4047cc end-to-end on real OldAmtCL.bin AND Adobe .lcp converted binary
- Adobe .lcp & Lensfun PTLens conversion numerical accuracy bounds
- Live Thumb-2 gate verification (0xa84c90, 0xa981f4, 0xa9835e, 0xa91d3c)
- Deliverable schema validation (STILL_PHOTO_RESTRICTION_MATRIX.json)
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

RESEARCH_DIR = Path(__file__).resolve().parent.parent
SONY_ROOT = Path(os.environ.get("A7C2_SONY_DIR", str(RESEARCH_DIR.parent)))
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

from converter.emu_verify import (
    CP_PATH,
    LENSFILE_PATH,
    OLDAMT_PATH,
    emu_decode_6b,
    emu_decode_8b_oldamt,
    emu_decode_9b,
    emu_probe_still_gates,
    emu_run_oldamt_0xa8ff6e,
    emu_trilinear_0xa8fbc0,
    make_optical_emu,
    run_full_verification,
)
from converter.lcp_parser import parse_lcp_file, parse_lensfun_ptlens
from converter.sony_optical_codec import (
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
    encode_6b_curve,
    encode_8b_oldamt_curve,
    encode_9b_curve,
    parse_oldamtcl,
    trilinear_interp_0xa8fbc0,
)

EXPECTED_CP_SHA = "f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428"
EXPECTED_OLDAMT_SHA = "40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e"
EXPECTED_LENSFILE_SHA = "49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824"


@pytest.fixture(scope="module")
def emu():
    if not CP_PATH.exists():
        pytest.skip("Local cpapp-b.bin not present (set A7C2_SONY_DIR)")
    return make_optical_emu(CP_PATH)


@pytest.fixture(scope="module")
def oldamt_bytes():
    if not OLDAMT_PATH.exists():
        pytest.skip("Local OldAmtCL.bin not present (set A7C2_SONY_DIR)")
    return OLDAMT_PATH.read_bytes()


@pytest.fixture(scope="module")
def sample_lcp_converted():
    entries = parse_lcp_file(RESEARCH_DIR / "samples/sample_sigma_24_70_f28_dg_dn.lcp")
    return [convert_lcp_entry_to_sony(e) for e in entries]


# --- 1. Integrity & Hygiene ---

def test_original_firmware_binaries_unmodified():
    if not (CP_PATH.exists() and OLDAMT_PATH.exists() and LENSFILE_PATH.exists()):
        pytest.skip("Local firmware binaries not present (set A7C2_SONY_DIR)")
    assert hashlib.sha256(CP_PATH.read_bytes()).hexdigest() == EXPECTED_CP_SHA
    assert hashlib.sha256(OLDAMT_PATH.read_bytes()).hexdigest() == EXPECTED_OLDAMT_SHA
    assert hashlib.sha256(LENSFILE_PATH.read_bytes()).hexdigest() == EXPECTED_LENSFILE_SHA


def test_a7c2_qemu_repo_stays_clean():
    repo = SONY_ROOT / "a7c2-qemu"
    if not (repo / ".git").exists():
        pytest.skip("a7c2-qemu git directory not present")
    res = subprocess.run(["git", "-C", str(repo), "status", "--short"], capture_output=True, text=True, check=True)
    non_ds = [ln for ln in res.stdout.splitlines() if ln.strip() and not ln.strip().endswith(".DS_Store")]
    assert non_ds == []


# --- 2. lensfile.bin (ZPD-only) & OldAmtCL.bin Structure ---

def test_lensfile_is_zpd_eclipse_only():
    if not LENSFILE_PATH.exists():
        pytest.skip("Local lensfile.bin not present (set A7C2_SONY_DIR)")
    data = LENSFILE_PATH.read_bytes()
    assert len(data) == 262592
    count = struct.unpack_from("<I", data, 0)[0]
    assert count == 57
    names = [data[4 + i * 16 : 4 + (i + 1) * 16].split(b"\x00", 1)[0].decode("ascii") for i in range(count)]
    assert all(n.startswith("VX") for n in names)
    offsets = struct.unpack_from(f"<{count}I", data, 4 + count * 16 + count * 4)
    # Every payload starts with 'LF' (0x4c 0x46) and contains 'ED' (Eclipse Data)
    for off in offsets[:10]:
        assert data[off : off + 2] == b"LF"
        assert b"ED\x08\x00" in data[off : off + 64]


def test_oldamtcl_32_amount_lenses_layout(oldamt_bytes):
    version, w3, lenses = parse_oldamtcl(oldamt_bytes)
    assert version == 0x0100
    assert w3 == 0x0080
    assert len(lenses) == 32
    # All 32 entries are pre-2011 Minolta/Sony A-mount IDs (no E-mount 0x80xx IDs!)
    assert all(not (0x8000 <= l.lens_id <= 0x8FFF) for l in lenses)
    # Lens 0 (SAL16105 DT APS-C) is bpe=6 zoom (9 apertures x 9 zooms x 5 distances)
    assert lenses[0].lens_id == 0x003F
    assert lenses[0].sub_headers[0].bpe == 6
    assert len(lenses[0].sub_headers[0].aperture_axis) == 9
    assert len(lenses[0].sub_headers[0].zoom_axis) == 9
    assert len(lenses[0].sub_headers[0].distance_axis) == 5
    # Lens 7 (0x003c prime Full-Frame) is bpe=8 prime (1 zoom entry)
    assert lenses[7].lens_id == 0x003C
    assert lenses[7].sub_headers[0].bpe == 8
    assert len(lenses[7].sub_headers[0].zoom_axis) == 1


# --- 3. Real Thumb-2 Bit-Exact Codec Verification ---

def test_6byte_codec_bit_exact_against_cpapp_b(emu, oldamt_bytes):
    _, _, lenses = parse_oldamtcl(oldamt_bytes)
    type_map = {1: TYPE_SHADING_LUMA, 2: TYPE_CA_RED, 4: TYPE_DISTORTION, 8: TYPE_SHADING_COLOR}
    for sub in lenses[0].sub_headers:
        tid = type_map[sub.sub_type]
        for k in range(8):
            rec = oldamt_bytes[sub.data_offset + k * 6 : sub.data_offset + (k + 1) * 6]
            assert decode_6b_curve(tid, rec) == emu_decode_6b(emu, tid, rec)


def test_8byte_codec_bit_exact_against_cpapp_b(emu, oldamt_bytes):
    _, _, lenses = parse_oldamtcl(oldamt_bytes)
    type_map = {1: TYPE_SHADING_LUMA, 2: TYPE_CA_RED, 4: TYPE_DISTORTION, 8: TYPE_SHADING_COLOR}
    for sub in lenses[7].sub_headers:
        tid = type_map[sub.sub_type]
        for k in range(8):
            rec = oldamt_bytes[sub.data_offset + k * 8 : sub.data_offset + (k + 1) * 8]
            assert decode_8b_oldamt_curve(tid, rec) == emu_decode_8b_oldamt(emu, tid, rec)


def test_9byte_lif_codec_bit_exact_against_cpapp_b(emu, sample_lcp_converted):
    for prof in sample_lcp_converted:
        assert emu_decode_9b(emu, TYPE_DISTORTION, prof.dist_9b) == prof.dist_9b_decoded
        assert emu_decode_9b(emu, TYPE_SHADING_LUMA, prof.shading_9b) == prof.shading_9b_decoded
        assert emu_decode_9b(emu, TYPE_CA_RED, prof.ca_r_9b) == prof.ca_r_9b_decoded
        assert emu_decode_9b(emu, TYPE_CA_BLUE, prof.ca_b_9b) == prof.ca_b_9b_decoded


def test_trilinear_interpolator_0xa8fbc0_bit_exact(emu):
    c0 = [i * 100 - 400 for i in range(16)]
    c1 = [i * 200 - 200 for i in range(16)]
    corners = [c0, c1, c0, c1, c1, c0, c1, c0]
    for wz, wa, wd in [(0, 0, 0), (128, 64, 192), (255, 255, 255), (37, 211, 99)]:
        py_res = trilinear_interp_0xa8fbc0(corners, wz, wa, wd)
        em_res = emu_trilinear_0xa8fbc0(emu, corners, wz, wa, wd)
        assert py_res == em_res


def test_real_oldamtcl_e2e_0xa8ff6e_execution(emu, oldamt_bytes):
    _, _, lenses = parse_oldamtcl(oldamt_bytes)
    res = emu_run_oldamt_0xa8ff6e(emu, oldamt_bytes, lens_id=0x003F, zoom_code=30, aperture_code=0, distance_code=255)
    assert res["ret"] == 1
    assert res["flag_shading"] == 1
    assert res["flag_distortion"] == 1
    assert res["flag_ca_r"] == 1 and res["flag_ca_b"] == 1
    exp_shad = decode_6b_curve(TYPE_SHADING_LUMA, oldamt_bytes[lenses[0].sub_headers[0].data_offset : lenses[0].sub_headers[0].data_offset + 6])
    exp_dist = decode_6b_curve(TYPE_DISTORTION, oldamt_bytes[lenses[0].sub_headers[2].data_offset : lenses[0].sub_headers[2].data_offset + 6])
    assert res["shading"] == exp_shad
    assert res["distortion"] == exp_dist


# --- 4. Adobe .lcp & Lensfun Conversion Accuracy + End-to-End Emulation ---

def test_lcp_conversion_numerical_accuracy(sample_lcp_converted):
    assert len(sample_lcp_converted) == 6
    for prof in sample_lcp_converted:
        assert len(prof.distortion_16) == 16
        assert len(prof.distortion_19) == 19
        assert prof.dist_9b_rmse_pct < 0.025, f"Distortion 9B RMSE too high: {prof.dist_9b_rmse_pct}%"
        assert prof.shading_9b_rmse_ev < 0.005, f"Shading 9B RMSE too high: {prof.shading_9b_rmse_ev} EV"
        assert prof.ca_r_9b_rmse_pct < 0.001
        assert prof.ca_b_9b_rmse_pct < 0.001
        assert prof.dist_8b_rmse_pct < 0.025
        assert prof.shading_8b_rmse_ev < 0.005


def test_lensfun_ptlens_conversion_and_emu_decode(emu):
    # Realistic Tamron 28-75mm f/2.8 style PTLens coefficients at 28mm wide open
    entry = parse_lensfun_ptlens(
        focal_mm=28.0, a=0.005, b=-0.032, c=0.008,
        k1_vig=-0.55, k2_vig=0.12, k3_vig=0.0,
        vr_tca=1.0004, vb_tca=0.9996,
        aperture_f=2.8, lens_name="Tamron 28-75mm F2.8 (Synthetic Lensfun)",
    )
    prof = convert_lcp_entry_to_sony(entry)
    # Steep wave/mustache distortion curve fits within 0.10% RMSE under Sony's 9-byte cubic-Lagrange codec
    assert prof.dist_9b_rmse_pct < 0.10
    assert prof.shading_9b_rmse_ev < 0.005
    assert emu_decode_9b(emu, TYPE_DISTORTION, prof.dist_9b) == prof.dist_9b_decoded
    assert emu_decode_9b(emu, TYPE_SHADING_LUMA, prof.shading_9b) == prof.shading_9b_decoded


def test_lcp_to_offline_oldamtcl_e2e_through_unmodified_cp(emu, sample_lcp_converted):
    synth = build_offline_oldamtcl_from_lcp(lens_id=0x7701, converted_entries=sample_lcp_converted, bpe=8)
    # Exact grid node (24mm, f/2.8, inf)
    r24 = emu_run_oldamt_0xa8ff6e(emu, synth, lens_id=0x7701, zoom_code=24, aperture_code=0, distance_code=255)
    assert r24["ret"] == 1
    assert r24["distortion"] == sample_lcp_converted[0].dist_8b_decoded
    assert r24["shading"] == sample_lcp_converted[0].shading_8b_decoded
    # Interpolated mid-zoom (37mm halfway between 24mm and 50mm -> w_zoom=128)
    r37 = emu_run_oldamt_0xa8ff6e(emu, synth, lens_id=0x7701, zoom_code=37, aperture_code=0, distance_code=255)
    assert r37["ret"] == 1
    exp37 = trilinear_interp_0xa8fbc0(
        [sample_lcp_converted[0].dist_8b_decoded] * 4 + [sample_lcp_converted[2].dist_8b_decoded] * 4,
        w_zoom=128, w_aperture=0, w_distance=0,
    )
    assert r37["distortion"] == exp37
    # Unknown lens_id gracefully returns 0
    r_miss = emu_run_oldamt_0xa8ff6e(emu, synth, lens_id=0x9999, zoom_code=24, aperture_code=0, distance_code=255)
    assert r_miss["ret"] == 0


# --- 5. Live Still-Photo & Mount Gate Verification ---

def test_still_photo_and_mount_gates_in_real_cp(emu):
    gates = emu_probe_still_gates(emu)
    # OldAmtCL.bin strictly blocked for native E-mount (4), allowed only for A-mount adapter (5)
    assert gates["oldamt_gate_native_emount"] == 0
    assert gates["oldamt_gate_amount_adapter"] == 1
    # 9-byte Full-Frame LIF curve gate has ZERO third-party / Z-Flag restriction
    assert gates["lif_9b_gate_third_party_with_cap"] == 1
    assert gates["lif_9b_gate_without_cap"] == 0
    # 19-pt distortion blocked for third-party Z=1, open via P[0x15d] bit 7 or 8-lens Sony allowlist
    assert gates["dist19_third_party_z1"] == 0
    assert gates["dist19_with_p15d_bit7"] == 1
    assert gates["dist19_sony_allowlist_803f"] == 1
    # High-speed iris 0x1639 blocked for third-party Z=1, open via P[0x15c/15f] or Sony allowlist
    assert gates["hs_iris_third_party_z1"] == 0
    assert gates["hs_iris_with_p15c_p15f"] == 1
    assert gates["hs_iris_sony_allowlist_8050"] == 1


def test_full_verification_driver_end_to_end():
    if not (CP_PATH.exists() and OLDAMT_PATH.exists()):
        pytest.skip("Local firmware binaries not present (set A7C2_SONY_DIR)")
    summary = run_full_verification()
    assert summary["bpe6_bit_exact_checks"] == 20
    assert summary["bpe8_bit_exact_checks"] == 20
    assert summary["bpe9_bit_exact_checks"] == 24
    assert summary["real_oldamt_e2e_pass"] is True


# --- 6. Deliverable Schema Validation ---

def test_still_photo_restriction_matrix_json_schema():
    matrix_path = RESEARCH_DIR / "STILL_PHOTO_RESTRICTION_MATRIX.json"
    doc = json.loads(matrix_path.read_text(encoding="utf-8"))
    assert doc["metadata"]["cp_binary"]["sha256"] == EXPECTED_CP_SHA
    valid_ev = {"STATIC_CONFIRMED", "EMULATION_CONFIRMED", "HARDWARE_CONFIRMED", "HYPOTHESIS", "NOT_VERIFIED"}
    ids = set()
    for item in doc["still_photo_subsystems"]:
        assert item["id"] not in ids
        ids.add(item["id"])
        assert item["evidence"] in valid_ev
        assert len(item["addresses"]) >= 1
    assert len(ids) >= 10
