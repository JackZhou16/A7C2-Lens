#!/usr/bin/env python3
"""Bit-exact Sony ILCE-7CM2 2.01 optical correction codec & Adobe .lcp converter.

Reverse-engineered directly from unmodified cpapp-b.bin (SHA256 f5a47758...):
  - 0xa864f2 -> 0xa8e8e0: 6-byte packed curve decoder (11 active radial knots y[0..10],
                          clamped to y[11..15] = y[10]; used for APS-C bpe=6 in OldAmtCL.bin
                          and E-mount LIF lenses where 0xa981f4() == 0).
  - 0xa86526 -> 0xa8ed3e: 9-byte Full-Frame curve decoder (all 16 radial knots y[0..15];
                          used for E-mount LIF lenses where 0xa981f4() == 1).
  - 0xa8656c -> 0xa8ed3e: 8-byte Full-Frame curve decoder (OldAmtCL.bin bpe=8; shifts the
                          15 decoded knots by +1 and interpolates y[0]=y[1], y[1]=round((y[0]+y[2])/2)).
  - 0xa8fbc0:             3D trilinear interpolator across (Zoom, Aperture, FocusDistance)
                          using fixed-point Q0.8 weights: v = v0 + (((v1 - v0) * w) >> 8).
  - 0xa8ff6e / 0x4047cc:  OldAmtCL.bin ("II" magic 0x4949) directory lookup & 4-table extractor.

Physical unit scaling conventions:
  - Distortion (type 0x15 / ARW 0x7036 & 0x7981 / 19-pt 0x7983):
      D[i] = round(16384 * (r_src / r_dst - 1))   [Q2.14 radial magnification offset]
  - Shading / Vignetting (type 0x02 / ARW 0x7035):
      V[i] = round(8192 * log2(G(r))) >= 0        [Q3.13 EV boost; 8192 = +1.0 EV]
  - Chromatic Aberration R/B (type 0x16, 0x17 / ARW 0x7034):
      CA[i] = round(1048576 * (r_ch / r_g - 1))   [Q0.20 fractional radial scale delta]
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .lcp_parser import LcpGridEntry

# Sony internal correction type IDs passed to 0xa8e8e0 / 0xa8ed3e / 0x4047cc
TYPE_SHADING_LUMA = 0x02      # OldAmtCL sub-type 0x0001 -> mode 0 (y[0]=0, clamp >=0)
TYPE_SHADING_COLOR = 0x03     # OldAmtCL sub-type 0x0008 -> mode 1 (quadratic y[0] extrap)
TYPE_DISTORTION = 0x15        # OldAmtCL sub-type 0x0004 -> mode 1
TYPE_CA_RED = 0x16            # OldAmtCL sub-type 0x0002 plane 0 -> mode 1
TYPE_CA_BLUE = 0x17           # OldAmtCL sub-type 0x0002 plane 1 -> mode 1
TYPE_EXTRA = 0x18             # OldAmtCL sub-type 0x0010 -> mode 1

# Exact bitmask checked at 0xa8e8fe/0xa8e902 and 0xa8ed64/0xa8ed66
MODE1_TYPE_MASK = 0x01E00078  # bits {3,4,5,6, 21,22,23,24}

# Physical fixed-point scaling constants
DISTORTION_SCALE = 16384.0    # 2^14
SHADING_EV_SCALE = 8192.0     # 2^13 (per EV stop)
CA_SCALE = 1048576.0          # 2^20 (fractional radial scale delta)


def _s8(b: int) -> int:
    b &= 0xFF
    return b - 256 if b >= 128 else b


def _s12(v: int) -> int:
    v &= 0xFFF
    return v - 4096 if v >= 2048 else v


def _s4(v: int) -> int:
    v &= 0xF
    return v - 16 if v >= 8 else v


def _s16(v: int) -> int:
    v &= 0xFFFF
    return v - 65536 if v >= 32768 else v


def _cdiv16_trunc(num: int) -> int:
    """Exact ARM Thumb-2 signed division by 16 truncating toward zero:
    asrs r3, r2, #31; add r2, r2, r3, lsr #28; lsr r2, r2, #4 -> signed 16-bit halfword."""
    if num < 0:
        return _s16(-((-num) // 16))
    return _s16(num // 16)


def _select_mode(type_id: int) -> int:
    if 0 <= type_id <= 0x18 and ((1 << type_id) & MODE1_TYPE_MASK):
        return 1
    if type_id == TYPE_SHADING_LUMA:
        return 0
    return 2


def decode_6b_curve(type_id: int, rec6: bytes) -> List[int]:
    """Bit-exact Python twin of cpapp-b.bin 0xa864f2 -> 0xa8e8e0 (6-byte -> 16 x int16)."""
    if len(rec6) != 6:
        raise ValueError(f"Expected 6 bytes, got {len(rec6)}")
    b0, b1, b2, b3, b4, b5 = rec6
    mode = _select_mode(type_id)
    y = [0] * 16
    y[10] = _s12(((b0 & 0x0F) << 8) | b1)
    shift = _s4((b0 >> 4) & 0x0F)
    d0, d1, d2, d3 = _s8(b2), _s8(b3), _s8(b4), _s8(b5)

    y[8] = _s16(y[10] - d0)
    y[6] = _s16(y[8] - d1)
    y[4] = _s16(y[6] - d2)
    y[2] = _s16(y[4] - d3)

    if mode == 0:
        y[0] = 0
    elif mode == 1:
        y[0] = _s16(3 * (y[2] - y[4]) + y[6])
    else:
        old6, old4, old2 = y[6], y[4], y[2]
        y[0] = old2
        y[2] = old4
        s = old4 + old6
        y[4] = _s16(int(s / 2) if s >= 0 else -((-s) // 2))

    y[1] = _cdiv16_trunc(5 * (y[0] - y[4]) + 15 * y[2] + y[6] + 8)
    y[9] = _cdiv16_trunc(5 * (y[10] - y[6]) + 15 * y[8] + y[4] + 8)
    for k in (7, 5, 3):
        y[k] = _cdiv16_trunc(9 * (y[k - 1] + y[k + 1]) - y[k - 3] - y[k + 3] + 8)

    for i in range(16):
        v = y[i]
        if mode == 0 and v < 0:
            y[i] = 0
        elif shift >= 0:
            y[i] = _s16(v >> shift)
        else:
            y[i] = _s16(v << (-shift))

    # 0xa864f2 post-loop: copy y[10] into y[11..15]
    for i in range(11, 16):
        y[i] = y[10]
    return y


def decode_9b_curve(type_id: int, rec9: bytes) -> List[int]:
    """Bit-exact Python twin of cpapp-b.bin 0xa86526 -> 0xa8ed3e (9-byte -> 16 x int16).

    Byte order matches LIF callers (0x4032d2, 0x4044ee, 0xa8f66e):
      rec9[0..5] = b0..b5 (anchor y[10] + shift + backward deltas d0..d3)
      rec9[6]    = d_fwd_15 (y[15] - y[14])  -> [sp+0x10] -> [r7-0x2a]
      rec9[7]    = d_fwd_14 (y[14] - y[12])  -> [sp+0x14] -> [r7-0x28]
      rec9[8]    = d_fwd_12 (y[12] - y[10])  -> [sp+0x18] -> [r7-0x26]
    """
    if len(rec9) != 9:
        raise ValueError(f"Expected 9 bytes, got {len(rec9)}")
    b0, b1, b2, b3, b4, b5, b6, b7, b8 = rec9
    mode = _select_mode(type_id)
    y = [0] * 16
    y[10] = _s12(((b0 & 0x0F) << 8) | b1)
    shift = _s4((b0 >> 4) & 0x0F)

    d0, d1, d2, d3 = _s8(b2), _s8(b3), _s8(b4), _s8(b5)
    df15, df14, df12 = _s8(b6), _s8(b7), _s8(b8)

    y[8] = _s16(y[10] - d0)
    y[6] = _s16(y[8] - d1)
    y[4] = _s16(y[6] - d2)
    y[2] = _s16(y[4] - d3)

    y[12] = _s16(y[10] + df12)
    y[14] = _s16(y[12] + df14)
    y[15] = _s16(y[14] + df15)

    if mode == 0:
        y[0] = 0
    elif mode == 1:
        y[0] = _s16(3 * (y[2] - y[4]) + y[6])
    else:
        old6, old4, old2 = y[6], y[4], y[2]
        y[0] = old2
        y[2] = old4
        s = old4 + old6
        y[4] = _s16(int(s / 2) if s >= 0 else -((-s) // 2))

    y[1] = _cdiv16_trunc(5 * (y[0] - y[4]) + 15 * y[2] + y[6] + 8)
    y[13] = _cdiv16_trunc(5 * (y[14] - y[10]) + 15 * y[12] + y[8] + 8)
    # 0xa8eed2..0xa8ef0e loop fills y[11], y[9], y[7], y[5], y[3] via (-1, 9, 9, -1)/16
    for k in (11, 9, 7, 5, 3):
        y[k] = _cdiv16_trunc(9 * (y[k - 1] + y[k + 1]) - y[k - 3] - y[k + 3] + 8)

    for i in range(16):
        v = y[i]
        if mode == 0 and v < 0:
            y[i] = 0
        elif shift >= 0:
            y[i] = _s16(v >> shift)
        else:
            y[i] = _s16(v << (-shift))
    return y


def decode_8b_oldamt_curve(type_id: int, rec8: bytes) -> List[int]:
    """Bit-exact Python twin of cpapp-b.bin 0xa8face(bpe=8) -> 0xa8656c -> 0xa8ed3e.

    At 0xa8fb62..0xa8fb86 (with r4 = ptr + 3):
      r2 = rec8[2] (b0: shift + anchor_hi)
      r3 = rec8[3] (b1: anchor_lo)
      sp[0..3] = rec8[4], rec8[5], rec8[6], rec8[7]  (backward deltas d0..d3)
      sp[4]    = rec8[0] (in 0xa8656c -> [sp+0x14] = d_fwd_14)
      sp[5]    = rec8[1] (in 0xa8656c -> [sp+0x18] = d_fwd_12)
      and 0xa8656c sets [sp+0x10] = 0 (d_fwd_15 = 0), then copies tmp[0..14] -> out[1..15],
      sets out[0] = out[1], out[1] = round_away_from_zero((out[0] + out[2]) / 2)!
    """
    if len(rec8) != 8:
        raise ValueError(f"Expected 8 bytes, got {len(rec8)}")
    rec9 = bytes([rec8[2], rec8[3], rec8[4], rec8[5], rec8[6], rec8[7], 0, rec8[0], rec8[1]])
    tmp = decode_9b_curve(type_id, rec9)
    out = [0] * 16
    out[1:16] = tmp[0:15]
    out[0] = out[1]
    s = out[0] + out[2]
    # Exact ARM at 0xa865ac..0xa865c4: sign * ((|s| + 1) // 2) (Wait: round-half-away-from-zero!)
    sign = -1 if s < 0 else 1
    ab = -s if s < 0 else s
    val = sign * (ab + 1)
    # ARM: add r0, r0, r0, lsr #31 ; lsr #1 -> signed div by 2 truncating toward zero
    if val < 0:
        out[1] = _s16(-((-val) // 2))
    else:
        out[1] = _s16(val // 2)
    return out


def encode_6b_curve(type_id: int, target16: Sequence[int]) -> Tuple[bytes, List[int], float]:
    """Optimal encoder from a 16-point target curve to Sony's 6-byte (0xa8e8e0) packed format.

    Searches all valid 4-bit signed shifts s in [-8, +7], quantizes the 5 anchor/even knots
    (y[10], y[8], y[6], y[4], y[2]) into signed 12-bit + four signed 8-bit backward deltas,
    evaluates the EXACT 0xa864f2 decoder, and picks the encoding minimizing RMSE on knots 0..10.
    """
    best_rec = bytes(6)
    best_dec = [0] * 16
    best_err = float("inf")

    # Anchor knots in target16: indices 2, 4, 6, 8, 10
    for shift in range(-8, 8):
        if shift >= 0:
            scale = float(1 << shift)
            unscale = lambda v, s=scale: int(round(v * s))
        else:
            scale = float(1 << (-shift))
            unscale = lambda v, s=scale: int(round(v / s))

        q10 = max(-2048, min(2047, unscale(target16[10])))
        q8 = unscale(target16[8])
        d0 = max(-128, min(127, q10 - q8))
        q8_r = q10 - d0

        q6 = unscale(target16[6])
        d1 = max(-128, min(127, q8_r - q6))
        q6_r = q8_r - d1

        q4 = unscale(target16[4])
        d2 = max(-128, min(127, q6_r - q4))
        q4_r = q6_r - d2

        q2 = unscale(target16[2])
        d3 = max(-128, min(127, q4_r - q2))

        b0 = ((shift & 0x0F) << 4) | ((q10 >> 8) & 0x0F)
        b1 = q10 & 0xFF
        rec = bytes([b0, b1, d0 & 0xFF, d1 & 0xFF, d2 & 0xFF, d3 & 0xFF])
        dec = decode_6b_curve(type_id, rec)
        err = math.sqrt(sum((dec[i] - target16[i]) ** 2 for i in range(11)) / 11.0)
        if err < best_err:
            best_err = err
            best_rec = rec
            best_dec = dec

    return best_rec, best_dec, best_err


def encode_9b_curve(type_id: int, target16: Sequence[int]) -> Tuple[bytes, List[int], float]:
    """Optimal encoder from a 16-point Full-Frame curve to Sony's 9-byte (0xa8ed3e) LIF format."""
    best_rec = bytes(9)
    best_dec = [0] * 16
    best_err = float("inf")

    for shift in range(-8, 8):
        if shift >= 0:
            scale = float(1 << shift)
            unscale = lambda v, s=scale: int(round(v * s))
        else:
            scale = float(1 << (-shift))
            unscale = lambda v, s=scale: int(round(v / s))

        q10 = max(-2048, min(2047, unscale(target16[10])))
        d0 = max(-128, min(127, q10 - unscale(target16[8])))
        q8_r = q10 - d0
        d1 = max(-128, min(127, q8_r - unscale(target16[6])))
        q6_r = q8_r - d1
        d2 = max(-128, min(127, q6_r - unscale(target16[4])))
        q4_r = q6_r - d2
        d3 = max(-128, min(127, q4_r - unscale(target16[2])))

        df12 = max(-128, min(127, unscale(target16[12]) - q10))
        q12_r = q10 + df12
        df14 = max(-128, min(127, unscale(target16[14]) - q12_r))
        q14_r = q12_r + df14
        df15 = max(-128, min(127, unscale(target16[15]) - q14_r))

        b0 = ((shift & 0x0F) << 4) | ((q10 >> 8) & 0x0F)
        b1 = q10 & 0xFF
        rec = bytes([
            b0, b1,
            d0 & 0xFF, d1 & 0xFF, d2 & 0xFF, d3 & 0xFF,
            df15 & 0xFF, df14 & 0xFF, df12 & 0xFF,
        ])
        dec = decode_9b_curve(type_id, rec)
        err = math.sqrt(sum((dec[i] - target16[i]) ** 2 for i in range(16)) / 16.0)
        if err < best_err:
            best_err = err
            best_rec = rec
            best_dec = dec

    return best_rec, best_dec, best_err


def encode_8b_oldamt_curve(type_id: int, target16: Sequence[int]) -> Tuple[bytes, List[int], float]:
    """Optimal encoder from a 16-point Full-Frame curve to Sony's OldAmtCL.bin bpe=8 format."""
    best_rec = bytes(8)
    best_dec = [0] * 16
    best_err = float("inf")

    # Note: decode_8b_oldamt_curve maps tmp[0..14] -> out[1..15], so tmp[k] corresponds to target16[k+1]!
    for shift in range(-8, 8):
        if shift >= 0:
            scale = float(1 << shift)
            unscale = lambda v, s=scale: int(round(v * s))
        else:
            scale = float(1 << (-shift))
            unscale = lambda v, s=scale: int(round(v / s))

        q10 = max(-2048, min(2047, unscale(target16[11])))
        d0 = max(-128, min(127, q10 - unscale(target16[9])))
        q8_r = q10 - d0
        d1 = max(-128, min(127, q8_r - unscale(target16[7])))
        q6_r = q8_r - d1
        d2 = max(-128, min(127, q6_r - unscale(target16[5])))
        q4_r = q6_r - d2
        d3 = max(-128, min(127, q4_r - unscale(target16[3])))

        df12 = max(-128, min(127, unscale(target16[13]) - q10))
        q12_r = q10 + df12
        df14 = max(-128, min(127, unscale(target16[15]) - q12_r))

        b0 = ((shift & 0x0F) << 4) | ((q10 >> 8) & 0x0F)
        b1 = q10 & 0xFF
        rec8 = bytes([
            df14 & 0xFF, df12 & 0xFF,
            b0, b1,
            d0 & 0xFF, d1 & 0xFF, d2 & 0xFF, d3 & 0xFF,
        ])
        dec = decode_8b_oldamt_curve(type_id, rec8)
        err = math.sqrt(sum((dec[i] - target16[i]) ** 2 for i in range(16)) / 16.0)
        if err < best_err:
            best_err = err
            best_rec = rec8
            best_dec = dec

    return best_rec, best_dec, best_err


def trilinear_interp_0xa8fbc0(
    corners8: Sequence[Sequence[int]],
    w_zoom: int,
    w_aperture: int,
    w_distance: int,
) -> List[int]:
    """Bit-exact Python twin of cpapp-b.bin 0xa8fbc0 (Q0.8 trilinear interpolation over 8 x 16 int16).

    Note: 0xa8fbc0 uses logical shift right (`lsr #8` on unsigned 32-bit product!) — exact match!
    """
    def lerp16(a: Sequence[int], b: Sequence[int], w: int) -> List[int]:
        res = []
        for x0, x1 in zip(a, b):
            diff = (x1 - x0) & 0xFFFFFFFF
            prod = (w * diff) & 0xFFFFFFFF
            v = (x0 + (prod >> 8)) & 0xFFFF
            res.append(_s16(v))
        return res

    # Stage 1: interpolate distance (4 pairs -> 4 curves)
    d_interp = [lerp16(corners8[2 * i], corners8[2 * i + 1], w_distance) for i in range(4)]
    # Stage 2: interpolate aperture (2 pairs -> 2 curves)
    a_interp = [lerp16(d_interp[2 * i], d_interp[2 * i + 1], w_aperture) for i in range(2)]
    # Stage 3: interpolate zoom (1 pair -> final 16-pt curve)
    return lerp16(a_interp[0], a_interp[1], w_zoom)


@dataclass
class SonyConvertedProfile:
    entry: LcpGridEntry
    # Raw target curves (full-frame 16-pt, plus 19-pt distortion)
    distortion_16: List[int]
    distortion_19: List[int]
    shading_16: List[int]
    ca_red_16: List[int]
    ca_blue_16: List[int]
    # Sony 9-byte Full-Frame LIF packed records & decoded round-trip
    dist_9b: bytes
    dist_9b_decoded: List[int]
    dist_9b_rmse_pct: float
    shading_9b: bytes
    shading_9b_decoded: List[int]
    shading_9b_rmse_ev: float
    ca_r_9b: bytes
    ca_r_9b_decoded: List[int]
    ca_r_9b_rmse_pct: float
    ca_b_9b: bytes
    ca_b_9b_decoded: List[int]
    ca_b_9b_rmse_pct: float
    # Sony 8-byte OldAmtCL.bin Full-Frame packed records & decoded round-trip
    dist_8b: bytes
    dist_8b_decoded: List[int]
    dist_8b_rmse_pct: float
    shading_8b: bytes
    shading_8b_decoded: List[int]
    shading_8b_rmse_ev: float
    ca_r_8b: bytes
    ca_b_8b: bytes
    # Sony 6-byte APS-C packed records (knots 0..10)
    dist_6b: bytes
    dist_6b_decoded: List[int]
    dist_6b_rmse_pct: float
    shading_6b: bytes
    shading_6b_decoded: List[int]
    shading_6b_rmse_ev: float


def convert_lcp_entry_to_sony(entry: LcpGridEntry) -> SonyConvertedProfile:
    """Convert a single Adobe .lcp grid entry into Sony 16-pt, 19-pt, 9-byte LIF, 8-byte & 6-byte OldAmtCL formats."""
    # Sample 16 knots uniformly across normalized full-frame semi-diagonal t in [0, 1]
    dist_16 = [
        int(round(DISTORTION_SCALE * (entry.distortion.eval_radial_scale(i / 15.0) - 1.0)))
        for i in range(16)
    ]
    # 19-pt high-precision distortion (ARW tag 0x7983): finer radial sampling across [0, 1]
    dist_19 = [
        int(round(DISTORTION_SCALE * (entry.distortion.eval_radial_scale(i / 18.0) - 1.0)))
        for i in range(19)
    ]
    if entry.vignette is not None:
        shad_16 = [
            max(0, int(round(SHADING_EV_SCALE * math.log2(entry.vignette.eval_gain(i / 15.0)))))
            for i in range(16)
        ]
    else:
        shad_16 = [0] * 16

    ca_r_16 = [
        int(round(CA_SCALE * entry.eval_ca_red_ratio(i / 15.0)))
        for i in range(16)
    ]
    ca_b_16 = [
        int(round(CA_SCALE * entry.eval_ca_blue_ratio(i / 15.0)))
        for i in range(16)
    ]

    dist_9b, dist_9b_dec, dist_9b_err = encode_9b_curve(TYPE_DISTORTION, dist_16)
    shad_9b, shad_9b_dec, shad_9b_err = encode_9b_curve(TYPE_SHADING_LUMA, shad_16)
    car_9b, car_9b_dec, car_9b_err = encode_9b_curve(TYPE_CA_RED, ca_r_16)
    cab_9b, cab_9b_dec, cab_9b_err = encode_9b_curve(TYPE_CA_BLUE, ca_b_16)

    dist_8b, dist_8b_dec, dist_8b_err = encode_8b_oldamt_curve(TYPE_DISTORTION, dist_16)
    shad_8b, shad_8b_dec, shad_8b_err = encode_8b_oldamt_curve(TYPE_SHADING_LUMA, shad_16)
    car_8b, _, _ = encode_8b_oldamt_curve(TYPE_CA_RED, ca_r_16)
    cab_8b, _, _ = encode_8b_oldamt_curve(TYPE_CA_BLUE, ca_b_16)

    dist_6b, dist_6b_dec, dist_6b_err = encode_6b_curve(TYPE_DISTORTION, dist_16)
    shad_6b, shad_6b_dec, shad_6b_err = encode_6b_curve(TYPE_SHADING_LUMA, shad_16)

    return SonyConvertedProfile(
        entry=entry,
        distortion_16=dist_16,
        distortion_19=dist_19,
        shading_16=shad_16,
        ca_red_16=ca_r_16,
        ca_blue_16=ca_b_16,
        dist_9b=dist_9b,
        dist_9b_decoded=dist_9b_dec,
        dist_9b_rmse_pct=100.0 * dist_9b_err / DISTORTION_SCALE,
        shading_9b=shad_9b,
        shading_9b_decoded=shad_9b_dec,
        shading_9b_rmse_ev=shad_9b_err / SHADING_EV_SCALE,
        ca_r_9b=car_9b,
        ca_r_9b_decoded=car_9b_dec,
        ca_r_9b_rmse_pct=100.0 * car_9b_err / CA_SCALE,
        ca_b_9b=cab_9b,
        ca_b_9b_decoded=cab_9b_dec,
        ca_b_9b_rmse_pct=100.0 * cab_9b_err / CA_SCALE,
        dist_8b=dist_8b,
        dist_8b_decoded=dist_8b_dec,
        dist_8b_rmse_pct=100.0 * dist_8b_err / DISTORTION_SCALE,
        shading_8b=shad_8b,
        shading_8b_decoded=shad_8b_dec,
        shading_8b_rmse_ev=shad_8b_err / SHADING_EV_SCALE,
        ca_r_8b=car_8b,
        ca_b_8b=cab_8b,
        dist_6b=dist_6b,
        dist_6b_decoded=dist_6b_dec,
        dist_6b_rmse_pct=100.0 * dist_6b_err / DISTORTION_SCALE,
        shading_6b=shad_6b,
        shading_6b_decoded=shad_6b_dec,
        shading_6b_rmse_ev=shad_6b_err / SHADING_EV_SCALE,
    )


@dataclass
class OldAmtSubHeader:
    lens_id: int
    sub_type: int
    bpe: int
    unk5: int
    aperture_axis: List[int]  # +0x06 count, +0x08 values (delta Av stops from wide-open)
    zoom_axis: List[int]      # +0x18 count, +0x1a values (Sony focal/zoom encoder codes; 1 for primes)
    distance_axis: List[int]  # +0x2a count, +0x2c values (descending focus distance codes, 255=inf)
    data_offset: int


@dataclass
class OldAmtLensRecord:
    lens_id: int
    flags: int
    sub_offset: int
    sub_headers: List[OldAmtSubHeader]


def parse_oldamtcl(data: bytes) -> Tuple[int, int, List[OldAmtLensRecord]]:
    """Parse Sony's OldAmtCL.bin binary format (header + directory + 64-byte subheaders)."""
    magic, version, count, hdr_w3 = struct.unpack_from("<HHHH", data, 0)
    if magic != 0x4949:
        raise ValueError(f"Bad OldAmtCL magic: 0x{magic:04x} (expected 0x4949 'II')")
    lenses: List[OldAmtLensRecord] = []
    for i in range(count):
        lid, flags, suboff = struct.unpack_from("<HHI", data, 8 + i * 8)
        n_subs = bin(flags & 0x1F).count("1")
        subs: List[OldAmtSubHeader] = []
        for s in range(n_subs):
            so = suboff + s * 0x40
            slid, stype, bpe, unk5, na = struct.unpack_from("<HHBBH", data, so)
            a_ax = list(data[so + 8 : so + 8 + na])
            nz = struct.unpack_from("<H", data, so + 0x18)[0]
            z_ax = list(data[so + 0x1A : so + 0x1A + nz])
            nd = struct.unpack_from("<H", data, so + 0x2A)[0]
            d_ax = list(data[so + 0x2C : so + 0x2C + nd])
            dptr = struct.unpack_from("<I", data, so + 0x3C)[0]
            subs.append(OldAmtSubHeader(slid, stype, bpe, unk5, a_ax, z_ax, d_ax, dptr))
        lenses.append(OldAmtLensRecord(lid, flags, suboff, subs))
    return version, hdr_w3, lenses


def build_offline_oldamtcl_from_lcp(
    lens_id: int,
    converted_entries: Sequence[SonyConvertedProfile],
    bpe: int = 8,
) -> bytes:
    """Build an in-memory OldAmtCL.bin-compatible binary image from converted Adobe .lcp entries.

    RESEARCH / EMULATION ONLY — never written to real firmware or flashed to camera hardware.
    Matches exact 0x4047cc axis layout verified by Thumb-2 binary execution:
      +0x06/+0x08: aperture offset axis (delta from wide-open Av)
      +0x18/+0x1a: zoom / focal length axis
      +0x2a/+0x2c: focus distance axis (descending, 255=infinity)
      3D grid index order in 0x4047cc: ((iz * na) + ia) * nd + id
    """
    if bpe not in (6, 8):
        raise ValueError("bpe must be 6 or 8")
    focals = sorted({e.entry.focal_length_mm for e in converted_entries})
    apertures = sorted({e.entry.aperture_av for e in converted_entries})
    av_min = apertures[0]
    # Axis 0 (+0x08): delta aperture offset from wide-open (0, ..., in 1/8-stop codes)
    a_codes = [min(255, int(round((av - av_min) * 8.0))) for av in apertures]
    # Axis 1 (+0x1a): focal length / zoom encoder code
    z_codes = [min(255, int(round(f))) for f in focals]
    # Axis 2 (+0x2c): distance code (255 = infinity)
    d_codes = [255]

    grid: Dict[Tuple[float, float], SonyConvertedProfile] = {
        (c.entry.focal_length_mm, c.entry.aperture_av): c for c in converted_entries
    }

    b_shad = bytearray()
    b_car = bytearray()
    b_cab = bytearray()
    b_dist = bytearray()
    b_scol = bytearray()
    zero_rec = bytes(bpe)

    # Exact 0x4047cc layout: outer = zoom (axis1), middle = aperture (axis0), inner = distance (axis2)
    for f in focals:
        for av in apertures:
            prof = grid[(f, av)]
            if bpe == 8:
                b_shad.extend(prof.shading_8b)
                b_car.extend(prof.ca_r_8b)
                b_cab.extend(prof.ca_b_8b)
                b_dist.extend(prof.dist_8b)
            else:
                b_shad.extend(prof.shading_6b)
                r6, _, _ = encode_6b_curve(TYPE_CA_RED, prof.ca_red_16)
                b6, _, _ = encode_6b_curve(TYPE_CA_BLUE, prof.ca_blue_16)
                b_car.extend(r6)
                b_cab.extend(b6)
                b_dist.extend(prof.dist_6b)
            b_scol.extend(zero_rec)

    b_ca = bytes(b_car) + bytes(b_cab)

    suboff = 0x10
    data_start = suboff + 4 * 0x40
    off_shad = data_start
    off_ca = off_shad + len(b_shad)
    off_dist = off_ca + len(b_ca)
    off_scol = off_dist + len(b_dist)

    def make_subhdr(stype: int, dptr: int) -> bytes:
        buf = bytearray(0x40)
        struct.pack_into("<HHBBH", buf, 0, lens_id, stype, bpe, 1, len(a_codes))
        buf[8 : 8 + len(a_codes)] = bytes(a_codes)
        struct.pack_into("<H", buf, 0x18, len(z_codes))
        buf[0x1A : 0x1A + len(z_codes)] = bytes(z_codes)
        struct.pack_into("<H", buf, 0x2A, len(d_codes))
        buf[0x2C : 0x2C + len(d_codes)] = bytes(d_codes)
        struct.pack_into("<I", buf, 0x3C, dptr)
        return bytes(buf)

    out = bytearray()
    out.extend(struct.pack("<HHHH", 0x4949, 0x0100, 1, 0x0080))
    out.extend(struct.pack("<HHI", lens_id, 0x000F, suboff))
    out.extend(make_subhdr(0x0001, off_shad))
    out.extend(make_subhdr(0x0002, off_ca))
    out.extend(make_subhdr(0x0004, off_dist))
    out.extend(make_subhdr(0x0008, off_scol))
    out.extend(b_shad)
    out.extend(b_ca)
    out.extend(b_dist)
    out.extend(b_scol)
    return bytes(out)
