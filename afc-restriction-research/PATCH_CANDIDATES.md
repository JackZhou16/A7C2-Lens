# Sony A7C II (2.01) AF-C 离线候选补丁说明文档

> **安全边界声明**：本目录及 [`patches/`](patches) 下的全部文件均为**独立离线研究补丁**（`.patch.json` 与 `.hexpatch`），**严禁覆盖原始 `cpapp-b.bin`、严禁生成真机可刷写固件包、严禁修改原厂签名/安全校验机制、严禁自动刷写相机**。全部补丁仅在本地内存副本上经 `objdump` 反汇编与 Thumb-2 仿真器逐一单独验证。

> [!IMPORTANT]
> **2026-12-14 更新：`P2b_cmd3d_afc_caps` 已撤回推荐。** 复审发现它还保留了 `P[0x178]` 与 `P[0x162]` 的全部位（bits 1..5 进入非 AF-C 路径），解锁范围大于下文所述。集成到 `a7c2-tools` 的可选项现只使用 `P2a` 的 4 字节纯数据改动，`cmd 0x3d` 清洗器保持原厂并作为守卫。下文 `P2b` 规格保留作研究记录；详见 [`../firmware-integration/AFC_OPTION_STATUS.md`](../firmware-integration/AFC_OPTION_STATUS.md)。

---

## 1. 原始固件基准信息

| 项目 | 值 |
|---|---|
| 机型与版本 | Sony `ILCE-7CM2` (A7C II) 官方 `2.01 ALLLANG` |
| `BODYDATA.DAT` SHA256 | `eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31` |
| `cpapp-b.bin` SHA256 | `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`（18,090,880 字节，基址 `0x108000`） |
| 校验脚本 | [`patch_registry.py`](patches/patch_registry.py) |

---

## 2. 候选补丁优先级总览与推荐结论

按任务要求严格遵守优先级 **P1 → P2 → P3 → P4** 分别设计、独立验证，绝不一次性解除全部门控：

| 补丁 ID | 优先级 | 改动字节数 | 类型 | 独立仿真效果（Sigma `0xC001`） | Sony 影响 | Group F 安全性 | 推荐级别 | 离线文件 |
|---|---:|---:|---|---|---|---|---|---|
| `P1a_cmd0a_telemetry_gates` | P1 | 6B | 代码 (`0xa9200c/217a`) | 单独打补丁受双锁制约（0 字段新增），用于验证双锁机制 | 零变化 | 极高 | 仅诊断研究 | [`P1a.patch.json`](patches/P1a_cmd0a_telemetry_gates.patch.json) / [`.hexpatch`](patches/P1a_cmd0a_telemetry_gates.hexpatch) |
| `P1b_ec_packet_gates` | P1 | 4B | 代码 (`0xa86cf0/e68`) | 单锁立即保留 `cmd 0x28/0x35` EC 状态字节与 9B 环区 | 零变化 | 中 | 非 AF-C 核心 | [`P1b.patch.json`](patches/P1b_ec_packet_gates.patch.json) / [`.hexpatch`](patches/P1b_ec_packet_gates.hexpatch) |
| **`P2a_afc_zmask_data_only`** | **P2** | **4B** | **纯数据 (`0x404e70`)** | **按镜头实际声明解锁全部 11 条 AF-C 异步命令 (`0x41..0x4a, 0x5f`) 及 87 处门控** | **零变化** | **极高（原生 `cmd 0x01` 过滤）** | **★ 首选主补丁** | [`P2a.patch.json`](patches/P2a_afc_zmask_data_only.patch.json) / [`.hexpatch`](patches/P2a_afc_zmask_data_only.hexpatch) |
| **`P2b_cmd3d_afc_caps`** | **P2** | **6B** | **代码 (`0xa9936a/6e/8a`)** | **仅保留 `P[0x160]` (`0xFFFF` 量程)、`P[0x162]` (`0x43` 扩展)、`P[0x176..177]` (`0x5f` 频率)** | **零变化** | **极高（旧镜原生报 0）** | ~~★ 推荐配套补丁~~ **已撤回（见上方更新）** | [`P2b.patch.json`](patches/P2b_cmd3d_afc_caps.patch.json) / [`.hexpatch`](patches/P2b_cmd3d_afc_caps.hexpatch) |
| `P3_cmd06_afc_feedback` | P3 | 8B | 代码 (`0xa9956e/70/74`) | 保留 `cmd 0x06` field `0x41` 次级对焦位置与 `0xa5f958` bits[6:5] | 零变化 | 中高 | 可选增强 | [`P3.patch.json`](patches/P3_cmd06_afc_feedback.patch.json) / [`.hexpatch`](patches/P3_cmd06_afc_feedback.hexpatch) |
| `P4_local_z_proxy_cmd_filter` | P4 | 4B | 代码 (`0x404e26`) | 仅在 `0x404de0` 内代理 `Z=0`（放行全部 34 条镜头声明高阶命令） | 零变化 | 高（面较宽） | 备选（次于 P2a） | [`P4.patch.json`](patches/P4_local_z_proxy_cmd_filter.patch.json) / [`.hexpatch`](patches/P4_local_z_proxy_cmd_filter.hexpatch) |

