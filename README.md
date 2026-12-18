# Sony A7C II (`ILCE-7CM2`) 第三方 E 卡口镜头限制与 AF-C 逆向研究 (`2.01`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Firmware: ILCE-7CM2 2.01](https://img.shields.io/badge/Firmware-ILCE--7CM2%202.01%20ALLLANG-orange.svg)](#固件分析基线)
[![Research Progress: 2026-12-18](https://img.shields.io/badge/Progress-2026--12--18-informational.svg)](#当前研究进度2026-12-18)
[![Offline Tests: 123 Passed](https://img.shields.io/badge/Tests-123%2F123%20Passed%20(with%20local%20FW)-brightgreen.svg)](#复现验证与自动化测试)

基于 Sony **ILCE-7CM2 (A7C II)** 官方固件 `2.01 ALLLANG`，对第三方 E 卡口镜头（Sigma、Tamron 等）在软件准入、通信协议、能力位清洗、光学校正与 **AF-C 连续自动对焦控制链** 上的限制机制进行系统性机器指令级逆向、反事实仿真与最小离线补丁研究。

> [!WARNING]
> **研究范围与安全声明（必读）**
> 1. **纯离线逆向与仿真研究项目**：本仓库**不包含**任何索尼专有固件二进制（`BODYDATA.DAT`、`cpapp-b.bin`、`appFw.so` 等需由研究者从个人合法持有的官方升级包自行解包），亦**不提供**任何真机可刷写安装包或绕过原厂固件签名/安全校验的机制。
> 2. **候选补丁仅用于离线分析与仿真**：[`afc-restriction-research/patches/`](afc-restriction-research/patches) 中的 `.patch.json` / `.hexpatch` 仅为本地内存副本对照研究产物，**尚未完成真机实测与长稳验证（`HARDWARE_CONFIRMED: NOT_VERIFIED`）**，严禁直接刷入日用或非工程机身。
> 3. **虚拟时间警告**：仿真实验输出的虚拟总线节拍（`virtual ticks`）仅用于对比异步 vs 同步指令通道差异，**不能换算为真机对焦毫秒数、连拍速率或实拍合焦率**。

---

## 核心发现摘要

### 1. 第三方镜头识别引擎（`Z-Flag` 判定与 12 处调用链）
- **模块与地址**：`cpapp-b.bin`（ARM/Thumb-2，基址 `0x108000`）生产者 `0xa98fe8`（raw `0x990fe8`）、读取器 `0xa9902a()`（raw `0x99102a`）、RAM 标志位 `0x1b1ad1d`。
- **判定逻辑**（`STATIC_CONFIRMED`）：零售固件（`ctx[0x17]@0x1211317 == 0x00`）仅按 `cmd 0x07` 的 16-bit `LensModelID` (`P[0x2b..0x2c]`) 分类：
  $$Z = \big(((\text{LensModelID} \ \& \ \texttt{0x0FFF}) \neq \texttt{0x0FFF})\big) \land \big((\text{LensModelID} \gg 14) > 2\big)$$
  即 **`0xC000..0xFFFE`（排除 `*FFF`）判定为 `Z=1` 第三方镜头**，`0x8000..0xBFFE` 原厂 E 卡口与 A 卡口判定为 `Z=0`。
- **`0xa9902a()` 全镜像调用者**：共 **12 处直接 `BL`**（0 处间接指针），覆盖 LIF 命令白名单 (`0x404e26`)、`DividedInfo` 分片标定 (`0x407a22`)、初始化载荷清洗 (`0x40ba00/ad2e/afba/bb06`)、每 VSync 遥测清洗 (`0x4056ec/57a0`)、以及 Phase 6 重点逆向的 4 处目标门控 (`0xa86cea`, `0xa86e62`, `0xa92002`, `0xa92176`)。
- **独立品牌检查**：视频呼吸补偿/协同防抖关联路径 `0xa91da8` 另行直接比对 `LensModelID` 高字节 `< 0xC0` 并检查 `cmd 0x08` 位字段（详细交互见 [`SIGMA_FOLLOWUP_2026-12-03.md`](afc-restriction-research/SIGMA_FOLLOWUP_2026-12-03.md)）。

### 2. 为何第三方镜头在 AF-C 连续追焦链路受限？
全 AF/Focus 代码段扫描（含 `predictFcPos 0x3e7b80`、查找表 `0xef2a04`）**未发现单独面向第三方 ID 的预测算法或 PID 增益降级分支**；真正导致 AF-C 差异的是通信协议层与能力层的多重门控：

1. **异步通道封禁（最核心 bottleneck，`AFC-R02`）**：`0x404de0` 在 `Z=1` 时切换 13 字节 `z_mask@0x404e68` (`ff ff ff ff ff ff ff ff 00 0c 00 00 00`)，即使第三方镜头在 `cmd 0x01` 声明支持，也强制清零 32 条高阶 LIF 命令——其中 **11 条 AF-C 命令**（`0x41/0x42` 子 VSync 高频位置回报、`0x43` 异步位置驱动 `BL:MOVE_FC`、`0x44..0x49` 异步速度驱动 `MoveFcVel2`/快速完成 `0xa5be82`、`0x4a` 连拍 AF 同步、`0x5f` 最大驱动频率协商）直接影响 **95 处下游消费点**，迫使机身退回每 VSync 仅一次的同步队列 (`cmd 0x1d/0x1f/0x3c`)。
2. **`cmd 0x3d` 能力清零与 `0x7FFF` 限幅（`AFC-R03`）**：`0xa99352` 抹除 `P[0x15c..0x178]` 全部 29 字节（含 `P[0x160] bit 7` 16-bit 行程标志、`P[0x162]`、`P[0x176..0x177]` 驱动频率），使 `0xa4adee`/`0xa4ae1a` 将目标对焦位置从 `0xFFFF` 半量程截断至 `0x7FFF`。
3. **每 VSync `cmd 0x06`/`0x05`/`0x08` 参数与遥测清洗（`AFC-R04` ~ `AFC-R06`）**：`0xa9951c` 每帧抹除 `cmd 0x06` field `0x41[2..3]`（`[0x19f2ecc+0x04]`）与 `0x41[4]` bits[6:5]（`0xa5f958` 读取）；`0xa92002`/`0xa92176` 与上游能力清零共同构成 `cmd 0x0a` 7 个遥测字段的**双锁**。
4. **外围特性分化（Phase 1–5 发现 `F-01` ~ `F-17`）**：包括 `DividedInfo`（`0x08..0x10` 呼吸、协同防抖、Camcurve、光圈驱动力等）、高速光圈（`0x1639`）、19 点畸变校正及视频呼吸补偿（`0x1c74`）。

### 3. 最小离线候选补丁与反事实仿真对比
通过自行编写的确定性 ARMv7/Thumb-2 二进制子系统仿真器 [`thumb2_emu.py`](afc-restriction-research/emulator/thumb2_emu.py) 直接执行原版与独立补丁态 `cpapp-b.bin` 原始指令（18 组单变量反事实实验）：

- **首选最小主补丁 [`P2a_afc_zmask_data_only`](afc-restriction-research/patches/P2a_afc_zmask_data_only.patch.json)**（`0x404e70` **纯数据 4 字节**：`00 0c 00 00 → ff 0f 00 40`）：
  - **零代码指令改动**，保留真实 `LensModelID` 与全局 `Z=1`，仅允许第三方镜头使用其自身 `cmd 0x01` 声明支持的 `0x41..0x4a, 0x5f` 共 11 条 AF-C 专用命令；
  - 对 Sony 原厂镜头行为 **100% 不变**；对不支持高阶命令的旧第三方镜头（Group F）因前置 `0x404e38` 校验仍 **100% 安全回退**至同步 `0x1d/0x3c`。
- ~~推荐配套补丁~~ **已撤回（2026-12-14）**：[`P2b_cmd3d_afc_caps`](afc-restriction-research/patches/P2b_cmd3d_afc_caps.patch.json)（`0xa9936a/6e/8a` 共 **6 字节**）：在 `0xa99352` 内仅保留 `P[0x160]`（`0xFFFF` 量程）、`P[0x162]` 与 `P[0x176..0x177]`（配合 `P2a` 启用 `cmd 0x5f`）。复审发现它同时保留了 `P[0x178]` 与 `P[0x162]` 全部位（bits 1..5 进入非 AF-C 路径），范围超出预期，详见 [`firmware-integration/AFC_OPTION_STATUS.md`](firmware-integration/AFC_OPTION_STATUS.md)。

详细规格、双锁实验（`P1a`）、EC 状态包（`P1b`）、反馈保留（`P3`）与局部代理（`P4`）见 [`PATCH_CANDIDATES.md`](afc-restriction-research/PATCH_CANDIDATES.md) 及 [`SIGMA_RISK_REVIEW_2026-12-03.md`](afc-restriction-research/SIGMA_RISK_REVIEW_2026-12-03.md)。

### 4. 静态照片第三方限制与 Photoshop `.lcp` 机内集成研究（Phase 7）
针对静态照片相关子系统与 Adobe `.lcp` / Lensfun 光学矫正文件机内集成可行性的逆向与仿真结论（详情见 [`photo-lens-optimization-research/REPORT.md`](photo-lens-optimization-research/REPORT.md)）：

- **数学编解码 100% 破译并可高保真转换**（`EMULATION_CONFIRMED`）：完整破译 Sony 6 字节（`0xa864f2 -> 0xa8e8e0`）、9 字节全画幅 LIF（`0xa86526 -> 0xa8ed3e`）、8 字节 `OldAmtCL.bin`（`0xa8656c -> 0xa8ed3e`）三次拉格朗日细分编解码器及 `0xa8fbc0` Q0.8 三线性插值器。`.lcp` 转换并在原版 `cpapp-b.bin` Thumb-2 仿真中 64/64 组 0 LSB 一致（畸变 RMSE `0.0015% ~ 0.0173%`、暗角 `0.0002 ~ 0.0016 EV`、色差 `<= 0.00006%`）。
- **直接写入原厂固件受 5 重壁垒阻断**：`lensfile.bin` 仅含 57 支镜头 PDAF ZPD 出瞳 `"LF"/"ED"` 数据（不含像差表）；`OldAmtCL.bin` 被 `0xa84c90` 硬门控在 LA-EA A 卡口转接环路径（`[0x19f996c] == 5`），原生 E 卡口永不触发；`SetManualLensCorrection`（`PID 0x4098`）在 `appFw.so` 侧已无 UI/调用入口。
- **原生 E 卡口 9 字节全画幅 LIF 完全开放**：`0xa981f4` 仅查 `P[0x52] & 0x60 == 0x60`（**不受 `Z=1` 影响**），现代 Sigma/Tamron 已原生支持 16 点全画幅暗角/色差/畸变；无内置 ROM 的老/手动镜头可通过**支持 `.lcp` 导入的智能电子卡口转接环（LIF 中间层）**无损实现机内实时矫正。
- **静态照片真实受限盘点**：重点分化在 AF-C 追焦（`PHOTO-AF-01`）、AF-C 高速光圈 `0x1639`（`0xa91d3c`）、19 点畸变 `0x7983`（`0xa9835e`）与静态协同防抖 `0x2779`（`0xa98c76`）；对焦包围（`0x39d3a0`）、防畸变电子快门及 A7C II 10 fps 静态连拍均无第三方门控。

---

## 当前研究进度（2026-12-18）

| 阶段 | 内容 | 离线状态 | 实机状态 |
|---|---|---|---|
| Phase 1–5 | 第三方镜头识别、能力位清洗与 17 项限制（[`third-party-lens-research/`](third-party-lens-research)） | 完成，46 项测试 | — |
| Phase 6 | AF-C 控制链逆向、18 组反事实仿真、P1–P4 候选补丁（[`afc-restriction-research/`](afc-restriction-research)） | 完成，62 项测试 | 未验证 |
| Phase 7 | 静态照片限制盘点与 `.lcp` 光学校正编解码（[`photo-lens-optimization-research/`](photo-lens-optimization-research)） | 完成，15 项测试 | 未验证 |
| 集成 | `P2a` 4 字节 AF-C 选项进入 `a7c2-tools`（默认关闭，PR [QAQLeonard/a7c2-tools#122](https://github.com/QAQLeonard/a7c2-tools/pull/122) 待合并）；`P2b` 已撤回（[`firmware-integration/AFC_OPTION_STATUS.md`](firmware-integration/AFC_OPTION_STATUS.md)） | 离线反汇编与仿真通过 | **待实镜验收** |
| Phase 8 | 副厂镜头白平衡偏移：按 CP 镜头分类字节 `0x1b1ad1d` 仅对副厂镜头叠加 A-B/G-M 偏移（[`wb-offset-research/`](wb-offset-research)） | 已实现，5 组取值 × 3000 输入等价检查通过 | **待实拍**（取景/JPEG/ARW） |
| Phase 9 | 原厂镜头光学校正数据流、机内数据盘点、送引擎处挂钩（`0x34d520`）、机身替 Sigma 计算光学曲线的可行性（[`lens-correction-research/`](lens-correction-research)） | 静态分析与 Unicorn 仿真；挂钩点验证通过 | 未实现，未实拍 |
| 后续 | 白平衡机内菜单（“水下自动”代理模式，需约 84 字节 AP 空闲代码）、AWB 调校表、`P[0x160]` 量程按位方案 | 研究中 | — |

### Phase 8 要点：副厂镜头白平衡偏移
- **成因**：固件没有逐镜头的白平衡色彩校正，只有暗角、色差、畸变，以及出瞳类曲线（Phase 7 曾称“色彩阴影”，Phase 9 已更正）；部分副厂镜头整体偏黄属于镜头透射特性，AWB 在标准/氛围优先下还会刻意保留这部分暖调。
- **实现**：原地改写 CP 打包函数窗口 `0x24d9d8..0x24da32`（90 字节，无代码洞、无远跳转），把固定 A-B/G-M 偏移加到所有白平衡模式（含 AWB）的原生微调上；默认只在 `Z=1`（副厂 E 卡口）时生效。成像引擎参数 `0x2026` 全固件只有 `0x251188` 一处写入，因此偏移会进入实际增益，而机身记录的“微调”元数据大概率不含偏移。
- **证据**：[`wb-offset-research/REPORT.md`](wb-offset-research/REPORT.md)（实现、寄存器/入口审计、验证矩阵、实拍步骤）；[`wb-offset-research/MENU_AWB_RESEARCH.md`](wb-offset-research/MENU_AWB_RESEARCH.md)（机内菜单三条路线与 AWB 优先级函数 `0x257628`）。

---

## 仓库目录结构

```text
A7C2-Lens/
├── README.md                                  # 项目总览与快速导航
├── LICENSE                                    # MIT License
├── requirements.txt                           # 测试依赖 (pytest)
├── third-party-lens-research/                 # Phase 1–5：A7C II 2.01 第三方镜头全量限制研究
│   ├── REPORT.md                              # Phase 1–5 完整逆向研究报告 (F-01 ~ F-17)
│   ├── lens_restriction_db.json               # 结构化限制数据库 (17 项发现与字节窗口索引)
│   ├── lens_restriction_db.md                 # 数据库可读索引与 31 项 AP 能力对照表
│   └── tests/
│       ├── README.md                          # 基线测试说明
│       └── test_lens_restrictions.py          # 46 项静态校验与位级仿真回归测试
└── afc-restriction-research/                  # Phase 6：AF-C 连续对焦深度逆向与候选补丁研究
    ├── REPORT.md                              # Phase 6 主报告 (0xa9902a 与 4 处目标门控深度逆向)
    ├── AF_CONTROL_FLOW.md                     # PDAF -> 预测 -> 限幅 -> LIF -> 反馈 -> AP/CP IPC 控制链
    ├── LIF_PROTOCOL.md                        # LIF 命令与 cmd 0x0a / 0x05 / 0x06 全 39 字段数据库
    ├── RESTRICTION_MAP.json                   # 9 项 AF-C 限制与反证结构化映射
    ├── EXPERIMENT_RESULTS.md                  # 18 组单变量反事实仿真实验报告
    ├── PATCH_CANDIDATES.md                    # P1–P4 共 6 份离线候选补丁完整 11 项技术规格书
    ├── HARDWARE_VALIDATION.md                 # 非侵入式 LIF 总线被动抓包与 7 项实拍验证方案
    ├── SIGMA_FOLLOWUP_2026-12-03.md           # Sigma E 卡口限制路径边界与官方资料交叉复核
    ├── SIGMA_RISK_REVIEW_2026-12-03.md        # 失败退出、挂载清理、混合能力回退与风险审计
    ├── emulator/                              # 确定性 Thumb-2 二进制仿真器与虚拟镜头框架
    │   ├── thumb2_emu.py                      # ARMv7 / Thumb-2 CPU 指令集仿真器
    │   ├── virtual_lens.py                    # LIF 帧编解码 (0xF0..0x55) 与有状态虚拟镜头模型
    │   ├── afc_harness.py                     # CP 闭环 AF-C 测试台与 AP/CP IPC 追踪器
    │   ├── run_experiments.py                 # 18 组受控反事实实验运行器
    │   └── experiment_results.json            # 反事实实验完整输出数据
    ├── patches/                               # 独立离线研究补丁（禁止直接覆盖原厂固件）
    │   ├── patch_registry.py                  # 补丁注册、objdump 边界校验与导出脚本
    │   └── *.patch.json / *.hexpatch          # P1a / P1b / P2a / P2b / P3 / P4 离线补丁定义
    └── tests/
        └── test_afc_restrictions.py           # 62 项 AF-C 门控、补丁与异常回退回归测试
├── photo-lens-optimization-research/          # Phase 7：静态照片限制全量盘点与 Adobe .lcp 机内集成研究
    ├── REPORT.md                              # Phase 7 主报告（.lcp 机内集成可行性与静态照片限制评估）
    ├── OPTICAL_CORRECTION_FORMAT.md           # lensfile.bin / OldAmtCL.bin / 6B/8B/9B 编解码与 ARW 标签规范
    ├── STILL_PHOTO_RESTRICTION_MATRIX.json    # 静态照片第三方限制与优化路径结构化矩阵
    ├── converter/                             # Adobe .lcp / Lensfun -> Sony 格式转换与 Thumb-2 验证
    │   ├── lcp_parser.py                      # Adobe .lcp (XMP/RDF XML) 与 Lensfun PTLens 解析器
    │   ├── sony_optical_codec.py              # Sony 6B/8B/9B 编解码器、三线性插值器与离线 OldAmtCL 构建器
    │   └── emu_verify.py                      # 原版 cpapp-b.bin Thumb-2 逐比特与端到端仿真验证
    ├── samples/
    │   └── sample_sigma_24_70_f28_dg_dn.lcp   # 测试用 Adobe .lcp 配置文件
    └── tests/
        └── test_photo_lcp_optimization.py     # 15 项光学编解码、门控与 .lcp 端到端回归测试
├── firmware-integration/                      # 候选补丁进入 a7c2-tools 构建器后的集成进度
│   └── AFC_OPTION_STATUS.md                   # P2a 4 字节 AF-C 选项现状与 P2b 撤回说明
├── wb-offset-research/                        # Phase 8：副厂镜头白平衡偏移
│   ├── REPORT.md                              # 实现、审计、验证矩阵与实拍步骤
│   └── MENU_AWB_RESEARCH.md                   # 机内菜单微调路线与 AWB 优化研究
└── lens-correction-research/                  # Phase 9：原厂镜头光学校正与第三方镜头颜色适配
    ├── README.md                              # 本阶段概览与主要结论
    ├── 2026-12-18-lens-correction.md          # 数据来源、处理链、改写可行性（修正 Phase 7）
    ├── 2026-12-18-body-data-and-option2.md    # 机内数据盘点、色卡标定、送引擎处挂钩深度检查
    ├── 2026-12-18-alternatives-and-body-side-compute.md  # 备选方案与机身替 Sigma 计算的可行性
    └── scripts/                               # 离线检查、OldAmtCL 解码、挂钩仿真（Unicorn）
```

---

## 固件分析基线

| 二进制 / 工件 | 版本 / 作用 | SHA256 |
|---|---|---|
| `BODYDATA.DAT` | `ILCE-7CM2` 官方 `2.01 ALLLANG` 固件包 | `eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31` |
| `cpapp-b.bin` | CP 协处理器固件（ARM/Thumb-2，基址 `0x108000`） | `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428` |
| `appFw.so` | AP 主应用固件（ARM64） | `2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b` |
| `libObj.so` | AP 对象与属性系统 | `c0897d72a40bf0a161fa7f89e9a34eef4d19e0506c7817a5c11a6f53897cdbbc` |
| `libInfraLensCommunicator.so` | AP 镜头通信基础库 | `e61bf145f050dd037802871395c38d1c0471518130d5bcd2f621268da8c8f6ab` |
| `OldAmtCL.bin` | A-mount 兼容镜头目录 | `40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e` |
| `lensfile.bin` | PDAF ZPD 出瞳渐晕标定表 (57 VX `"LF"/"ED"`) | `49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824` |

---

## 复现验证与自动化测试

```bash
pip install -r requirements.txt
```

### 1. 仅使用仓库内数据（无本地专有固件）
运行结构校验与协议帧测试（依赖原始二进制的用例会自动跳过）：
```bash
python3 -m pytest -v
```

### 2. 完整 123 项固件与仿真验证（需提供本地解包固件目录）
参照上游 [`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu) 解包目录配置环境变量后运行：
```bash
export A7C2_SONY_DIR=/path/to/dir_containing_BODYDATA_and_a7c2-qemu
export A7C2_QEMU_DIR=/path/to/a7c2-qemu
python3 -m pytest -v \
  third-party-lens-research/tests/test_lens_restrictions.py \
  afc-restriction-research/tests/test_afc_restrictions.py \
  photo-lens-optimization-research/tests/test_photo_lcp_optimization.py
```

### 3. 重新运行 18 组反事实实验
```bash
export A7C2_QEMU_DIR=/path/to/a7c2-qemu
python3 afc-restriction-research/emulator/run_experiments.py
```

---

## 致谢与上游项目
- 本研究大量复用了 [`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu) 在 `ILCE-7CM2` 2.01 固件解包、LIF 帧协议、初始化握手与 AP/CP IPC 边界上的基础逆向成果。
