#!/usr/bin/env python3
"""Adobe Lens Correction Profile (.lcp, XMP/RDF XML) & Lensfun XML parser.

Implements the Adobe Camera Model (ACM) coordinate normalization and radial models:
- Distortion: r_d = r * (1 + k1*r^2 + k2*r^4 + k3*r^6)   (PerspectiveModel)
- Vignetting: falloff(r) = 1 + v1*r^2 + v2*r^4 + v3*r^6  -> gain(r) = 1 / falloff(r)
- Lateral CA: R/G and B/G radial distortion models relative to green baseline.

Note: In Adobe .lcp, ApertureValue is stored in APEX Av units: F = 2^(Av / 2),
e.g., Av = 2.970854 -> F/2.8, Av = 6.0 -> F/8.0.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "stCamera": "http://ns.adobe.com/photoshop/1.0/camera-profile",
}


@dataclass
class RadialPolyModel:
    focal_length_x: float
    focal_length_y: float
    image_x_center: float = 0.5
    image_y_center: float = 0.5
    scale_factor: float = 1.0
    k1: float = 0.0
    k2: float = 0.0
    k3: float = 0.0

    @property
    def max_acm_radius(self) -> float:
        """Maximum normalized ACM radius from optical center to sensor corner."""
        dx = max(self.image_x_center, 1.0 - self.image_x_center) / self.focal_length_x
        dy = max(self.image_y_center, 1.0 - self.image_y_center) / self.focal_length_y
        return math.hypot(dx, dy)

    def eval_radial_scale(self, r_norm_diag: float) -> float:
        """Evaluate distorted-to-ideal radial ratio s(t) = r_src / r_dst at normalized diagonal t in [0, 1]."""
        r = r_norm_diag * self.max_acm_radius
        r2 = r * r
        return self.scale_factor * (1.0 + self.k1 * r2 + self.k2 * r2 * r2 + self.k3 * r2 * r2 * r2)


@dataclass
class VignettePolyModel:
    focal_length_x: float
    focal_length_y: float
    image_x_center: float = 0.5
    image_y_center: float = 0.5
    v1: float = 0.0
    v2: float = 0.0
    v3: float = 0.0

    @property
    def max_acm_radius(self) -> float:
        dx = max(self.image_x_center, 1.0 - self.image_x_center) / self.focal_length_x
        dy = max(self.image_y_center, 1.0 - self.image_y_center) / self.focal_length_y
        return math.hypot(dx, dy)

    def eval_falloff(self, r_norm_diag: float) -> float:
        """Evaluate lens relative illumination falloff I(t)/I(0) at normalized diagonal t in [0, 1]."""
        r = r_norm_diag * self.max_acm_radius
        r2 = r * r
        val = 1.0 + self.v1 * r2 + self.v2 * r2 * r2 + self.v3 * r2 * r2 * r2
        return max(val, 0.05)

    def eval_gain(self, r_norm_diag: float) -> float:
        """Evaluate required shading compensation gain G(t) = 1 / falloff(t) >= 1.0."""
        return max(1.0 / self.eval_falloff(r_norm_diag), 1.0)


@dataclass
class LcpGridEntry:
    lens_name: str
    make: str
    model: str
    sensor_format_factor: float
    focal_length_mm: float
    aperture_av: float
    focus_distance_m: float
    distortion: RadialPolyModel
    vignette: Optional[VignettePolyModel] = None
    ca_red_green: Optional[RadialPolyModel] = None
    ca_blue_green: Optional[RadialPolyModel] = None

    @property
    def f_number(self) -> float:
        return 2.0 ** (self.aperture_av / 2.0)

    def eval_ca_red_ratio(self, r_norm_diag: float) -> float:
        """Relative radial magnification ratio r_red / r_green - 1."""
        if self.ca_red_green is None:
            return 0.0
        sg = self.distortion.eval_radial_scale(r_norm_diag)
        sr = self.ca_red_green.eval_radial_scale(r_norm_diag)
        return (sr / sg) - 1.0

    def eval_ca_blue_ratio(self, r_norm_diag: float) -> float:
        """Relative radial magnification ratio r_blue / r_green - 1."""
        if self.ca_blue_green is None:
            return 0.0
        sg = self.distortion.eval_radial_scale(r_norm_diag)
        sb = self.ca_blue_green.eval_radial_scale(r_norm_diag)
        return (sb / sg) - 1.0


def _get_float(elem: ET.Element, tag: str, default: float = 0.0) -> float:
    # Check both child element and RDF attribute form (Adobe .lcp uses both!)
    full = f"{{{NS['stCamera']}}}{tag}"
    if full in elem.attrib:
        return float(elem.attrib[full])
    child = elem.find(f"stCamera:{tag}", NS)
    if child is not None and child.text is not None:
        return float(child.text.strip())
    return default


def _get_str(elem: ET.Element, tag: str, default: str = "") -> str:
    full = f"{{{NS['stCamera']}}}{tag}"
    if full in elem.attrib:
        return elem.attrib[full].strip()
    child = elem.find(f"stCamera:{tag}", NS)
    if child is not None and child.text is not None:
        return child.text.strip()
    return default


def _parse_radial(elem: ET.Element) -> RadialPolyModel:
    return RadialPolyModel(
        focal_length_x=_get_float(elem, "FocalLengthX", 1.0),
        focal_length_y=_get_float(elem, "FocalLengthY", 1.5),
        image_x_center=_get_float(elem, "ImageXCenter", 0.5),
        image_y_center=_get_float(elem, "ImageYCenter", 0.5),
        scale_factor=_get_float(elem, "ScaleFactor", 1.0),
        k1=_get_float(elem, "RadialDistortParam1", 0.0),
        k2=_get_float(elem, "RadialDistortParam2", 0.0),
        k3=_get_float(elem, "RadialDistortParam3", 0.0),
    )


def parse_lcp_file(path: Path | str) -> List[LcpGridEntry]:
    """Parse an Adobe .lcp (XMP/RDF XML) file into a list of LcpGridEntry records."""
    tree = ET.parse(path)
    root = tree.getroot()
    entries: List[LcpGridEntry] = []

    for li in root.findall(".//photoshop:CameraProfiles/rdf:Seq/rdf:li", NS):
        pmodel = li.find("stCamera:PerspectiveModel", NS)
        if pmodel is None:
            continue
        dist = _parse_radial(pmodel)
        v_elem = pmodel.find("stCamera:VignetteModel", NS)
        vig = None
        if v_elem is not None:
            vig = VignettePolyModel(
                focal_length_x=_get_float(v_elem, "FocalLengthX", dist.focal_length_x),
                focal_length_y=_get_float(v_elem, "FocalLengthY", dist.focal_length_y),
                image_x_center=_get_float(v_elem, "ImageXCenter", dist.image_x_center),
                image_y_center=_get_float(v_elem, "ImageYCenter", dist.image_y_center),
                v1=_get_float(v_elem, "VignetteModelParam1", 0.0),
                v2=_get_float(v_elem, "VignetteModelParam2", 0.0),
                v3=_get_float(v_elem, "VignetteModelParam3", 0.0),
            )
        ca_r_elem = pmodel.find("stCamera:ChromaticRedGreenModel", NS)
        ca_b_elem = pmodel.find("stCamera:ChromaticBlueGreenModel", NS)
        entries.append(
            LcpGridEntry(
                lens_name=_get_str(li, "LensPrettyName", _get_str(li, "Lens", "Unknown Lens")),
                make=_get_str(li, "Make", ""),
                model=_get_str(li, "Model", ""),
                sensor_format_factor=_get_float(li, "SensorFormatFactor", 1.0),
                focal_length_mm=_get_float(li, "FocalLength", 50.0),
                aperture_av=_get_float(li, "ApertureValue", 4.0),
                focus_distance_m=_get_float(li, "FocusDistance", 10.0),
                distortion=dist,
                vignette=vig,
                ca_red_green=_parse_radial(ca_r_elem) if ca_r_elem is not None else None,
                ca_blue_green=_parse_radial(ca_b_elem) if ca_b_elem is not None else None,
            )
        )
    return entries


def parse_lensfun_ptlens(
    focal_mm: float,
    a: float,
    b: float,
    c: float,
    k1_vig: float = 0.0,
    k2_vig: float = 0.0,
    k3_vig: float = 0.0,
    vr_tca: float = 1.0,
    vb_tca: float = 1.0,
    crop_factor: float = 1.0,
    aperture_f: float = 2.8,
    focus_distance_m: float = 10.0,
    lens_name: str = "Lensfun Profile",
) -> LcpGridEntry:
    """Convert a Lensfun PTLens calibration (r_src = r*(a*r^3 + b*r^2 + c*r + (1-a-b-c)))
    plus Lensfun PA vignetting & linear TCA into an equivalent LcpGridEntry by least-squares fit
    onto the even-order radial basis (r^2, r^4, r^6) on full-frame 36x24 mm."""
    # Sample PTLens on normalized half-height radius (Lensfun r=1 at half short edge = 12mm -> corner = sqrt(1.5^2+1)=1.80278)
    # Using normalized diagonal t in [0, 1] directly via ACM focal_length_x/y:
    fx = focal_mm / (36.0 / crop_factor)
    fy = focal_mm / (24.0 / crop_factor)
    max_acm = math.hypot(0.5 / fx, 0.5 / fy)
    # Build 3x3 normal equations for y(t) = (r_src/r_dst) - 1 ~= k1*r^2 + k2*r^4 + k3*r^6
    # where Lensfun r_lf = t * sqrt(1.5^2 + 1) = t * 1.8027756377
    lf_corner = math.hypot(1.5, 1.0)
    d = 1.0 - a - b - c
    # Solve 3x3 linear system via simple Gaussian elimination (zero external deps!)
    A = [[0.0] * 3 for _ in range(3)]
    B = [0.0] * 3
    for idx in range(1, 65):
        t = idx / 64.0
        r_lf = t * lf_corner
        s_lf = a * (r_lf ** 3) + b * (r_lf ** 2) + c * r_lf + d
        y = s_lf - 1.0
        r_acm = t * max_acm
        r2 = r_acm * r_acm
        phi = [r2, r2 * r2, r2 * r2 * r2]
        for i in range(3):
            B[i] += phi[i] * y
            for j in range(3):
                A[i][j] += phi[i] * phi[j]
    k1, k2, k3 = _solve_3x3(A, B)

    # Convert Lensfun PA vignetting (r_lf_diag in [0,1]: 1 + k1*r^2 + k2*r^4 + k3*r^6) to ACM radius
    scale_r = 1.0 / max_acm
    v1 = k1_vig * (scale_r ** 2)
    v2 = k2_vig * (scale_r ** 4)
    v3 = k3_vig * (scale_r ** 6)

    dist = RadialPolyModel(fx, fy, 0.5, 0.5, 1.0, k1, k2, k3)
    vig = VignettePolyModel(fx, fy, 0.5, 0.5, v1, v2, v3)
    ca_r = RadialPolyModel(fx, fy, 0.5, 0.5, vr_tca, k1, k2, k3)
    ca_b = RadialPolyModel(fx, fy, 0.5, 0.5, vb_tca, k1, k2, k3)
    av = 2.0 * math.log2(aperture_f)
    return LcpGridEntry(
        lens_name=lens_name,
        make="SONY",
        model="ILCE-7CM2",
        sensor_format_factor=crop_factor,
        focal_length_mm=focal_mm,
        aperture_av=av,
        focus_distance_m=focus_distance_m,
        distortion=dist,
        vignette=vig,
        ca_red_green=ca_r,
        ca_blue_green=ca_b,
    )


def _solve_3x3(A: List[List[float]], B: List[float]) -> Tuple[float, float, float]:
    M = [row[:] + [B[i]] for i, row in enumerate(A)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        pv = M[col][col]
        if abs(pv) < 1e-18:
            return (0.0, 0.0, 0.0)
        for r in range(col + 1, 3):
            f = M[r][col] / pv
            for c in range(col, 4):
                M[r][c] -= f * M[col][c]
    x = [0.0, 0.0, 0.0]
    for r in range(2, -1, -1):
        s = M[r][3] - sum(M[r][c] * x[c] for c in range(r + 1, 3))
        x[r] = s / M[r][r]
    return (x[0], x[1], x[2])
