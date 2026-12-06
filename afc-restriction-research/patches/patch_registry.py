#!/usr/bin/env python3
"""Offline candidate patch definitions, byte-level verifier, and read-only copy applicator.

SAFETY BOUNDARIES:
- NEVER overwrites original cpapp-b.bin or any file inside a7c2-qemu/.
- NEVER generates flashable BODYDATA.DAT packages or modifies OEM security/signing.
- Applies patches ONLY to in-memory bytearrays or explicit temporary research copies.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

CP_BASE = 0x108000
_SONY_DIR_ENV = os.environ.get("A7C2_SONY_DIR")
_FALLBACK_QEMU = (
    str(Path(_SONY_DIR_ENV) / "a7c2-qemu")
    if _SONY_DIR_ENV
    else str(Path(__file__).resolve().parents[3] / "a7c2-qemu")
)
_DEFAULT_QEMU_DIR = Path(os.environ.get("A7C2_QEMU_DIR", _FALLBACK_QEMU))
CP_PATH = Path(
    os.environ.get(
        "A7C2_CP_PATH",
        str(_DEFAULT_QEMU_DIR / "runtime/analysis/menu-root/cp/cpapp-b.bin"),
    )
)
CP_SHA256 = "f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428"
BODYDATA_SHA256 = "eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31"
PATCH_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class PatchHunk:
    va: int
    file_offset: int
    orig_hex: str
    patched_hex: str
    orig_asm: str
    patched_asm: str
    thumb2_boundary: str
    reg_flag_impact: str
    kind: str = "code"  # "code" or "data"


@dataclass(frozen=True)
class CandidatePatch:
    patch_id: str
    priority: str  # P1, P2, P3, P4
    title: str
    recommended: bool
    firmware_version: str
    target_binary: str
    orig_sha256: str
    bodydata_sha256: str
    hunks: List[PatchHunk]
    control_flow_change: str
    restriction_lifted: str
    impact_scope: str
    sony_lens_impact: str
    legacy_3p_safety: str
    rollback_method: str
    verified_scope: List[str]
    unverified_scope: List[str]

    def to_raw_edits(self) -> List[Tuple[int, bytes]]:
        return [(h.file_offset, bytes.fromhex(h.patched_hex)) for h in self.hunks]


CANDIDATE_PATCHES: Dict[str, CandidatePatch] = {
    "P1a_cmd0a_telemetry_gates": CandidatePatch(
        patch_id="P1a_cmd0a_telemetry_gates",
        priority="P1",
        title="局部解除 cmd 0x0a 遥测位图两处目标调用点门控（0xa9200c & 0xa9217a）",
        recommended=False,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0xA9200C,
                file_offset=0x98A00C,
                orig_hex="40f08280",
                patched_hex="00bf00bf",
                orig_asm="bne.w 0xa92114",
                patched_asm="nop; nop",
                thumb2_boundary="单条 32-bit Thumb-2 条件分支 (4B, 2B 对齐) -> 两条 16-bit Thumb NOP (2B+2B=4B)，无跨指令边界破坏",
                reg_flag_impact="r0..r12 与 CPSR(N,Z,C,V) 零修改；原 0xa9200a cmp r0,#0 产生的标志位直接跌落至 0xa92010 并被后续 tst.w 覆盖",
                kind="code",
            ),
            PatchHunk(
                va=0xA9217A,
                file_offset=0x98A17A,
                orig_hex="98bb",
                patched_hex="00bf",
                orig_asm="cbnz r0, 0xa921e4",
                patched_asm="nop",
                thumb2_boundary="单条 16-bit Thumb CBNZ 指令 (2B, 2B 对齐) -> 单条 16-bit Thumb NOP (2B)，边界完全一致",
                reg_flag_impact="CBNZ 本身不读写 CPSR；替换为 NOP 后 r0..r12 与 CPSR 零变化，随后 0xa9217c cmp.w r8,#5 立即重写标志位",
                kind="code",
            ),
        ],
        control_flow_change="在 0xa91e96 内部，使 Z=1 第三方镜头不再跳过 0xa92010..0xa92113（cmd 0x05 字段 0x12/0x13/0x14/0x18 判定块）及 0xa9217c..0xa921e3（cmd 0x06 字段 0x48/0x49/0x4a 判定块）。",
        restriction_lifted="仅解除 0xa91e96 内两处局部遥测位图跳过分支；反事实实验 E1 证实因上游双锁（0xa99352 清零 P[0x15b..0x161] 及 z_mask 清零 support[0x5a]），单独打 P1a 不会实际置位这 7 个比特，必须配合能力位保留才生效。",
        impact_scope="仅限 cmd 0x0a VSync 遥测位图构建函数 0xa91e96；不修改 0xa9902a()、LensModelID 或任何控制路径。",
        sony_lens_impact="无任何行为变化（Z=0 路径原即不跳转，NOP 与未跳转分支完全等价）。",
        legacy_3p_safety="高（Group F 不支持能力位的镜头因 P[0x15b..0x161]=0、support[0x5a]=0 仍自动保持 0，不会错误请求不支持的字段）。",
        rollback_method="将 raw 0x98a00c 恢复为 40 f0 82 80，raw 0x98a17a 恢复为 98 bb，并校验 cpapp-b.bin SHA256 == f5a47758...56a1428。",
        verified_scope=[
            "STATIC_CONFIRMED: objdump 逐字节核验 Thumb-2 指令边界与编码",
            "EMULATION_CONFIRMED: Thumb-2 仿真验证双锁效应、Sony 零变化与 Group F 安全回退",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 未在真机执行刷写或实镜总线抓包",
        ],
    ),
    "P1b_ec_packet_gates": CandidatePatch(
        patch_id="P1b_ec_packet_gates",
        priority="P1",
        title="局部解除 cmd 0x35 & cmd 0x28 EC 状态包清洗调用点门控（0xa86cf0 & 0xa86e68）",
        recommended=False,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0xA86CF0,
                file_offset=0x97ECF0,
                orig_hex="02d1",
                patched_hex="02e0",
                orig_asm="bne 0xa86cf8",
                patched_asm="b 0xa86cf8",
                thumb2_boundary="单条 16-bit Thumb 条件分支 BNE (2B) -> 单条 16-bit Thumb 无条件短跳转 B (2B)，目标同为 PC+4+4=0xa86cf8",
                reg_flag_impact="无条件跳转不修改任何通用寄存器或 CPSR；跳过 0xa86cf2..0xa86cf7（0xa993f4 调用），抵达 0xa86cf8 时 r4/r5/r6/r8/r9 完整保留",
                kind="code",
            ),
            PatchHunk(
                va=0xA86E68,
                file_offset=0x97EE68,
                orig_hex="02d1",
                patched_hex="02e0",
                orig_asm="bne 0xa86e70",
                patched_asm="b 0xa86e70",
                thumb2_boundary="单条 16-bit Thumb 条件分支 BNE (2B) -> 单条 16-bit Thumb 无条件短跳转 B (2B)，目标同为 PC+4+4=0xa86e70",
                reg_flag_impact="不修改任何寄存器或 CPSR；跳过 0xa86e6a..0xa86e6f（0xa993ca 调用），抵达 0xa86e70 时 r4/r5/r6/r8 完整保留",
                kind="code",
            ),
        ],
        control_flow_change="在 cmd 0x35 解析器 0xa86ca6 与 cmd 0x28 解析器 0xa86e30 中，无论 Z-Flag 值如何均跳过清洗子函数 0xa993f4 / 0xa993ca，直接进入 EC 环形缓冲写入。",
        restriction_lifted="单锁生效：保留第三方镜头 cmd 0x35/0x28 的 buf[0x09] 原始状态位（不再强置 bit 0=1 并抹除 bits 7:3）、保留 cmd 0x35 buf[0x24..0x27] (4B) 及 cmd 0x28 buf[0x18..0x20] (9B) + buf[0x23] (1B) 并透传至 0x1ac09f6 环形缓冲。",
        impact_scope="仅影响 cmd 0x35/0x28 EC/光圈曝光状态包路径（非 AF-C 异步驱动核心路径）；不修改 0xa9902a() 或 LensModelID。",
        sony_lens_impact="无任何行为变化（Z=0 原即跳转至 0xa86cf8 / 0xa86e70）。",
        legacy_3p_safety="中（需确认旧第三方镜头在 cmd 0x28 buf[0x18..0x20] 未填充垃圾字节，否则下游 0xa84d8e/0xa84db0 可能读入异常值）。",
        rollback_method="将 raw 0x97ecf0 与 raw 0x97ee68 恢复为 02 d1，并校验 cpapp-b.bin SHA256。",
        verified_scope=[
            "STATIC_CONFIRMED: objdump 核验 BNE->B 编码与跳转偏移 +4",
            "EMULATION_CONFIRMED: Thumb-2 仿真确认 0x1ac09f6[0x0e..0x16] 与 buf[0x09] 完整保留且 Sony 零变化",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 未在真机验证实镜 cmd 0x28/0x35 保留字段对曝光/光圈的长期稳定性",
        ],
    ),
    "P2a_afc_zmask_data_only": CandidatePatch(
        patch_id="P2a_afc_zmask_data_only",
        priority="P2",
        title="[推荐主补丁] 仅修改 AF-C 异步驱动/高频位置/驱动频率专用命令掩码（0x404e70 纯数据 4 字节）",
        recommended=True,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0x404E70,
                file_offset=0x2FCE70,
                orig_hex="000c0000",
                patched_hex="ff0f0040",
                orig_asm=".byte 0x00, 0x0c, 0x00, 0x00  @ z_mask[8..11] (仅允许 0x4b, 0x4c)",
                patched_asm=".byte 0xff, 0x0f, 0x00, 0x40  @ z_mask[8..11] (按镜头实际声明放行 0x41..0x4a & 0x5f)",
                thumb2_boundary="纯只读常量数据表（13 字节 z_mask 0x404e68..0x404e74 的第 8..11 字节），修改 0 条机器指令，零指令边界风险",
                reg_flag_impact="零代码修改，无任何寄存器或 CPSR 副作用；0x404e38 (cbz r2, 0x404e60) 仍强制先与镜头自身 cmd 0x01 声明位图按位与",
                kind="data",
            ),
        ],
        control_flow_change="在 0x404de0(cmd_id) 中，对 Z=1 第三方镜头仅额外允许其自身 cmd 0x01 已声明的 11 条 AF-C 专用命令：0x41/0x42 (PosCycle 子 VSync 位置回报)、0x43 (异步 BL:MOVE_FC)、0x44..0x49 (异步速度驱动 MoveFcVel2/搜索/立即完成)、0x4a (连拍 AF 同步) 与 0x5f (LENS_DRIVE_FREQUENCY_A)；其余 21 条非 AF-C 扩展命令（0x4e..0x5e、0x60..0x63）继续保持封禁。",
        restriction_lifted="一次性且最小范围解除全部 87 处 AF-C 异步能力闸门（0xa98ace 44 处、0xa98b02 19 处、0xa98b50 1 处、0xa98b6c 13 处、0xa98b88 4 处、0xa98ba4 6 处），使支持异步命令的现代第三方镜头从 VSync 同步队列（cmd 0x1d/0x3c）切回即时异步通道（0x406238 -> cmd 0x43/0x49/0x41）并启用 0xa5be82 快速完成路径。",
        impact_scope="仅影响 0x404de0 对 Z=1 镜头的 11 条 AF-C 命令支持位；保留真实 LensModelID、保留 Z-Flag、不触碰 DividedInfo / 呼吸补偿 / 协同防抖 / 光圈驱动力表 / 畸变表。",
        sony_lens_impact="绝对零影响（Z=0 路径在 0x404e36 跳转至 0xf8f997 normal_mask，根本不读取 0x404e68 z_mask）。",
        legacy_3p_safety="极高（Group F 未在 cmd 0x01 声明 0x41..0x4a/0x5f 的旧第三方镜头在 0x404e38 即被过滤返回 0，自动安全回退至同步 cmd 0x1d/0x3c）。",
        rollback_method="将 raw 0x2fce70..0x2fce73 恢复为 00 0c 00 00，校验 cpapp-b.bin SHA256。",
        verified_scope=[
            "STATIC_CONFIRMED: 逐位核验 0x404e68 13B 掩码位映射及 87 处下游消费方",
            "EMULATION_CONFIRMED: Thumb-2 仿真证实 Sigma 切入 0x41/0x43/0x49 异步通路、Sony 100% 零变化、Group F 100% 安全回退",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 需真机非侵入总线抓包确认目标 Sigma/Tamron 实镜 cmd 0x01 是否真正置位 0x41..0x4a/0x5f 及固件对异步帧时序的兼容度",
        ],
    ),
    "P2b_cmd3d_afc_caps": CandidatePatch(
        patch_id="P2b_cmd3d_afc_caps",
        priority="P2",
        title="[推荐配套补丁] 仅在 0xa99352 保留 AF-C 专用 cmd 0x3d 能力位（P[0x160]/P[0x162]/P[0x176..177]）",
        recommended=True,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0xA9936A,
                file_offset=0x99136A,
                orig_hex="9970",
                patched_hex="00bf",
                orig_asm="strb r1, [r3, #2]   @ 清零 P[0x160] (16-bit 0xFFFF 对焦范围标志 bit 7)",
                patched_asm="nop",
                thumb2_boundary="单条 16-bit Thumb STRB (2B) -> 16-bit Thumb NOP (2B)",
                reg_flag_impact="r1=0、r3=P+0x15e 及 CPSR 零变化；仅跳过对 P[0x160] 的清零",
                kind="code",
            ),
            PatchHunk(
                va=0xA9936E,
                file_offset=0x99136E,
                orig_hex="1971",
                patched_hex="00bf",
                orig_asm="strb r1, [r3, #4]   @ 清零 P[0x162] (cmd 0x43 扩展参数 bit 0 & PosCycle bit 1)",
                patched_asm="nop",
                thumb2_boundary="单条 16-bit Thumb STRB (2B) -> 16-bit Thumb NOP (2B)",
                reg_flag_impact="r1/r3/CPSR 零变化；仅跳过对 P[0x162] 的清零",
                kind="code",
            ),
            PatchHunk(
                va=0xA9938A,
                file_offset=0x99138A,
                orig_hex="1621",
                patched_hex="1321",
                orig_asm="movs r1, #0x16      @ bzero(P+0x163, 22) 清零 P[0x163..0x178]",
                patched_asm="movs r1, #0x13      @ bzero(P+0x163, 19) 仅清零 P[0x163..0x175]，保留 P[0x176..0x178]",
                thumb2_boundary="单条 16-bit Thumb MOVS 立即数 (2B) -> 同长 16-bit MOVS (2B)",
                reg_flag_impact="r1 由 0x16 变为 0x13（同为非零正数，N=0, Z=0 完全一致），随后 0xa9938c 调用 bzero(0x61ed00)",
                kind="code",
            ),
        ],
        control_flow_change="在 cmd 0x3d 清洗器 0xa99352 内不改变任何分支流，仅保留镜头原生上报的 P[0x160] (16-bit 对焦范围)、P[0x162] (cmd 0x43 扩展字与 PosCycle 模式) 及 P[0x176..0x177] (cmd 0x5f 最大驱动频率)，其余全部非 AF-C 扩展位继续清零。",
        restriction_lifted="解除 0xa4adee/0xa4ae1a 的 0x7FFF 半量程对焦目标限幅（恢复完整 0xFFFF 量程）、启用 0x3e9cd4 的 cmd 0x43 扩展 16-bit 参数、并与 P2a 配合使 0x404a6c 能够发送 cmd 0x5f 真实最大驱动频率。",
        impact_scope="仅在 Z=1 路径执行 0xa99352 时生效；不开放 19 点畸变（P[0x15b/15d]）、变焦方向（P[0x15c]）、高速光圈（P[0x15c/15f]）或防抖偏移周期（P[0x161]）。",
        sony_lens_impact="绝对零影响（Z=0 路径在 0x40afbe 跳过 0xa99352）。",
        legacy_3p_safety="极高（Group F 不支持 16-bit/驱动频率的镜头其原始 cmd 0x3d 这些字节本身即为 0，保留后仍安全限幅于 0x7FFF 且不发 cmd 0x5f）。",
        rollback_method="将 raw 0x99136a 恢复为 99 70、0x99136e 恢复为 19 71、0x99138a 恢复为 16 21，校验 SHA256。",
        verified_scope=[
            "STATIC_CONFIRMED: objdump 核验 3 处 16-bit Thumb 指令边界与 bzero 长度边界",
            "EMULATION_CONFIRMED: Thumb-2 仿真证实目标 0xb800 不再被截断至 0x7fff、cmd 0x43 ext_flag=True、与 P2a 组合可发 cmd 0x5f=480，且 Sony 与 Group F 行为安全",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 需真机抓包确认目标第三方镜头 cmd 0x3d 的 P[0x160]/P[0x162]/P[0x176..177] 真实载荷语义与索尼机身一致",
        ],
    ),
    "P3_cmd06_afc_feedback": CandidatePatch(
        patch_id="P3_cmd06_afc_feedback",
        priority="P3",
        title="仅在 0xa9951c 保留 cmd 0x06 field 0x41 AF-C 反馈控制参数（次级位置与 2-bit 序号位）",
        recommended=False,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0xA9956E,
                file_offset=0x99156E,
                orig_hex="c170",
                patched_hex="00bf",
                orig_asm="strb r1, [r0, #3]   @ 清零 cmd 0x06 field 0x41[3] ([0x19f2ecc+0x04] 高字节)",
                patched_asm="nop",
                thumb2_boundary="16-bit Thumb STRB (2B) -> 16-bit NOP (2B)",
                reg_flag_impact="r0/r1/CPSR 零变化",
                kind="code",
            ),
            PatchHunk(
                va=0xA99570,
                file_offset=0x991570,
                orig_hex="8170",
                patched_hex="00bf",
                orig_asm="strb r1, [r0, #2]   @ 清零 cmd 0x06 field 0x41[2] ([0x19f2ecc+0x04] 低字节)",
                patched_asm="nop",
                thumb2_boundary="16-bit Thumb STRB (2B) -> 16-bit NOP (2B)",
                reg_flag_impact="r0/r1/CPSR 零变化",
                kind="code",
            ),
            PatchHunk(
                va=0xA99574,
                file_offset=0x991574,
                orig_hex="01f01001",
                patched_hex="01f07001",
                orig_asm="and r1, r1, #0x10   @ 抹除 field 0x41[4] bits[6:5] (0xa5f958 读取)",
                patched_asm="and r1, r1, #0x70   @ 保留 bits[6:4]，继续屏蔽未知 bits 7,3:0",
                thumb2_boundary="32-bit Thumb-2 AND (imm12) 4B -> 同长 32-bit AND (imm12) 4B，仅改 imm8 0x10->0x70",
                reg_flag_impact="S=0 不修改 CPSR，r1 保留 bits[6:4] 供 0xa5f958 正确读取 2-bit 状态序号",
                kind="code",
            ),
        ],
        control_flow_change="在 VSync cmd 0x06 清洗器 0xa9951c 内部不改变控制流，仅停止抹除 field 0x41 的辅助对焦位置（[0x19f2ecc+0x04]）及 0xa5f958 所读的 bits[6:5] 状态字段；field 0x40/0x42/0x43/0x44 其余清洗规则保持不变。",
        restriction_lifted="解除每帧 VSync 对 cmd 0x06 field 0x41 对焦反馈字节 [2..3] 与 byte[4] bits[6:5] 的覆盖清洗，使 AF-C 反馈状态机读取到镜头真实回报值。",
        impact_scope="仅限 Z=1 镜头在 VSync 收到 cmd 0x06 field 0x41 时生效；不修改非对焦字段。",
        sony_lens_impact="绝对零影响（Z=0 路径在 0x4057a4 跳过 0xa9951c）。",
        legacy_3p_safety="中高（仅保留 bits[6:4] 与次级位置字，仍屏蔽未知位 7,3:0；但需真机确认旧镜 field 0x41[2..3] 语义稳定）。",
        rollback_method="将 raw 0x99156e 恢复为 c1 70、0x991570 恢复为 81 70、0x991574 恢复为 01 f0 10 01，校验 SHA256。",
        verified_scope=[
            "STATIC_CONFIRMED: objdump 核验 3 处指令编码与 0xa5f958 消费者偏移",
            "EMULATION_CONFIRMED: Thumb-2 仿真证实 field 0x41 次级位置与 0xa5f958 返回值恢复，Sony 零变化",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 未在真机验证实镜 field 0x41[2..4] 在连拍追踪下的数值一致性",
        ],
    ),
    "P4_local_z_proxy_cmd_filter": CandidatePatch(
        patch_id="P4_local_z_proxy_cmd_filter",
        priority="P4",
        title="局部镜头身份代理（仅在 0x404e26 将 0xa9902a 返回值代理为 0，保留全局 Z-Flag 与真实 LensModelID）",
        recommended=False,
        firmware_version="ILCE-7CM2 2.01 ALLLANG",
        target_binary="cpapp-b.bin",
        orig_sha256=CP_SHA256,
        bodydata_sha256=BODYDATA_SHA256,
        hunks=[
            PatchHunk(
                va=0x404E26,
                file_offset=0x2FCE26,
                orig_hex="94f200f1",
                patched_hex="002000bf",
                orig_asm="bl 0xa9902a         @ 在 0x404de0 内查询 Z-Flag",
                patched_asm="movs r0, #0; nop    @ 仅在 0x404de0 内局部代理为 Z=0",
                thumb2_boundary="单条 32-bit Thumb-2 BL (4B) -> 16-bit MOVS + 16-bit NOP (2B+2B=4B)，边界严格对齐",
                reg_flag_impact="r0=0，设置 N=0,Z=1（但紧接 0x404e34 ands r2,r4 立即覆写 N/Z，无任何标志位消费者受影响），r1..r6/sp/lr 完好；不调用 0xa9902a 不修改 lr",
                kind="code",
            ),
        ],
        control_flow_change="仅在 LIF 命令过滤器 0x404de0 内绕过 z_mask 分支改用 normal_mask (0xf8f997)，而全局 [0x1b1ad1d] 仍为 1、真实 LensModelID 仍保留且其余 11 处 0xa9902a 调用点不受影响。",
        restriction_lifted="放行第三方镜头自身在 cmd 0x01 中声明的全部 98 条 LIF 命令（含 AF-C 0x41..0x4a/0x5f 及非 AF-C 的 0x4e/0x50/0x51..0x53/0x5a/0x5b/0x5c 等）。",
        impact_scope="影响面大于 P2a（额外开放非 AF-C 扩展命令如 0x50/0x5a/0x5b/0x5c），因此优先级低于纯数据最小补丁 P2a；明显优于全局改写 0xa9902a 或全局伪造 LensModelID。",
        sony_lens_impact="无功能变化（Z=0 路径原即返回 r0=0 并走 normal_mask）。",
        legacy_3p_safety="高（0x404e3e cbz r2 仍强制检查镜头自身 cmd 0x01 声明位，Group F 旧镜仍自动回退；但对声明了 0x50/0x5a/0x5b 等非 AF-C 命令但实现不完整的镜头风险高于 P2a）。",
        rollback_method="将 raw 0x2fce26..0x2fce29 恢复为 94 f2 00 f1，校验 cpapp-b.bin SHA256。",
        verified_scope=[
            "STATIC_CONFIRMED: objdump 核验 BL->MOVS+NOP 指令边界与寄存器活跃性",
            "EMULATION_CONFIRMED: Thumb-2 仿真证实 0x404de0 放行全部镜头声明命令且全局 Z-Flag 保持 1",
        ],
        unverified_scope=[
            "HARDWARE_CONFIRMED: 未在真机验证放行 0x50/0x5a/0x5b/0x5c 等非 AF-C 扩展命令的兼容性",
        ],
    ),
}


def disasm_snippet(code: bytes, base_va: int) -> str:
    """Disassemble a Thumb-2 byte snippet via llvm-objdump using a minimal ELF32-ARM wrapper."""
    shstr = b"\x00.text\x00.symtab\x00.strtab\x00.shstrtab\x00"
    strtab = b"\x00$t\x00"
    text_off = 0x100
    sym_off = text_off + ((len(code) + 15) & ~15)
    syms = struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0) + struct.pack("<IIIBBH", 1, base_va, 0, 0, 0, 1)
    str_off = sym_off + len(syms)
    shstr_off = str_off + len(strtab)
    shoff = (shstr_off + len(shstr) + 15) & ~15
    ehdr = struct.pack(
        "<16sHHIIIIIHHHHHH",
        b"\x7fELF\x01\x01\x01\x00" + b"\x00" * 8,
        2, 40, 1, base_va, 0, shoff, 0x05000000, 52, 0, 0, 40, 5, 4,
    )
    shdrs = b"".join([
        struct.pack("<10I", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        struct.pack("<10I", 1, 1, 6, base_va, text_off, len(code), 0, 0, 4, 0),
        struct.pack("<10I", 7, 2, 0, 0, sym_off, len(syms), 3, 2, 4, 16),
        struct.pack("<10I", 15, 3, 0, 0, str_off, len(strtab), 0, 0, 1, 0),
        struct.pack("<10I", 23, 3, 0, 0, shstr_off, len(shstr), 0, 0, 1, 0),
    ])
    blob = bytearray(shoff + len(shdrs))
    blob[0:len(ehdr)] = ehdr
    blob[text_off:text_off + len(code)] = code
    blob[sym_off:sym_off + len(syms)] = syms
    blob[str_off:str_off + len(strtab)] = strtab
    blob[shstr_off:shstr_off + len(shstr)] = shstr
    blob[shoff:shoff + len(shdrs)] = shdrs

    with tempfile.NamedTemporaryFile(suffix=".elf", delete=False) as tf:
        tf.write(blob)
        elf_path = tf.name
    try:
        out = subprocess.check_output(
            ["objdump", "-d", "--triple=thumbv7-none-eabi", elf_path],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        lines = [ln.strip() for ln in out.splitlines() if ":\t" in ln or ": " in ln]
        return " | ".join(lines)
    finally:
        Path(elf_path).unlink(missing_ok=True)


def verify_and_export_all(cp_path: Path = CP_PATH, out_dir: Path = PATCH_DIR) -> Dict[str, dict]:
    """Verify every hunk against unmodified cpapp-b.bin and write offline JSON + hex patch artifacts."""
    raw = cp_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if sha != CP_SHA256:
        raise RuntimeError(f"Original cpapp-b.bin SHA256 mismatch: {sha}")

    summary = {}
    for pid, patch in CANDIDATE_PATCHES.items():
        hunk_checks = []
        patched_copy = bytearray(raw)
        for h in patch.hunks:
            assert h.va - CP_BASE == h.file_offset, f"Offset mismatch in {pid}"
            orig_b = bytes.fromhex(h.orig_hex)
            new_b = bytes.fromhex(h.patched_hex)
            assert len(orig_b) == len(new_b), f"Length mismatch in {pid}"
            actual = raw[h.file_offset : h.file_offset + len(orig_b)]
            if actual != orig_b:
                raise RuntimeError(
                    f"{pid} @ 0x{h.va:x}: expected {orig_b.hex()}, got {actual.hex()}"
                )
            patched_copy[h.file_offset : h.file_offset + len(new_b)] = new_b
            hunk_checks.append({
                "va": f"0x{h.va:x}",
                "file_offset": f"0x{h.file_offset:x}",
                "len": len(orig_b),
                "orig_hex": h.orig_hex,
                "patched_hex": h.patched_hex,
                "orig_disasm": disasm_snippet(orig_b, h.va) if h.kind == "code" else h.orig_asm,
                "patched_disasm": disasm_snippet(new_b, h.va) if h.kind == "code" else h.patched_asm,
            })

        patched_sha = hashlib.sha256(patched_copy).hexdigest()
        doc = asdict(patch)
        doc["patched_in_memory_sha256"] = patched_sha
        doc["objdump_verification"] = hunk_checks
        doc["safety_notice"] = (
            "OFFLINE RESEARCH PATCH ONLY. Do NOT flash to camera hardware. "
            "Original cpapp-b.bin must remain unmodified."
        )
        (out_dir / f"{pid}.patch.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")

        # Also export human-readable unified hex patch file (.hexpatch)
        lines = [
            f"# Offline Research Patch: {pid} ({patch.priority})",
            f"# Target: {patch.target_binary} ({patch.firmware_version})",
            f"# Original SHA256: {patch.orig_sha256}",
            f"# Expected Patched Copy SHA256: {patched_sha}",
            "# WARNING: Research & local emulation ONLY. Never overwrite original firmware or flash camera.",
            "",
        ]
        for h in patch.hunks:
            lines.append(f"VA=0x{h.va:08x} OFFSET=0x{h.file_offset:08x} ORIG={h.orig_hex} NEW={h.patched_hex} # {h.orig_asm} -> {h.patched_asm}")
        (out_dir / f"{pid}.hexpatch").write_text("\n".join(lines) + "\n")

        summary[pid] = {
            "priority": patch.priority,
            "recommended": patch.recommended,
            "total_bytes": sum(len(bytes.fromhex(h.orig_hex)) for h in patch.hunks),
            "patched_copy_sha256": patched_sha,
            "hunks": hunk_checks,
        }

    return summary


if __name__ == "__main__":
    res = verify_and_export_all()
    print(json.dumps(res, indent=2, ensure_ascii=False))