> **工程推荐结论**：若目标是**最小影响范围、零非 AF-C 副作用、保留真实 `LensModelID` 且 100% 保留旧镜安全回退**，首选仅 **4 字节纯数据补丁 `P2a_afc_zmask_data_only`**（单打即可解除全部 87 处异步通道闸门）；若实镜同时在 `cmd 0x3d` 中合法实现了 `P[0x160]`（16-bit 行程）、`P[0x162]` 与 `P[0x176..0x177]`，则叠加 **6 字节 `P2b_cmd3d_afc_caps`**（合计仅 10 字节）。

---

## 3. 逐补丁完整 11 项技术规格书

### 3.1 `P1a_cmd0a_telemetry_gates`（优先级 P1 — 局部遥测门控）
- **原始固件 SHA256**：`cpapp-b.bin = f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`（补丁副本 SHA256 `d8258950a94bbe6f544f74c5b95e33663f68b771beff56c2ad9b3360c318da03`）
- **函数地址与文件偏移**：函数 `0xa91e96` 内 `0xa9200c`（raw `0x98a00c`，4B）与 `0xa9217a`（raw `0x98a17a`，2B）
- **原始指令及字节**：
  - `0xa9200c`: `40 f0 82 80` → `bne.w 0xa92114`
  - `0xa9217a`: `98 bb` → `cbnz r0, 0xa921e4`
- **修改后指令及字节**：
  - `0xa9200c`: `00 bf 00 bf` → `nop; nop`
  - `0xa9217a`: `00 bf` → `nop`
- **Thumb-2 指令边界**：`0xa9200c` 为完整 32-bit 分支（2B 对齐）→ 两条 16-bit NOP（4B=4B）；`0xa9217a` 为完整 16-bit `cbnz`（2B）→ 16-bit NOP（2B=2B），零错位。
- **寄存器及条件标志位影响**：`r0..r12`、`sp`、`lr` 与 `CPSR(N,Z,C,V)` 零修改；`0xa92010` 后续 `tst.w` 与 `0xa9217c` 后续 `cmp.w` 立即覆写标志位。
- **控制流变化**：使 `Z=1` 路径不再跳过 `cmd 0x05` 字段 `0x12/0x13/0x14/0x18` 及 `cmd 0x06` 字段 `0x48/0x49/0x4a` 的条件检测块。
- **预期解除的具体限制**：仅解除 `0xa91e96` 内的局部 Z-Flag 跳转门控；因上游存在双锁（`0xa99352` 清零 `P[0x15b..0x161]` + `z_mask` 清零 `support[0x5a]`），**单独生效时 0 字段翻转**，需与上游能力位保留联合验证。
- **影响范围**：仅限 `0xa91e96`（`cmd 0x0a` 位图构建）。Sony `Z=0` 零变化；Group F 零风险。
- **回滚方法**：raw `0x98a00c` 恢复 `40 f0 82 80`，raw `0x98a17a` 恢复 `98 bb`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` (`objdump`) + `EMULATION_CONFIRMED`（`E1` 双锁实证 + 回归测试）；未完成 `HARDWARE_CONFIRMED`（真机抓包）。

### 3.2 `P1b_ec_packet_gates`（优先级 P1 — 局部 EC 包清洗门控）
- **原始固件 SHA256**：`cpapp-b.bin = f5a47758...56a1428`（补丁副本 SHA256 `7cb8ab7ab670820b866a3775089d0a2b98c1676d76b185da1324c75f554ecff4`）
- **函数地址与文件偏移**：`0xa86ca6` 内 `0xa86cf0`（raw `0x97ecf0`，2B）与 `0xa86e30` 内 `0xa86e68`（raw `0x97ee68`，2B）
- **原始指令及字节**：`02 d1` (`bne 0xa86cf8` / `bne 0xa86e70`)
- **修改后指令及字节**：`02 e0` (`b 0xa86cf8` / `b 0xa86e70`)
- **Thumb-2 指令边界**：单条 16-bit 条件短跳转（2B）→ 同长 16-bit 无条件短跳转（2B），目标偏移均为 `+4`。
- **寄存器及条件标志位影响**：无条件 `b` 不修改任何通用寄存器与 CPSR；抵达 `0xa86cf8` / `0xa86e70` 时状态与 `Z=0` 索尼路径 100% 相同。
- **控制流变化**：无条件跳过 `0xa993f4` (`cmd 0x35` 清洗器) 与 `0xa993ca` (`cmd 0x28` 清洗器)。
- **预期解除的具体限制**：单锁立即生效，保留 `cmd 0x35` 的 `buf[0x09]` 与 `buf[0x24..0x27]` 及 `cmd 0x28` 的 `buf[0x09]`、`buf[0x18..0x20]` (`0x1ac09f6[0x0e..0x16]`) 与 `buf[0x23]`。
- **影响范围**：仅限 `cmd 0x35`/`0x28` EC/光圈状态包路径，不改变 AF-C 驱动通道。
- **回滚方法**：raw `0x97ecf0` 与 `0x97ee68` 恢复 `02 d1`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` + `EMULATION_CONFIRMED`（`E2`）；未完成 `HARDWARE_CONFIRMED`（真机验证旧镜 `buf[0x18..0x20]` 合法性）。

