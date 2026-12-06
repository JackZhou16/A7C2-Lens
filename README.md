# Sony A7C II (`ILCE-7CM2`) 第三方 E 卡口镜头限制与 AF-C 逆向研究 (`2.01`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Firmware: ILCE-7CM2 2.01](https://img.shields.io/badge/Firmware-ILCE--7CM2%202.01%20ALLLANG-orange.svg)](#固件分析基线)
[![Offline Tests: 108 Passed](https://img.shields.io/badge/Tests-108%2F108%20Passed%20(with%20local%20FW)-brightgreen.svg)](#复现验证与自动化测试)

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
- **推荐配套补丁 [`P2b_cmd3d_afc_caps`](afc-restriction-research/patches/P2b_cmd3d_afc_caps.patch.json)**（`0xa9936a/6e/8a` 共 **6 字节**）：在 `0xa99352` 内仅保留 `P[0x160]`（`0xFFFF` 量程）、`P[0x162]` 与 `P[0x176..0x177]`（配合 `P2a` 启用 `cmd 0x5f`）。

详细规格、双锁实验（`P1a`）、EC 状态包（`P1b`）、反馈保留（`P3`）与局部代理（`P4`）见 [`PATCH_CANDIDATES.md`](afc-restriction-research/PATCH_CANDIDATES.md) 及 [`SIGMA_RISK_REVIEW_2026-12-03.md`](afc-restriction-research/SIGMA_RISK_REVIEW_2026-12-03.md)。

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
| `lensfile.bin` | 内置镜头校正数据表 (57 VX) | `49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824` |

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

### 2. 完整 108 项固件与仿真验证（需提供本地解包固件目录）
参照上游 [`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu) 解包目录配置环境变量后运行：
```bash
export A7C2_SONY_DIR=/path/to/dir_containing_BODYDATA_and_a7c2-qemu
export A7C2_QEMU_DIR=/path/to/a7c2-qemu
python3 -m pytest -v \
  third-party-lens-research/tests/test_lens_restrictions.py \
  afc-restriction-research/tests/test_afc_restrictions.py
```

### 3. 重新运行 18 组反事实实验
```bash
export A7C2_QEMU_DIR=/path/to/a7c2-qemu
python3 afc-restriction-research/emulator/run_experiments.py
```

---

## 致谢与上游项目
- 本研究大量复用了 [`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu) 在 `ILCE-7CM2` 2.01 固件解包、LIF 帧协议、初始化握手与 AP/CP IPC 边界上的基础逆向成果。
