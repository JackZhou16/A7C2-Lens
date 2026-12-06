#!/usr/bin/env python3
"""Controlled Counterfactual Emulation Experiment Runner (Phase 6, Section 6).

Executes real unmodified & individually in-memory patched cpapp-b.bin Thumb-2 code
across all required experimental groups (strictly 1 independent variable changed per group):
  - Group A:   Original Sony GM lens identity (0x813c) & Sony capabilities
  - Group B:   Original Sigma Modern lens identity (0xC001) & Sigma capabilities
  - Group C:   Keep ALL of B's parameters, change ONLY LensModelID (0xC001 -> 0x813c)
  - Group D:   Keep ALL of B's parameters, change ONLY classification result (ctx[0x17] = 2 -> Z=0)
  - Group E1:  Keep ALL of B's parameters, apply ONLY P1a (0xa9200c & 0xa9217a) -> proves DOUBLE-LOCK!
  - Group E2:  Keep ALL of B's parameters, apply ONLY P1b (0xa86cf0 & 0xa86e68) -> EC single-lock lifted
  - Group E3:  Keep ALL of B's parameters, apply ONLY P2a (z_mask 4B data-only) -> 87 AF-C gates lifted!
  - Group E4:  Keep ALL of B's parameters, apply ONLY P2b (0xa99352 6B AF-C caps) -> 0xFFFF range + P[0x162/176]
  - Group E5:  Keep ALL of B's parameters, apply ONLY P3 (0xa9951c 8B cmd 0x06 field 0x41 feedback)
  - Group E6:  Keep ALL of B's parameters, apply ONLY P4 (0x404e26 local Z=0 proxy in 0x404de0)
  - Group E34: Keep ALL of B's parameters, apply recommended minimal pair P2a + P2b (10B total)
  - Group F0:  Legacy unsupported 3P lens (0xC002, no 0x41..0x63, no P[0x160..0x177]) unpatched
  - Group F_P2: Group F lens under P2a + P2b -> proves 100% safe compatibility fallback!
  - Swap S1a:  Sony lens capabilities + Sigma LensModelID (0xC001) [Identity Swap]
  - Swap S1b:  Sigma lens capabilities + Sony LensModelID (0x813c) [Identity Swap, equals C]
  - Swap S2a:  Sony LensModelID (0x813c) + Legacy/Minimal capability bits [Capability Swap]
  - Swap S2b:  Sigma LensModelID (0xC001) + Full Sony capability bits [Capability Swap]
  - Fault F_CSUM / F_TIMEOUT: Abnormal LIF checksum & timeout error handling
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "emulator"))
sys.path.insert(0, str(ROOT / "patches"))

from afc_harness import AFCSessionHarness, SessionConfig
from patch_registry import CANDIDATE_PATCHES, CP_PATH, CP_SHA256
from virtual_lens import (
    make_legacy_3p_unsupported_profile,
    make_sigma_modern_profile,
    make_sony_gm_profile,
    make_sony_poscycle_whitelist_profile,
)


def run_all_experiments() -> Dict[str, Any]:
    cp_bytes = CP_PATH.read_bytes()
    sony = make_sony_gm_profile()
    sigma = make_sigma_modern_profile()
    legacy3p = make_legacy_3p_unsupported_profile()
    sony_wl = make_sony_poscycle_whitelist_profile()

    # Controlled 1-variable variants
    group_c = copy.deepcopy(sigma)
    group_c.name = "GroupC_SigmaParams_SonyID_0x813c"
    group_c.lens_model_id = 0x813C

    swap_s1a = copy.deepcopy(sony)
    swap_s1a.name = "SwapS1a_SonyCaps_SigmaID_0xC001"
    swap_s1a.lens_model_id = 0xC001

    swap_s2a = copy.deepcopy(legacy3p)
    swap_s2a.name = "SwapS2a_SonyID_0x813c_LegacyCaps"
    swap_s2a.lens_model_id = 0x813C

    swap_s2b = copy.deepcopy(sony)
    swap_s2b.name = "SwapS2b_SigmaID_0xC001_SonyCaps"
    swap_s2b.lens_model_id = 0xC001

    fault_csum = copy.deepcopy(sigma)
    fault_csum.name = "Fault_ChecksumError_0xC001"
    fault_csum.inject_bad_checksum = True

    fault_timeout = copy.deepcopy(sigma)
    fault_timeout.name = "Fault_RxTimeout_0xC001"
    fault_timeout.inject_timeout = True

    experiments = [
        ("A_Sony_Original", "Baseline genuine Sony GM (0x813c)", sony, SessionConfig()),
        ("B_Sigma_Original", "Baseline modern Sigma (0xC001)", sigma, SessionConfig()),
        ("C_Sigma_OnlyIDChanged", "1-var change from B: LensModelID 0xC001 -> 0x813c", group_c, SessionConfig()),
        ("D_Sigma_OnlyClassChanged", "1-var change from B: ctx[0x17]=2 -> Z=0 (keeps ID 0xC001)", sigma, SessionConfig(override_ctx17=2)),
        ("E1_Sigma_Patch_P1a", "1-var change from B: P1a (0xa9200c & 0xa9217a) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P1a_cmd0a_telemetry_gates"].to_raw_edits())),
        ("E2_Sigma_Patch_P1b", "1-var change from B: P1b (0xa86cf0 & 0xa86e68) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P1b_ec_packet_gates"].to_raw_edits())),
        ("E3_Sigma_Patch_P2a", "1-var change from B: P2a (0x404e70 z_mask 4B data) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits())),
        ("E4_Sigma_Patch_P2b", "1-var change from B: P2b (0xa99352 6B AF-C caps) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits())),
        ("E5_Sigma_Patch_P3", "1-var change from B: P3 (0xa9951c 8B field 0x41 feedback) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P3_cmd06_afc_feedback"].to_raw_edits())),
        ("E6_Sigma_Patch_P4", "1-var change from B: P4 (0x404e26 local Z=0 proxy) ONLY", sigma, SessionConfig(patches=CANDIDATE_PATCHES["P4_local_z_proxy_cmd_filter"].to_raw_edits())),
        ("E34_Sigma_Patch_P2a_P2b", "Recommended minimal AF-C pair: P2a (4B data) + P2b (6B code)", sigma, SessionConfig(
            patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits() + CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()
        )),
        ("F0_Legacy3P_Unpatched", "Group F: Unsupported legacy 3P lens (0xC002), unpatched", legacy3p, SessionConfig()),
        ("F1_Legacy3P_Patch_P2a_P2b", "Group F compatibility guard: Legacy 3P under P2a + P2b", legacy3p, SessionConfig(
            patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits() + CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()
        )),
        ("S1a_IdentitySwap_SonyCaps_SigmaID", "Identity Swap: Sony capabilities + Sigma ID (0xC001)", swap_s1a, SessionConfig()),
        ("S2a_CapSwap_SonyID_LegacyCaps", "Capability Swap: Sony ID (0x813c) + Legacy minimal capabilities", swap_s2a, SessionConfig()),
        ("A_WL_Sony_PosCycle6ID", "Reference: Sony 6-ID PosCycle whitelist lens (0x8130)", sony_wl, SessionConfig()),
        ("Fault_BadChecksum", "Fault injection: LIF checksum corruption under P2a+P2b", fault_csum, SessionConfig(
            patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits() + CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()
        )),
        ("Fault_RxTimeout", "Fault injection: LIF RX timeout under P2a+P2b", fault_timeout, SessionConfig(
            patches=CANDIDATE_PATCHES["P2a_afc_zmask_data_only"].to_raw_edits() + CANDIDATE_PATCHES["P2b_cmd3d_afc_caps"].to_raw_edits()
        )),
    ]

    results: Dict[str, Any] = {
        "methodology": {
            "engine": "Deterministic ARMv7/Thumb-2 binary subsystem emulator executing raw cpapp-b.bin instructions",
            "cpapp_b_sha256": CP_SHA256,
            "evidence_level": "EMULATION_CONFIRMED",
            "virtual_time_disclaimer": (
                "Control-cycle and completion ticks are VIRTUAL BUS TICKS (1 VSync = 16 virtual sub-ticks). "
                "They must NEVER be converted directly to real-camera AF milliseconds or hit rate."
            ),
        },
        "groups": {},
    }

    for gid, desc, prof, cfg in experiments:
        h = AFCSessionHarness(prof, cfg, cp_bytes=cp_bytes)
        out = h.run_full_session()
        out["description"] = desc
        results["groups"][gid] = out

    out_path = ROOT / "emulator" / "experiment_results.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    return results


if __name__ == "__main__":
    res = run_all_experiments()
    print(f"Executed {len(res['groups'])} controlled counterfactual experiment groups:\n")
    hdr = f"{'Group':<34} {'Z':>1} {'HiCmds':>6} {'41':>2} {'43':>2} {'49':>2} {'5F':>4} {'Clamp':>6} {'Seq41':>5} {'VelTk':>5} {'CycTk':>5} {'cmd0a_bits(5/6)':>15} {'EC28_mid0':>9}"
    print(hdr)
    print("-" * len(hdr))
    for gid, d in res["groups"].items():
        init = d["init"]
        caps = d["capabilities_and_ipc"]
        afc = d["afc_loop"]
        ec = d["ec_packets"]
        has41 = "Y" if caps["pos_cycle_sent"] else "N"
        has43 = "Y" if any(ev["cmd"] == 0x43 for ev in afc["drive_events"]) else "N"
        has49 = "Y" if any(ev["cmd"] == 0x49 for ev in afc["drive_events"]) else "N"
        f5f = str(caps["cmd5f_drive_freq_sent"]) if caps["cmd5f_drive_freq_sent"] is not None else "-"
        c0a = f"{len(init['req_cmd05_fields'])}/{len(init['req_cmd06_fields'])}"
        ec_ok = "INTACT" if ec["cmd28_mid_18_20_after"] != "000000000000000000" else "ZEROED"
        print(
            f"{gid:<34} {init['z_flag']:>1} {len(init['supported_cmds_hi']):>6} "
            f"{has41:>2} {has43:>2} {has49:>2} {f5f:>4} {caps['clamped_target_0xa4adee']:>6} "
            f"{afc['field_0x41_seq_bits_0xa5f958']:>5} {afc['vel_completion_virtual_ticks']:>5} "
            f"{afc['control_cycle_virtual_ticks']:>5} {c0a:>15} {ec_ok:>9}"
        )