### 3.3 `P2a_afc_zmask_data_only`（优先级 P2 — ★ 推荐首选最小主补丁）
- **原始固件 SHA256**：`cpapp-b.bin = f5a47758...56a1428`（补丁副本 SHA256 `cb331a07ba7c4dedb082a8ab3d52aac3530d29e288bb2683a0ee5548825f8f66`）
- **函数地址与文件偏移**：只读数据表 `z_mask` (`0x404e68..0x404e74`, 13B) 的后段 **`0x404e70..0x404e73`**（**raw `0x2fce70..0x2fce73`，共 4 字节**）
- **原始指令及字节**：纯数据 `00 0c 00 00`（`z_mask[8..11]`，仅开放 `0x4b, 0x4c`）
- **修改后指令及字节**：纯数据 `ff 0f 00 40`（`z_mask[8..11]`，仅额外开放 `0x41..0x4a` 及 `0x5f` 共 11 条 AF-C 专用命令）
- **Thumb-2 指令边界**：**零代码指令改动**（纯只读常量掩码表），不存在任何 Thumb-2 指令边界或对齐风险。
- **寄存器及条件标志位影响**：零代码修改，无任何寄存器/CPSR 影响；前置检查 `0x404e38: cbz r2, 0x404e60` 仍强制要求镜头自身 `cmd 0x01` 位图为 `1`。
- **控制流变化**：在 `0x404de0(cmd_id)` 内，当且仅当第三方镜头自身在 `cmd 0x01` 声明支持 `0x41..0x4a` / `0x5f` 时，将其写入 `support[cmd]@0x1719e40 = 1`，从而自动打通下游 **87 处** AsyncBL / PosCycle 闸门（`0xa98ace`、`0xa98b02`、`0xa98b50`、`0xa98b6c`、`0xa98b88`、`0xa98ba4`、`0xa5d830`、`0xa5bd24`、`0xa5be82`、`0x404a6c`）。
- **预期解除的具体限制**：解除第三方镜头 AF-C 核心通信层限制——从每 VSync 一次的同步队列 (`cmd 0x1d/0x3c`) 恢复至即时异步子 VSync 通道 (`cmd 0x43/0x49`)、启用子 VSync 高频位置回报 (`cmd 0x41/0x42`)、启用速度驱动快速完成 (`0xa5be82`) 与连拍 AF 同步 (`cmd 0x4a`)。
- **影响范围**：精准限定于 11 条 AF-C 专用 LIF 命令；全局 `Z-Flag` 仍为 `1`、真实 `LensModelID` 完全保留；21 条非 AF-C 扩展命令（`0x4e..0x5e, 0x60..0x63`）、DividedInfo、呼吸补偿、19 点畸变、光圈表均完全隔离不受影响。Sony 镜头 0% 触及（走 `0xf8f997`）；Group F 不支持镜头 100% 安全回退。
- **回滚方法**：raw `0x2fce70..0x2fce73` 恢复 `00 0c 00 00`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` + `EMULATION_CONFIRMED`（`E3`, `F1`, 全 108 项回归测试）；未完成 `HARDWARE_CONFIRMED`（需先经被动总线抓包确认目标实镜 `cmd 0x01` 真实支持位及异步帧时序兼容性）。

### 3.4 `P2b_cmd3d_afc_caps`（优先级 P2 — 2026-12-14 已撤回推荐）
- **原始固件 SHA256**：`cpapp-b.bin = f5a47758...56a1428`（补丁副本 SHA256 `90912ad77a47694c9c2f7c854d084cce475c282fa9249740cc43b28e5fc5d9d3`）
- **函数地址与文件偏移**：函数 `0xa99352` (`cmd 0x3d` 清洗器) 内 3 处：`0xa9936a` (raw `0x99136a`, 2B)、`0xa9936e` (raw `0x99136e`, 2B)、`0xa9938a` (raw `0x99138a`, 2B)，合计 6 字节
- **原始指令及字节**：
  - `0xa9936a`: `99 70` → `strb r1, [r3, #0x2]`（清零 `P[0x160]`）
  - `0xa9936e`: `19 71` → `strb r1, [r3, #0x4]`（清零 `P[0x162]`）
  - `0xa9938a`: `16 21` → `movs r1, #0x16`（`bzero(P+0x163, 22)` 清零至 `P[0x178]`）
- **修改后指令及字节**：
  - `0xa9936a`: `00 bf` → `nop`
  - `0xa9936e`: `00 bf` → `nop`
  - `0xa9938a`: `13 21` → `movs r1, #0x13`（仅清零 `P[0x163..0x175]`，保留 `P[0x176..0x178]`）
- **Thumb-2 指令边界**：全部为独立 16-bit Thumb 指令（2B→2B），经 `objdump` 验证零错位。
- **寄存器及条件标志位影响**：前两处 `nop` 零寄存器/标志位影响；`movs r1, #0x13` 与 `#0x16` 同为正非零数（`N=0, Z=0` 完全一致），直接传参给 `0xa9938c blx 0x61ed00 (bzero)`。
- **控制流变化**：零分支变化，仅缩小 `0xa99352` 对 AF-C 专用能力字节的清零范围。
- **预期解除的具体限制**：解除 `0xa4adee`/`0xa4ae1a` 对焦目标 `0x7FFF` 半量程限幅（恢复 `0xFFFF`）、启用 `0x3e9cd4` (`cmd 0x43` 扩展 16-bit 参数)、并与 `P2a` 配合使 `0x404a6c` 发出 `cmd 0x5f` 最大驱动频率。
- **影响范围**：仅在 `Z=1` 路径生效；不触碰 19 点畸变、变焦方向、高速光圈、防抖偏移周期等非 AF-C 能力位。Sony 零影响；Group F（原生上报 0）100% 安全回退。
- **回滚方法**：raw `0x99136a`→`99 70`、`0x99136e`→`19 71`、`0x99138a`→`16 21`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` + `EMULATION_CONFIRMED`（`E4`, `E34`, `F1`）；未完成 `HARDWARE_CONFIRMED`。

### 3.5 `P3_cmd06_afc_feedback`（优先级 P3 — AF-C VSync 反馈参数保留）
- **原始固件 SHA256**：`cpapp-b.bin = f5a47758...56a1428`（补丁副本 SHA256 `e7f0a395cfe78cb396f0ca2c92e381b2696b3ff99098f03ef732706ee82cc298`）
- **函数地址与文件偏移**：`0xa9951c` (`cmd 0x06` 清洗器) 内 `0xa9956e` (raw `0x99156e`, 2B)、`0xa99570` (raw `0x991570`, 2B)、`0xa99574` (raw `0x991574`, 4B)，合计 8 字节
- **原始指令及字节**：`c1 70` (`strb r1,[r0,#3]`), `81 70` (`strb r1,[r0,#2]`), `01 f0 10 01` (`and r1, r1, #0x10`)
- **修改后指令及字节**：`00 bf` (`nop`), `00 bf` (`nop`), `01 f0 70 01` (`and r1, r1, #0x70`)
- **Thumb-2 指令边界**：两条 16-bit `strb` → 16-bit `nop`，一条 32-bit `and` → 同长 32-bit `and`，边界严格对齐。
- **寄存器及条件标志位影响**：`S=0` 不改 CPSR；`r1` 仅多保留 bits[6:5] 写回 `field 0x41[4]`。
- **控制流变化**：零分支变化，仅保留 `cmd 0x06` field `0x41` 次级对焦位置 (`[0x19f2ecc+0x04]`) 及 `0xa5f958` 2-bit 状态位；其余 `cmd 0x06` 字段继续清洗。
- **预期解除的具体限制**：恢复每 VSync 对 `field 0x41[2..3]` 与 `field 0x41[4]` bits[6:5] 的实时透传。
- **影响范围**：仅限 `Z=1` 镜头 `cmd 0x06` field `0x41`。Sony 零影响。
- **回滚方法**：分别恢复 `c1 70`、`81 70`、`01 f0 10 01`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` + `EMULATION_CONFIRMED`（`E5`）；未完成 `HARDWARE_CONFIRMED`。

### 3.6 `P4_local_z_proxy_cmd_filter`（优先级 P4 — 局部镜头身份代理）
- **原始固件 SHA256**：`cpapp-b.bin = f5a47758...56a1428`（补丁副本 SHA256 `3bb1ecfaa8aad2ab44d6929cc4d55892b8a7581514a3f70305424b522b8c2859`）
- **函数地址与文件偏移**：`0x404de0` 内 `0x404e26`（raw `0x2fce26`，4B）
- **原始指令及字节**：`94 f2 00 f1` (`bl 0xa9902a`)
- **修改后指令及字节**：`00 20 00 bf` (`movs r0, #0; nop`)
- **Thumb-2 指令边界**：单条 32-bit `BL` (4B) → 16-bit `MOVS` + 16-bit `NOP` (2B+2B=4B)。
- **寄存器及条件标志位影响**：`r0=0`，设置 N/Z（立即被 `0x404e34: ands r2, r4` 覆盖，无下游依赖）；不调用子函数故 `lr` 不变，`r1..r6` 完好。
- **控制流变化**：仅在 `0x404de0` 内走 `normal_mask (0xf8f997)`，全局 `[0x1b1ad1d]` 与 `LensModelID` 不变，其余 11 处 `0xa9902a` 调用点完全不受影响。
- **预期解除的具体限制**：放行第三方镜头自身声明的全部高阶 LIF 命令（含 `0x41..0x4a, 0x5f` 及 `0x4e/0x50/0x51..0x53/0x5a/0x5b/0x5c` 等非 AF-C 命令）。
- **影响范围**：大于 `P2a`（会同时放行非 AF-C 扩展命令），因此列为 P4 备选。
- **回滚方法**：raw `0x2fce26` 恢复 `94 f2 00 f1`，核验 SHA256。
- **已完成及未完成的验证**：已完成 `STATIC_CONFIRMED` + `EMULATION_CONFIRMED`（`E6`）；未完成 `HARDWARE_CONFIRMED`。

---

## 4. 为何不推荐全局修改 `0xa9902a()` 或全局伪造 `LensModelID`

1. **破坏非 AF-C 子系统兼容隔离**：全局将 `0xa9902a()` 改为 `return 0` 会一次性打开全部 12 处入口，包括私有二进制格式的 `DividedInfo` 呼吸/协同防抖/光圈驱动力表（`0x407a14`）、19 点畸变（`0xa9835e` 37 处调用方）以及 `cmd 0x50/0x5a/0x5b/0x5c`；第三方镜头若未实现索尼私有表格式，极易触发越界或画面/防抖异常。
2. **破坏 EXIF、校正数据与个体怪癖表**：全局篡改 `LensModelID`（如伪装为 `0x813c`）会导致机身向第三方镜头套用索尼某特定型号的光学阴影/色散/畸变标定、错误触发 `0xef2a04` 等原厂个体怪癖表，并污染照片 EXIF 与镜头配置文件识别。
3. **本项研究已通过 `P2a`（4B 纯数据）+ `P2b`（6B 代码）证明**：无需伪造 `LensModelID`、无需修改全局 `0xa9902a()`，即可精确、可逆地解除 AF-C 异步核心限制。
