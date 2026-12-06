# Sony A7C II (ILCE-7CM2) 官方 2.01 固件第三方 E-mount 镜头限制深度研究报告

> **研究对象**：Sony ILCE-7CM2 (A7C II) 官方固件 `2.01 ALLLANG`（SoC 代号 `CXD90057_k8`，机型 ID `0x20030014`）  
> **前置复用仓库**：[`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu)  
> **合规与边界声明**：本研究仅以固件逆向分析、架构理解与只读验证为目的，**不生成任何真机刷写包，不修改任何原厂安全或签名机制，不强制伪造未知镜头能力为支持状态**。所有结论均以原始机器指令与二进制查找表交叉核验，静态证据与未执行的真机动态测试边界清晰区分。

---

## 摘要与核心结论

通过对 Sony ILCE-7CM2 官方 2.01 固件全量解包并对协处理器固件 `cpapp-b.bin`（ARM/Thumb-2）、应用处理器核心库 `appFw.so`（AArch64 ELF64）及配套标定/通信模块（`lensfile.bin`、`OldAmtCL.bin`、`libInfraLensCommunicator.so`）开展指令级静态逆向与反事实位级仿真，本研究得出以下明确结论：

**索尼在 ILCE-7CM2 2.01 固件中对 Sigma、Tamron、Samyang、Viltrox 等全部第三方 E-mount 镜头实施了系统性的、基于镜头型号 ID 段的软件层面功能限制与协议降级，而非仅由“缺少标定数据”或“硬件差异”导致。**

核心发现高度集中于 `cpapp-b.bin` 中此前尚未被 `a7c2-qemu` 揭示的 **第三方镜头清洗与降级引擎（`Z`-Flag 机制）**：

1. **全局品牌段识别开关（`F-01`）**：CP 函数 `0xa98fe8` 读取 LIF `cmd 0x07` 返回的 16-bit `LensModelID`（`P[0x2b..0x2c]`），以精确指令逻辑 `Z = ((LensModelID & 0x0FFF) != 0x0FFF) && ((LensModelID >> 14) > 2)` 将所有 `0xC000..0xFFFE`（不含 `*FFF`）的第三方 E-mount 镜头统一标记为 `Z = 1`（所有索尼原厂 `0x8000..0xBFFE` 及 A-mount 镜头均为 `Z = 0`），并通过 `0xa9902a` 驱动 **12 处**协议与能力清洗入口。
2. **32 条扩展 LIF 通信命令硬封禁（`F-02`）**：`0x404de0` 在 `Z = 1` 时切换至 13 字节 `z_mask`（`0x404e68`），无论第三方镜头实际声明支持哪些命令，均强制清零 `0x41..0x4a` 与 `0x4e..0x63` 共 **32 条**现代扩展命令（`>0x40` 仅保留 `0x4b/0x4c`），直接切断高频位置回报（`0x41`）、增强驱动（`0x49`）、v2 能力协商（`0x5a`）、高速光圈驱动力传输（`0x51..0x53`）、协同防抖偏移周期（`0x5b/0x5c`）与镜头驱动频率协商（`0x5f`）。
3. **全部 6 个 `DividedInfo` 分片标定数据子系统封禁（`F-03`）**：`0x407a14` 在 `Z = 1` 时套用 32 字节掩码 `0x407a60`（`01 00 00 ... 00`），仅放行初代 `type_id = 0x00`，封禁其余全部 255 种扩展分片数据——导致**呼吸补偿（`0x0d`）、协同防抖（`0x08/0x0f`）、凸轮曲线（`0x09/0x10`）、高精度 Eclipse v2（`0x0a`）、F 值校正（`0x0c`）与光圈驱动力（`0x0b/0x0e`）**全部被机身主动拒绝下载。
4. **多通道能力位清洗与显式品牌白名单（`F-04` ~ `F-10`）**：`cmd 0x3d` 清洗器 `0xa99352` 将 `P[0x15a..0x15b]` 掩码为 `0x0C01` 并清零全部 29 字节 `P[0x15c..0x178]`；`cmd 0x08` 清洗器 `0xa99082` 剥离 `P[0x51]` bit 3；VSync `0x05/0x06` 清洗器 `0xa9940e/0xa9951c` 每帧剥离扩展遥测子包；且协同防抖 `lens_as_support`（`0xa91da8`）还独立实施不依赖 `Z`-Flag 的显式原厂 ID 范围检查（`0x8000 <= ID < 0xC000`）。
5. **同样明确证实“未被品牌封禁”的能力（避免误判）**：核心原生 E-mount **PDAF / AF-C**（`0xa979c6`）、**WorldFastest / Scanless AF**（`0x3c3d46` / `0xa602a0`）、**视频 AF 过渡速度开关**（`0x362cd0`）、**基础光学三项校正**（暗角自动低档 `0x22c1`、色差、旧版 16 点畸变 `0x1638`）、**静音光圈驱动**（`0x163a`）以及 **镜头固件版本透传**（`0x1387`）均对第三方镜头开放；同时确认 A7C II 2.01 固件中**不存在**针对第三方镜头的显式 `15fps` 连拍硬封顶（该机型物理连拍上限为 `10fps`）。

### 七大重点功能准入结论速览

| 功能领域 | 第三方 E-mount 镜头状态 | 限制主分类 | 核心机制与关键地址 |
|---|---|---|---|
| **呼吸效应补偿** | **完全封禁（菜单置灰）** | 类别 1（次类 3） | 三重封禁：`0x407a14(0x0d)` + `0x407a14(0x09)`（`0x1389e0` 要求两者同为真）+ `0xa98e84` (`P[0x162]` bit 1 清零) → CP `0x20a4` → AP `0x1c74` |
| **协同防抖 / Active SteadyShot** | **四重封禁（仅基础防抖/纯电子）** | 类别 1（次类 5） | 显式品牌范围检查 `0xa91da8` (`0x8000..0xBFFE` → AP `0x2779`) + `DividedInfoSteadyShotInfo (0x08/0x0f)` + `IS_LENS_SHIFT_CYCLE_A (cmd 0x5b/0x5c, P[0x161])` |
| **连拍速度与高速驱动** | **无 15fps 硬限速（机身 10fps 上限），但 5 条高速光圈/驱动链路降级** | 类别 1（次类 4） | 高速光圈 `0xa91d3c` (`0x1639`, 13 支索尼白名单) + `IrisDrivability (0x0b/0x0e, cmd 0x51..53)` + `LENS_DRIVE_FREQUENCY_A (cmd 0x5f, P[0x176..177])` + `Send Pos Cycle (cmd 0x41, 6 支白名单)` + `cmd 0x49 → 0x3c` |
| **AF-C / PDAF** | **核心开放；高阶单镜标定缺失且 v2 通道被封** | 类别 3（次类 1） | `0xa979c6`、`0x3c3d46`、`0xa602a0` 无品牌封锁；但 ZPD 90 项表 (`0x5164d8`) 与 `lensfile.bin` (57 VX) 无第三方档案，且 `Eclipse v2 (0x0a)`/`Camcurve (0x09)`/`FnoCorrect (0x0c)` 被 `0x407a60` 封禁 |
| **镜头光学校正** | **基础三项开放；19 点高精度畸变被封禁并降级至 16 点** | 类别 1（次类 3） | `0x1638` 基础畸变与 `0x22c1` 暗角保留；但 `0xa9835e` (37 处调用方 + 8 支索尼白名单 `0xab7898`) 因 `P[0x15d]` bit 7 清零强制将 `TC:DIST` / RAW Tag `0x7981/0x7983` 由 19 点 (`0x13`) 降级为 16 点 (`0x10`)；`OldAmtCL.bin` 仅含 32 支旧 A 卡口 |
| **视频自动对焦** | **准入开放；间接失去凸轮曲线/驱动频率/呼吸补偿** | 类别 2（次类 1） | `CheckSetMovieAfDriveSpeed (0x362cd0)` 无品牌检查；视频拉焦平滑度与防呼吸间接折损于 `F-03/F-07/F-08` 与马达能力差异 |
| **操控菜单与拨杆** | **部分交互开关被剥离** | 类别 1 | `afmf_sw_support (0x0335)`、`lens_ring_zoom_direction_support (0x0127)` 与 `Mount_GetLensSwitchInfo (0x40ca20, 4 支白名单)` 被 `Z=1` 清洗；DMF/OSS/功能环基础位保留 |

---

## 1. Phase 1 — 现有成果审计索引（复用 `a7c2-qemu`）

为避免重复已完成的基础逆向工作，本研究在启动静态逆向前完整审计了 `a7c2-qemu` 仓库的全部 7 个目标目录，并复测验证其核心产品枚举脚本 `report/lens-init-contract/verify_product_enum.py`（**53/53 断言全数通过**）。下表记录复用成果与本研究补齐的关键空白：

| 审计目录 | 复用的既有成果 | 本研究新发现与补齐空白 |
|---|---|---|
| `report/lens-init-contract/` | LIF 帧格式、cmd 0x01/0x07/0x08/0x3d 初始化握手序列、P=*(u32*)0x1a03cdc (1088B) 布局、LensModelID 存放位置 P[0x2b..0x2c]、产品枚举验证脚本（复测 53/53 PASS）。 | 原仓库仅研究 Z=0（索尼原厂）路径，未识别 0xa98fe8 的 Z=1 实为“第三方镜头全局清洗与降级总开关”。 |
| `report/lif-capability-owner/` | CP 能力消费者架构、IPC 0x2040/0x2044 向 AP 传递镜头状态与能力字段。 | 完整映射了 0x2044 全部 31 项 AP 属性名（含被 Z=1 清零的 0x0335/0x0127/0x1639 与被品牌封禁的 0x2779）及 0x20a4 呼吸补偿链路。 |
| `report/lif-bitmap-producer/` | support[0..99]@0x1719e40 命令支持位图生成机制、0x404de0 过滤器与 0xf8f997 常规掩码、未知标志 0x1b1a7b1。 | 破译了 0x404e68 z_mask 导致 32 条高阶 LIF 命令被封禁的全部消费方，并证实 0x1b1a7b1 仅为 3 支原厂旧镜 0x8036/37/38 怪癖兜底。 |
| `report/lif-handshake-contract/` | CP↔Lens 物理 UART/LIF 握手状态机与 VSync 周期帧交换协议。 | 追踪到 VSync cmd 0x05/0x06 清洗器 0xa9940e/0xa9951c 及子包 0x13/0x44 剥离对 19 点畸变校正的直接影响。 |
| `report/virtual-lens-hud/` | AP 侧 lens_information / HUD 焦距光圈显示与属性订阅模型。 | 通过 appFw.so 0x502ba98+0x5063468 完整解析了 0x2044/0x20a4 对应 HAITA 排他规则与菜单置灰机制。 |
| `analysis/` | ILCE-7CM2 2.01 ALLLANG (CXD90057_k8 / 0x20030014) BODYDATA.DAT 解包结构、CP 装载基址 0x108000、AP PT_LOAD 段偏移映射规则。 | 额外提取并深度解析了 lensfile.bin (57 VX)、OldAmtCL.bin (32 A-mount) 与 libInfraLensCommunicator.so。 |
| `runtime/analysis/device-models/` | 虚拟镜头设备模型与默认模拟参数（均位于 0x8xxx 索尼原厂 ID 段）。 | 构建了覆盖 0x8000..0xBFFE vs 0xC000..0xFFFE 及边界 ID 的完整反事实对比测试矩阵。 |

---

## 2. 固件 2.01 二进制清单与地址映射

所有逆向、查找表提取与自动化测试均基于未修改的 Sony ILCE-7CM2 官方 `2.01 ALLLANG` 固件包 `BODYDATA.DAT` 解包产物：

| 模块文件 | 架构 / 类型 | 字节数 | 地址到文件偏移映射 | SHA256 |
|---|---|---:|---|---|
| `BODYDATA.DAT` | 固件更新镜像容器 | 1,139,929,560 | 原始镜像 | `eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31` |
| `appFw.so` | AArch64 ELF64 (AP) | 99,960,744 | PT_LOAD[0] (`<0x51a6d00`): `raw = VA`；PT_LOAD[1]: `raw = VA - 0x10000` | `2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b` |
| `cpapp-b.bin` | ARM/Thumb-2 裸镜像 (CP) | 18,090,880 | `raw = VA - 0x108000` (`VA ∈ [0x108000, 0x1248b80)`) | `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428` |
| `libObj.so` | AArch64 ELF64 (AP) | 2,997,608 | ELF PT_LOAD | `c0897d72a40bf0a161fa7f89e9a34eef4d19e0506c7817a5c11a6f53897cdbbc` |
| `libInfraLensCommunicator.so` | AArch64 ELF64 (AP IPC 代理) | 14,544 | ELF PT_LOAD | `e61bf145f050dd037802871395c38d1c0471518130d5bcd2f621268da8c8f6ab` |
| `OldAmtCL.bin` | 旧 A-mount 光学修正库 | 161,766 | 文件偏移 `0x0` 起 | `40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e` |
| `lensfile.bin` | ZPD 镜头出瞳标定库 | 262,592 | 文件偏移 `0x0` 起 | `49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824` |

---

## 3. Phase 2 — 静态逆向深度剖析

### 3.1 镜头身份识别与 `Z`-Flag 全局清洗架构

当镜头挂载至 A7C II 机身并完成 LIF 物理握手后，CP 固件在 `cmd 0x07` 中获取 16-bit 小端 `LensModelID` 并存入参数结构体 `P = *(u32*)0x1a03cdc`（总长 1088 字节）的 `P[0x2b..0x2c]`。随后，初始化路径调用 `0xa98fe8` 计算全局单字节标志 `Z`（存入 RAM `0x1b1ad1d`）：

```c
// cpapp-b.bin @ 0xa98fe8 (raw 0x990fe8) — 原始 Thumb-2 指令等价逻辑
uint16_t lens_id = P[0x2b] | (P[0x2c] << 8);
uint8_t  ctx_17  = *(uint8_t*)0x1211317; // 零售 2.01 固件恒为 0
bool is_third_party = (ctx_17 == 0)
                   && ((lens_id & 0x0FFF) != 0x0FFF)
                   && ((lens_id >> 14) > 2); // 等价于 lens_id ∈ [0xC000, 0xFFFE] \ {0xCFFF,0xDFFF,0xEFFF}
*(uint8_t*)0x1b1ad1d = is_third_party ? 1 : 0;
```

由此构建的 CP → AP 跨核限制管线如下图所示：

```mermaid
flowchart TD
    A["LIF cmd 0x07: 读取 LensModelID P[0x2b..0x2c]"] --> B["0xa98fe8 计算 Z-Flag -> RAM 0x1b1ad1d"]
    B -->|"Z = 0 (索尼原厂 0x8000..0xBFFE)"| C["全通路径: 98 条 LIF 命令 / 全部分片数据 / 完整能力位"]
    B -->|"Z = 1 (第三方 0xC000..0xFFFE)"| D["0xa9902a() 驱动 12 处清洗与封禁入口"]
    D --> E["0x404de0 + z_mask(0x404e68): 禁用 32 条扩展 LIF 命令"]
    D --> F["0x407a14 + mask(0x407a60): 封禁 255 种 DividedInfo (仅留 0x00)"]
    D --> G["0xa99352: cmd 0x3d 掩码 0x0C01 + 清零 P[0x15c..0x178]"]
    D --> H["0xa99036/082/392/40e/51c: 清洗 cmd 0x07/08/09 与每帧 VSync 0x05/06"]
    A -->|"独立显式检查 (不经 Z-Flag)"| I["0xa91da8: 仅 0x8000..0xBFFE 允许 Active SteadyShot (0x2779)"]
    E --> J["CP 驱动控制环: 禁用 0x41/0x49/0x51-53/0x5a/0x5b-5c/0x5f"]
    F --> K["6 个 DividedInfo 子类失效: 呼吸/防抖/凸轮/Eclipse v2/F值/光圈驱动力"]
    G --> L["0xa9835e (37调用方): 19点畸变降级16点; 0xa91d3c: 高速光圈禁用"]
    H --> M["IPC 0x2044 / 0x20a4 -> AP appFw.so HAITA 规则菜单置灰"]
    I --> M
    K --> M
    L --> M
```

### 3.2 LIF 命令白名单降级（`0x404de0` 与 `z_mask @ 0x404e68`）

`0x404de0`（raw `0x2fcde0`）在构建全局命令支持位图 `support[0..99] @ 0x1719e40`（经 `0xa90758` / 别名 `0xa90f42` 查询）时，根据 `Z`-Flag 在两张 13 字节掩码间二选一：

- **原厂掩码 `0xf8f997`**（raw `0xe87997`）：`ffffffffffffffffffefffff07` — 放行 `0x01..0x63` 中除 `0x4d` 外的全部 **98** 条命令。
- **第三方 `z_mask` `0x404e68`**（raw `0x2fce68`）：`ffffffffffffffff000c000000` — `0x40` 以上仅放行 `0x4b, 0x4c`，强制屏蔽以下 **32 条**扩展命令：`0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4a, 0x4e, 0x4f, 0x50, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x5b, 0x5c, 0x5d, 0x5e, 0x5f, 0x60, 0x61, 0x62, 0x63`。

已逐一指令核验的核心被封命令消费方：

| 被封 LIF 命令 | CP 消费函数（VA） | 受影响子系统与行为变化 |
|---|---|---|
| `0x41` | `0x3eae54` (`Send Pos Cycle`)、`0x40590a` | 高频镜头位置周期回报被关闭 |
| `0x43` | `0xa91ff4`、`0xa92146` | 扩展 VSync 遥测位关闭 |
| `0x49` | `0xa5bd50`、`0xa5be84`、`0xa60370` | 增强对焦/光圈驱动在 `0xa5bd7c` 强制降级为旧版 `cmd 0x3c` |
| `0x4e` | `0x40acec` → `0xa95b2a` | 扩展初始化握手直接跳过 |
| `0x50` | `0xa971d6` | 与 `P[0x15d]` bit 6 联合门控，关闭 |
| `0x51, 0x52, 0x53` | `0xa8438c` / `0xa84396` / `0xa843a0` | `DividedInfoIrisDrivabilityData`（连拍高速光圈驱动力）被阻断 |
| `0x5a` | `0xa95bde`（8 处调用点） | Camera↔Lens v2 32 字节双向能力协商关闭 |
| `0x5b, 0x5c` | `0x4049bc` (`IS_LENS_SHIFT_CYCLE_A`)、`0xa98c92/9c` | 机身+镜头协同防抖偏移周期同步关闭 |
| `0x5d, 0x5e` | `0x404bb0` (`ALLOW_LENS_LOGDATA_COM_A`)、`0xa98cb8/c2` | 镜头诊断与日志传输关闭 |
| `0x5f` | `0x404a84` (`LENS_DRIVE_FREQUENCY_A`)、`0xa904b8` → `0xa8dd8e` | 高速 AF/镜头控制频率协商关闭 |
| `0x60` | `0xa90598` → `0xa8da8c` → `0x1b1a782` | 镜头扩展状态标志关闭 |

> **纠偏说明（`a7c2-qemu` 遗留未知标志 `0x1b1a7b1`）**：本研究同时定位并反汇编了 `0x404e88`（raw `0x2fce88`），确认其仅针对 3 支原厂老镜头 `{0x8036, 0x8037, 0x8038}` 且在 `context[0x21]` 特定位置位时禁用 `0x41..0x49`，属于原厂硬件怪癖兜底，**并非**第三方封锁。

### 3.3 `DividedInfo` 总闸门（`0x407a14`）与全部 6 个 C++ RTTI 子类

`0x407a14(type_id)` 在 `Z = 1` 时将镜头 `cmd 0x3d` 上报的 256-bit `DividedInfo` 位图（`P[0x13a..0x159]`）与 `0x407a60` 处的 32 字节掩码按位与：
`0100000000000000000000000000000000000000000000000000000000000000` — **仅 `bit 0`（`type_id = 0x00`）为 1，其余 255 种扩展数据全部强制归零**。全镜像 10 处调用方精准覆盖 `0x1107040..0x11070f0` 全部 6 个 `DividedInfo` 子类：

| 对象地址 | RTTI 类名 | 请求 `type_id` | 第三方（`Z = 1`）结果 | 额外叠加封锁 |
|---|---|---|---|---|
| `0x1107040` | `DividedInfoEclipseCom` | `0x0a`（v2）→ 回退 `0x00` | v2 被封，降级至旧版 `0x00` | 仅 `0x00` 在掩码中存活 |
| `0x1107080` | `DividedInfoCamcurveData` | `0x09` / `0x10`（v2） | **完全封禁** | `P[0x16b] & 0x30` 被清零；内置表 `0x3e61c0` 仅含 10 支索尼镜头 |
| `0x110709c` | `DividedInfoFnoCorrectAbility` | `0x0c` | **完全封禁** | — |
| `0x11070b8` | `DividedInfoBreathingCorrectionData` | `0x0d` | **完全封禁** | `0x1389e0` 要求与 Camcurve 同时有效；运行时 `0xa98e84` (`P[0x162]` bit 1) 亦被清零 |
| `0x11070d4` | `DividedInfoIrisDrivabilityData` | `0x0b` / `0x0e`（v2） | **三重封禁** | `cmd 0x51..0x53` 被 `z_mask` 禁；`P[0x162] & 0x38` 被清零 |
| `0x11070f0` | `DividedInfoSteadyShotInfo` | `0x08` / `0x0f`（v2） | **多重封禁** | `P[0x16b]` bit 2 被清零；叠加 `0xa91da8` 显式品牌拦截与 `cmd 0x5b/0x5c` 禁用 |

> **静态分析关键纠偏**：在 `cpapp-b.bin` 中，日志字符串 `CacheFlashBreathingCorrectionData`（`0x3e5b50`）紧邻函数 `0x3e5b74` 之前。仅靠字符串邻近极易误将 `0x3e5b74 / 0x3e61c0`（10 支原厂内置表）归属为呼吸补偿；经机器指令调用链交叉核验，`0x3e5b50` 实属前驱函数 `0x3e5ae0`（`DividedInfoBreathingCorrectionData`，存储单例 `0xa5694e`），而 `0x3e5b74 / 0x3e61c0` 实为 `DividedInfoCamcurveData`（存储单例 `0xa573ca`）。更关键的是，`0x1389e0` 评估呼吸补偿支持度时同时要求 `CamcurveData` 与 `BreathingCorrectionData` 均有效。

### 3.4 `cmd 0x3d` / `cmd 0x08` 能力清洗与 CP → AP `0x2044` 全 31 项属性映射

结合 `cpapp-b.bin` 的 `0xa9791a..0xa97ce0` 与 `appFw.so` 的属性元数据表（基址 `0x502ba98`，每项 16 字节，字符串池 `0x5063468`），本研究首次完整映射了 CP → AP IPC `0x2044` 全部 31 项镜头能力属性在 `Z = 1` 下的精确状态：

- **被 `Z = 1` / 品牌门控强制剥离的 4 项 AP 能力属性**：
  1. `0x2779` `lens_as_support`（`L+0x8d` ← `0xa91da8`）：显式品牌检查强制降级为 `1`（仅基础防抖），封禁 Active 协同防抖。
  2. `0x1639` `lens_iris_drive_high_speed_mode_support`（`L+0x8c` ← `0xa91d3c`）：`P[0x15c/15f]` bit 7 被 `0xa99352` 清零且兜底仅限 13 支索尼白名单，强制为 `1`（不支持）。
  3. `0x0127` `lens_ring_zoom_direction_support`（`L+0x8a` ← `P[0x15c]` bit 5）：被 `0xa99352` 清零，强制为 `1`（不支持变焦环方向设置）。
  4. `0x0335` `afmf_sw_support`（`L+0x7f` ← `P[0x51]` bit 3）：被 `0xa99082` 掩码 `0x077d56` 清零，强制为 `0`（不支持）。
- **另有独立 IPC `0x20a4` 封禁属性**：`0x1c74` `breathing_correction_lens_type`（`0x1389e0` → `0x8d9a36` → AP `0x3521660`），强制为 `NOT_SUPPORT`。
- **经核验保留给第三方镜头的 27 项基础属性**：包括 `0x011d` `PhaseAFSupported`、`0x011e` `LensAFSupported`、`0x0121` `LensFocalPlanePhaseDetectionAFSupport`、`0x0167` `focal_plane_phase_detection_area_support`、`0x1638` `select_distortion_support`（基础畸变）、`0x163a` `lens_iris_drive_silent_mode_support`（读 `P[0x4d]>>4`，未被 `0xa99082` 触碰）、`0x22c1` `select_shading_auto_low_support`（`P[0x52]` bit 2 在 `0x7d` 中存活）等。完整 31 项逐行对照表见 [`lens_restriction_db.md`](lens_restriction_db.md)。

### 3.5 七大功能准入与关键专题深度核查

1. **高精度 19 点镜头畸变校正（`0xa9835e`，37 处调用方）**：逆向定位到 `0xa9835e` 及其 8 支索尼兜底白名单 `0xab7898`（`{0x8021, 0x8025, 0x8031, 0x8035, 0x803f, 0x8055, 0x805c, 0x8062}`）直接控制 `TC:DIST` 畸变处理与 RAW ARW 标签写入（`0x507a90..0x507b84`，Tag `0x7981 / 0x7983`）。在 `0xb3b5a2` 与 `0xa9d0c6` 中，当 `0xa9835e()==1` 时使用 19 点高精度曲线（`0x13`，VSync 子包 `0x13`）；当 `Z=1` 导致 `P[0x15d]` bit 7 与 `P[0x15b]` bit 7 被 `0xa99352` 清零且子包 `0x13/0x44` 被 `0xa9951c` 剥离时，全部第三方镜头被迫回退至旧版 16 点/11 点（`0x10 / 0x0b`）畸变格式。
2. **连拍速度与 15fps 传闻核查**：全镜像普查 `appFw.so`（含 `0x276c` `setting_drive_mode_limit_cont_shooting_hi_plus` 与所有 `PRM_HAITA_order_for_drive_mode_limit_*`）及 `cpapp-b.bin`（含 `customFps_Elec_HiPlus`），确认 ILCE-7CM2 2.01 中**不存在**任何面向第三方镜头的显式 `15fps` 限速常量（A7C II 机身物理连拍上限为 `10fps`）。然而，第三方镜头在高速连拍与收缩光圈追焦中所需的 **5 条底层高速控制链路**（高速光圈 `0x1639`、`DividedInfoIrisDrivabilityData`、`LENS_DRIVE_FREQUENCY_A cmd 0x5f`、`Send Pos Cycle cmd 0x41`、`cmd 0x49`）全部被 `Z=1` 封禁或降级。
3. **PDAF / ZPD 与 `lensfile.bin`**：`0x5164d8` 在 3 张连续/邻近原厂表（`0xe8e464` 18 项 E-mount、`0xe8e970` 31 项 A-mount、`0xe8f1ac` 41 项组合与增距镜，共 **90 项**，精确验证 `0xe8e970 + 31 * 0x44 == 0xe8f1ac`）中按 `LensModelID` 映射至 `lensfile.bin` 内的 **57 个** `VX*` 静态标定档案，不含任何 `0xC000..0xFFFF` 第三方 ID。第三方镜头在 `0xb52538` 必然回退至 `mode 2`（依赖镜头动态发送的 `DividedInfoEclipseCom`），但其中新版 `type 0x0a` 又被 `0x407a60` 拦截，只能退守旧版 `type 0x00`。
4. **视频 AF、镜头固件版本、`OldAmtCL.bin`、增距镜与原厂怪癖表**：确认 `CheckSetMovieAfDriveSpeed (0x362cd0)`、镜头版本号读取（`P[0x27..0x28]` → `0x1387`）、`libInfraLensCommunicator.so`（20 个薄 IPC 符号）及机内电子增距 `CheckSetETelecon (0x35d38c)` 均不含第三方封锁；`OldAmtCL.bin` 仅含 32 支 Minolta/Sony 老 A 卡口静态校正；`0xef2bac`（14 支原厂旧镜）与 `0x404e88`（`0x8036/37/38`）均确认为原厂硬件怪癖兼容补丁，与第三方软件封禁严格区分。

---

## 4. Phase 4 — 六类限制分类矩阵

| 类别 | 分类定义 | 本研究条目数 | 条目清单 | 核心判定依据 |
|---:|---|---:|---|---|
| **类别 1** | 品牌或型号相关的软件准入限制 | 10 | F-01, F-02, F-03, F-04, F-05, F-06, F-07, F-08, F-09, F-10 | 仅改变 `LensModelID` 至 `0xC000..0xFFFE` 即触发掩码清零、命令封禁或显式原厂 ID 白名单拒绝（反事实仿真 100% 证实） |
| **类别 2** | 镜头能力不足导致的兼容性限制 | 2 | F-12, F-15 | 无品牌/ID 歧视，受镜头自身执行器能力声明或特定原厂老旧型号硬件怪癖兼容分支决定 |
| **类别 3** | 缺少镜头校正或标定数据 | 2 | F-11, F-13 | 机身静态标定库（`lensfile.bin` 57 VX / `OldAmtCL.bin` 32 A-mount）客观不含第三方型号数据 |
| **类别 4** | 物理硬件限制 | 1 | F-14 | 受限于机身 10fps 物理快门/传感器上限或 SEL14TC/20TC 突出前组机械后部空间冲突 |
| **类别 5** | 镜头通信协议限制 | 1 | F-16 | 索尼基础公开 LIF 命令集（`0x01..0x40`）与未公开 v2 扩展/分片/增距透传协议的线格式与状态机断层 |
| **类别 6** | 尚未取得足够证据的疑似限制 | 1 | F-17 | 代码分支存在性已确认，但毫秒级动态 AF-C 追焦/连拍降速幅度与高帧率机身（A1/A9）15fps 封顶尚缺真机/跨机型实测 |

---

## 5. Phase 5 — 全部发现证据卡（F-01 ~ F-17，逐条完整 12 项字段）

以下 17 张证据卡直接由已通过自动化测试核验的 `lens_restriction_db.json` 生成，确保每一项发现均完整记录 Phase 5 要求的全部 12 个字段及对应原始代码/数据窗口哈希：

### F-01: 第三方镜头身份分类器（Z-Flag 判定引擎）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：全局第三方镜头识别与清洗/降级开关（Z-Flag，控制 12 个 CP 核心通信与能力清洗入口）
- **涉及镜头**：所有 LensModelID 位于 0xC000..0xFFFE（且低 12 位 != 0xFFF，即排除 0xCFFF/0xDFFF/0xEFFF/0xFFFF）的第三方 E-mount 镜头（涵盖 Sigma、Tamron、Samyang、Viltrox、Sirui 等全部获授权/逆向分配的第三方 E 卡口型号段）；所有索尼原厂 E-mount（0x8000..0xBFFE）及 A-mount 镜头均判定 Z=0
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin (ARM/Thumb-2, load base 0x108000)`
- **函数地址与文件偏移**：`Producer 0xa98fe8 (raw 0x990fe8); Getter 0xa9902a (raw 0x99102a); Flag RAM byte 0x1b1ad1d`
- **原始判断逻辑**：
  读取 cmd 0x07 写入的参数块 P = *(u32*)0x1a03cdc 中 16-bit 小端 LensModelID = P[0x2b] | (P[0x2c] << 8) 与全局上下文 context[0x17] (0x1211317，零售 2.01 固件恒为 0)。原始 Thumb-2 指令 0xa99004..0xa99026：ubfx r1, r0, #0, #12; cmp.w r1, #0xfff; beq 0xa99020 (Z=0); cmp.w r0, #0xc000 (实际编码: lsrs r0, r0, #14; cmp r0, #2; ble -> Z=0; else Z=1)。等价谓词：Z = ((LensModelID & 0x0FFF) != 0x0FFF) && ((LensModelID >> 14) > 2)，写入 [0x1b1ad1d]。
- **上下游调用关系**：
  上游：LIF 初始化握手收到 cmd 0x07 后在挂载初始化路径写入 P[0x2b..0x2c] 并调用 0xa98fe8() 计算 Z-Flag。
  下游：0xa9902a() 共有 12 个已核验直接调用方：0x404e26 (LIF 命令白名单过滤器)、0x407a22 (DividedInfo 总闸门)、0x40ba00 (cmd 0x07 清洗)、0x40ad2e (cmd 0x08 清洗)、0x40afba (cmd 0x3d 清洗)、0x40bb06 (cmd 0x09 清洗)、0x4056ec/0x4057a0 (VSync cmd 0x05/0x06 清洗)、0xa86cea/0xa86e62 (运行时数据包清洗)、0xa92002/0xa92176 (cmd 0x0a 遥测位图构建)。
- **静态与动态验证证据**：
  静态核验（100% 指令级确认）：已校验 cpapp-b.bin raw 0x990fe8..0x991035 原始 Thumb-2 机器码与 12 个 BL 调用点；同时确认 a7c2-qemu 的 report/lens-init-contract/ 仅验证了 Z=0 索尼原厂路径（verify_product_enum.py 53/53 PASS），未识别 Z=1 语义。
  动态验证状态：已完成与原始二进制等价的位级仿真测试覆盖全部边界 ID（0x0001..0xFFFF）；未进行真机或完整 QEMU 第三方实镜动态测试。
- **限制的技术原因**：按 LensModelID 最高 2 位（bits[15:14] == 0b11，即 0xC000..0xFFFF 第三方分配段）一刀切将所有第三方镜头置入受限兼容模式（Z=1），无论镜头实际硬件/固件能力如何，后续一律经过协议与能力位清洗器。
- **是否存在改善空间**：技术架构上，若相机厂商改用基于能力协商/版本握手与校验和验证的准入机制，而非按 LensModelID 高位段一刀切清零，可在不降低兼容安全性的前提下允许通过测试的第三方镜头按实际能力启用扩展特性。
- **潜在稳定性风险**：无条件放开未经充分验证的第三方镜头扩展协议可能引发时序偏差、VSync 数据包解析错位或通信超时；原厂设计 Z-Flag 清洗器的初衷包含隔离未知第三方固件实现差异的风险。
- **证据可信度**：极高（100% 原始机器指令与全部 12 处调用点交叉核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `Z_flag_producer_0xa98fe8` | `cpapp-b.bin` | `0xa98fe8` | `0x990fe8` | 66 B | `7f2f2f339864ef98` | `4af61d510022c0f2b1110a7041f20032...` |
  | `Z_flag_getter_0xa9902a` | `cpapp-b.bin` | `0xa9902a` | `0x99102a` | 12 B | `cd996fd3426736d0` | `4af61d50c0f2b11000787047` |

### F-02: LIF 扩展通信命令白名单降级（32 条扩展命令强制禁用）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制；次分类：类别 5（镜头通信协议限制）
- **受影响功能**：32 条高阶 LIF 通信命令（0x41..0x4a、0x4e..0x63），直接阻断高频位置回报（0x41）、增强驱动（0x49）、扩展握手（0x4e/0x5a）、高速光圈驱动力传输（0x51..0x53）、协同防抖偏移周期（0x5b/0x5c）、镜头驱动频率协商（0x5f）与日志通信（0x5d/0x5e）
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头（LensModelID 0xC000..0xFFFE 且低 12 位 != 0xFFF），即使镜头在 cmd 0x01 支持位图中主动声明支持这些命令
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`Filter 0x404de0 (raw 0x2fcde0); normal_mask 0xf8f997 (raw 0xe87997); z_mask 0x404e68 (raw 0x2fce68)`
- **原始判断逻辑**：
  在 0x404e26 调用 0xa9902a() 获取 Z-Flag。当 Z==0 时选取 13 字节掩码 0xf8f997 (ff ff ff ff ff ff ff ff ff ef ff ff 07，允许 0x01..0x63 中除 0x4d 外的全部 98 条命令)；当 Z==1 时切换至 0x404e68 的 z_mask (ff ff ff ff ff ff ff ff 00 0c 00 00 00)，与镜头声明的 cmd 0x01 位图逐位按位与后写入 support[0..99]@0x1719e40。结果：0x40 以上仅保留 0x4b 与 0x4c 两条命令，0x41..0x4a 及 0x4e..0x63 共 32 条扩展命令全部强制清零。
- **上下游调用关系**：
  上游：LIF 初始化解析 cmd 0x01 镜头命令支持位图后调用 0x404de0。
  下游：全局支持查询函数 0xa90758（别名 0xa90f42）读取 support[cmd]@0x1719e40，直接控制：0x3eae54/0x40590a (cmd 0x41 Send Pos Cycle)、0xa91ff4/0xa92146 (cmd 0x43)、0xa5bd50/0xa5be84/0xa60370 (cmd 0x49，降级回 cmd 0x3c)、0x40acec->0xa95b2a (cmd 0x4e 扩展初始化)、0xa971d6 (cmd 0x50)、0xa8438c/96/a0 (cmd 0x51..0x53 IrisDrivability)、0xa95bde 等 8 处 (cmd 0x5a v2 能力协商)、0x4049bc/0xa98c92 (cmd 0x5b/0x5c IS_LENS_SHIFT_CYCLE_A)、0x404bb0/0xa98cb8 (cmd 0x5d/0x5e 日志)、0x404a84/0xa904b8 (cmd 0x5f LENS_DRIVE_FREQUENCY_A)、0xa90598 (cmd 0x60)。
- **静态与动态验证证据**：
  静态核验：直接从 cpapp-b.bin 读取 0x404de0..0x404e75 机器码及 0xf8f997、0x404e68 两份 13 字节掩码表并逐位核验全部 99 条命令；同时排除了 0x404e88（0x1b1a7b1）对 0x41..0x49 的屏蔽——该路径仅针对 3 支原厂老镜头 0x8036/0x8037/0x8038 且需 context[0x21] 置位，属原厂硬件怪癖兜底。
  动态验证状态：静态字节级核验 + Python 逐位仿真测试；未在真机执行抓包。
- **限制的技术原因**：通过固定 13 字节命令掩码将第三方镜头的 E-mount 通信协议硬性锁死在旧版基础命令集（0x01..0x40 + 0x4b/0x4c），阻止其使用索尼后续引入的所有高速/协同/v2 扩展 LIF 命令。
- **是否存在改善空间**：属于纯固件策略层面的掩码限制；技术上需相机厂商开放授权协议规范与分级命令准入认证（如 cmd 0x5a 能力协商）。
- **潜在稳定性风险**：若第三方镜头未严格实现 0x41/0x49/0x5b/0x5f 等实时周期命令的帧同步与错误恢复状态机，强行启用可能导致通信断言（如 PosCycleSendError / IS_LENS_SHIFT_CYCLE 失败）甚至死机。
- **证据可信度**：极高（100% 原始机器指令、两份掩码表及全部消费方调用链已验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `LIF_cmd_bitmap_filter_0x404de0` | `cpapp-b.bin` | `0x404de0` | `0x2fcde0` | 136 B | `c7d2b18f3d5833c6` | `f0b503af4df804bd0446012c01d10120...` |
  | `LIF_cmd_z_mask_0x404e68` | `cpapp-b.bin` | `0x404e68` | `0x2fce68` | 13 B | `5b772f660d423916` | `ffffffffffffffff000c000000` |
  | `LIF_cmd_normal_mask_0xf8f997` | `cpapp-b.bin` | `0xf8f997` | `0xe87997` | 13 B | `e5604552c2f24678` | `ffffffffffffffffffefffff07` |
  | `Sony_3lens_quirk_0x404e88` | `cpapp-b.bin` | `0x404e88` | `0x2fce88` | 96 B | `bdda41665928c0b7` | `4af2b1700021c0f2b110017043f6dc41...` |

### F-03: DividedInfo 分片镜头数据下载总闸门（封禁除 type 0x00 外的全部 255 种扩展数据）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：全部 6 个 DividedInfo 子系统：呼吸补偿数据（0x0d）、协同防抖数据（0x08/0x0f）、凸轮曲线数据（0x09/0x10）、高精度 Eclipse 瞳孔/渐晕 v2 数据（0x0a）、光圈 F 值校正能力（0x0c）、光圈驱动力表（0x0b/0x0e）
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头（即使镜头内置闪存保存了合法格式的 DividedInfo 标定数据并在 cmd 0x3d 位图中声明支持）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`Gate 0x407a14 (raw 0x2ffa14); 32-byte Z-mask 0x407a60..0x407a7f (raw 0x2ffa60..0x2ffa7f)`
- **原始判断逻辑**：
  0x407a14(uint8_t type_id) 从 P[0x13a + (type_id >> 3)] 读取镜头在 cmd 0x3d 上报的 DividedInfo 支持位。在 0x407a22 调用 0xa9902a() 检查 Z-Flag：当 Z==0 时直接返回镜头原始位；当 Z==1 时与 0x407a60 处的 32 字节常量表按位与：01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00。仅 bit 0（type_id == 0x00，旧版基础 Eclipse 数据）为 1，其余 type_id 0x01..0xFF 恒返回 0！
- **上下游调用关系**：
  上游：cmd 0x3d 将镜头支持的 256-bit DividedInfo 位图写入 P[0x13a..0x159]。
  下游：全镜像 10 处调用方覆盖全部 6 个 DividedInfo RTTI 子类（0x1107040..0x11070f0）：0x407de0/0x407dee (DividedInfoEclipseCom: type 0x0a 封禁、回退 0x00)、0x41e65c (type 0x0a)、0xa92918 (DividedInfoBreathingCorrectionData: type 0x0d)、0xa92b14 (DividedInfoCamcurveData: type 0x09/0x10)、0xa930be (DividedInfoFnoCorrectAbility: type 0x0c)、0xa932fa/0xa93302 (DividedInfoIrisDrivabilityData: type 0x0b/0x0e)、0xa9350c (DividedInfoSteadyShotInfo: type 0x08/0x0f)、0xa98c88 (IS_LENS_SHIFT_CYCLE_A: type 0x0a)。
- **静态与动态验证证据**：
  静态核验：已校验 0x407a14..0x407a7f 完整机器码、32 字节掩码、10 个 BL 调用方及 0x1107040..0x11070f0 全部 6 个 C++ RTTI 类虚表。
  动态验证状态：Python 位级精确模型已遍历全部 256 个 type_id；未进行真机动态抓取。
- **限制的技术原因**：索尼通过单点 32 字节掩码彻底关闭了第三方镜头经由 cmd 0x3a/0x3b 向机身传输高阶光学/机械标定表的通道，仅保留最早期初代 E-mount 兼容所必需的基础 type 0x00。
- **是否存在改善空间**：此为最核心的单一软件准入闸门；若厂商标准化 DividedInfo 数据格式与校验机制并按校验结果而非品牌段放行，第三方镜头即可提供自研呼吸补偿、防抖与凸轮曲线标定数据。
- **潜在稳定性风险**：DividedInfo 数据直接参与实时光圈控制、对焦预测、裁切缩放与防抖计算，若载荷格式或尺寸校验不严可能导致越界（如日志中已见 datasize is over 检查）或画面抖动异常。
- **证据可信度**：极高（100% 原始机器指令、32 字节掩码与全部 6 个子类 RTTI/调用链核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `DividedInfo_gate_0x407a14` | `cpapp-b.bin` | `0x407a14` | `0x2ffa14` | 76 B | `b5057b0d3294dd1b` | `d0b502af044688f288f7022818db91f2...` |
  | `DividedInfo_z_mask_0x407a60` | `cpapp-b.bin` | `0x407a60` | `0x2ffa60` | 32 B | `01d0fabd251fcbbe` | `01000000000000000000000000000000...` |

### F-04: cmd 0x3d 扩展能力位全量清零器（P[0x15a..0x15b] 掩码 0x0C01，P[0x15c..0x178] 全清零）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：数十项现代 E-mount 镜头扩展能力位：19 点高精度畸变校正（P[0x15d] bit 7 & P[0x15b] bit 7）、变焦环旋转方向设置（P[0x15c] bit 5）、高速光圈驱动（P[0x15c/15f] bit 7）、最大镜头驱动频率（P[0x176..0x177]）、协同防抖偏移周期（P[0x161]）、镜头物理拨杆扩展信息（P[0x16b] bit 3）、呼吸/凸轮/光圈驱动力 v2 能力位（P[0x162]/P[0x16b]）等
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`Sanitizer 0xa99352 (raw 0x991352); Callsite 0x40afba (raw 0x302fba)`
- **原始判断逻辑**：
  收到 cmd 0x3d 应答并拷贝至 P[0x139..] 后，0x40afba 调用 0xa9902a() 检查 Z-Flag；若 Z==1 则调用 0xa99352(buf)：1) 将 buf[0x21..0x22]（即 P[0x15a..0x15b]）与常量 0x0C01 按位与（32 位扩展字中仅保留 bit 0、10、11 三位，其余 29 位含 P[0x15b] bit 0/4/7 全部清零）；2) 调用 memset 将 buf[0x23..0x3f]（即 P[0x15c..0x178]，共 29 字节）全部覆写为 0x00。
- **上下游调用关系**：
  上游：LIF cmd 0x3d 接收处理 0x40af80..0x40afd0 -> 0xa9902a() -> 0xa99352()。
  下游：全镜像 209 处 0x1a03cdc 引用中，已完整映射受清零影响的 CP 消费方包括：P[0x15b] bit 7 (0x41e9d2/0x421646/0xa98316)、P[0x15c] bit 5 (0xa97bd4 -> AP 0x0127 lens_ring_zoom_direction_support)、P[0x15c/15f] bit 7 (0xa91d3c -> AP 0x1639 lens_iris_drive_high_speed_mode_support)、P[0x15d] bit 7 (0xa9835e 37 处调用方 -> 19 点畸变校正)、P[0x160] bit 7 (0xa4adfa 参数限幅 0x7fff)、P[0x161] (0x4049fc IS_LENS_SHIFT_CYCLE_A、0xa983ce 畸变模式)、P[0x162] (13 处读者含 0x3eaee0 PosCycle、0xa98e94 呼吸、0xa84416 光圈驱动力)、P[0x163..0x16a] (0xa925d4 8 字节能力位图)、P[0x16b] (0x40ca96 镜头拨杆、0xa934ba 防抖 v2、0xa5851e 凸轮 v2)、P[0x176..0x177] (0xa8ddbc/0xa8ddc0 最大驱动频率)。
- **静态与动态验证证据**：
  静态核验：0xa99352 与 0x40afba 原始机器码及全镜像 209 处 P 指针读取点均已交叉核验。
  动态验证状态：已在测试集中对全置 1 的 cmd 0x3d 载荷执行精确位级清洗模拟并验证所有下游消费方输出。
- **限制的技术原因**：与 F-02、F-03 形成多重纵深防御：即使单点绕过命令掩码，cmd 0x3d 中承载现代镜头能力位的所有字节（P[0x15c..0x178]）已在解析入口即被彻底抹除。
- **是否存在改善空间**：属于纯品牌段软件清零机制；若改为按协议版本与特性自检放行，可避免误杀第三方镜头真实支持的硬件能力。
- **潜在稳定性风险**：部分扩展能力位（如 P[0x160] 16-bit 范围标志、P[0x162] 驱动扩展标志）会改变下游控制指令的位宽或帧格式，需镜头固件与机身严格对齐。
- **证据可信度**：极高（100% 原始机器指令及下游 209 处引用普查验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `cmd3d_sanitizer_0xa99352` | `cpapp-b.bin` | `0xa99352` | `0x991352` | 64 B | `7f85266ea2eabbb4` | `80b56f46024690f822c00021034612f8...` |
  | `cmd3d_sanitizer_callsite_0x40afba` | `cpapp-b.bin` | `0x40afba` | `0x302fba` | 22 B | `d28cdf46e02ed510` | `8ef236f0012802d120468ef2c5f143f6...` |

### F-05: cmd 0x07/0x08/0x09 与 VSync 实时遥测数据包清洗器（逐帧剥离扩展字段）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：初始化基础属性（AF/MF 开关支持标志 P[0x51] bit 3 -> AP 0x0335 afmf_sw_support、强制置位 P[0x52] bit 7、光学/对焦时序字段覆盖保守默认值）以及 VSync cmd 0x05/0x06 实时遥测子包（0x03..0x18、0x40..0x44 等）
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`0xa99036 (raw 0x991036, cmd 0x07); 0xa99082 (raw 0x991082, cmd 0x08); 0xa99392 (raw 0x991392, cmd 0x09); 0xa9940e/0xa9951c (raw 0x99140e/0x99151c, VSync cmd 0x05/0x06); 0xa993ca/0xa993f4 (runtime)`
- **原始判断逻辑**：
  1) cmd 0x07 (0x40ba00 -> 0xa99036)：body[1..2] &= 0x03f3，覆写 body[8]=0x00、body[9]=0xa0，清零 body[0x0c..0x0f] 与 body[0x1b..0x22]，body[0x1a] &= 0x64。
  2) cmd 0x08 (0x40ad2e -> 0xa99082)：将 LE24(body+0x0d)（即 P[0x51..0x53]）执行 (val & 0x077d56) | 0x008000——清零 P[0x51] bit 3 (afmf_sw_support) 与 bit 5、清零 P[0x52] bit 1，强制置位 P[0x52] bit 7（0xa982b0 读者：0x404678/0x9dc630），并保留 P[0x52] bit 2 (select_shading_auto_low_support)；同时用保守默认值覆盖 body[0x20..0xc9] 多项对焦/光学时序字段。
  3) cmd 0x09 (0x40bb06 -> 0xa99392) 与 VSync cmd 0x05/0x06 (0x4056ec/0x4057a0 -> 0xa9940e/0xa9951c)：每个 VSync 周期持续按子包 ID 过滤并剥离 0x03..0x18、0x40..0x44（含 0x13/0x44 扩展畸变子包）中的扩展状态位。
- **上下游调用关系**：
  上游：0x40ba00 (cmd 0x07)、0x40ad2e (cmd 0x08)、0x40bb06 (cmd 0x09)、0x4056ec/0x4057a0 (VSync)、0xa86cea/0xa86e62 (运行时包) 均先调用 0xa9902a()。
  下游：P[0x51] bit 3 -> 0xa97b58 -> 0x2044 L+0x7f -> AP 0x3520560 -> ev+0x2c -> 0x2dd12d8 写入 AP 属性 0x0335 (afmf_sw_support)；VSync 子包 0x13/0x44 -> 0x41e930/0x41e9ee (扩展光学/畸变遥测)。
- **静态与动态验证证据**：
  静态核验：所有 7 个清洗函数入口及掩码常量（0x03f3、0x64、0x077d56、0x008000）与 AP 0x2dd12d8 (pid 0x0335) 均已指令级核验。
  动态验证状态：Python 仿真已验证掩码对每个位的保留与剥离行为；未进行真机实测。
- **限制的技术原因**：在基础初始化和每帧 VSync 通道中持续强制将第三方镜头参数收敛到旧版子集与保守默认时序，防止未授权字段进入机身控制环。
- **是否存在改善空间**：对于已被标准 LIF 协议定义的基础字段（如镜头机身 AF/MF 开关状态），完全具备按镜头声明值如实透传的技术可行性。
- **潜在稳定性风险**：P[0x52] bit 7 与 body[0x20..0xc9] 默认值直接影响驱动时序参数，随意去除清洗若镜头返回异常数值可能导致对焦过冲或超时。
- **证据可信度**：极高（100% 原始机器指令、掩码常量及 AP 0x0335 属性映射已验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `cmd07_sanitizer_0xa99036` | `cpapp-b.bin` | `0xa99036` | `0x991036` | 76 B | `f7c172b3a66ac801` | `014611f8012f4b7842ea032240f2f333...` |
  | `cmd08_sanitizer_head_0xa99082` | `cpapp-b.bin` | `0xa99082` | `0x991082` | 112 B | `5fb0c299dcd4858d` | `f0b503af2de9000b04460025e0234ff0...` |
  | `cmd09_sanitizer_0xa99392` | `cpapp-b.bin` | `0xa99392` | `0x991392` | 56 B | `8ec3540c21b89d7c` | `0246817812f8013f43ea0121937841ea...` |
  | `vsync_cmd5_sanitizer_head_0xa9940e` | `cpapp-b.bin` | `0xa9940e` | `0x99140e` | 48 B | `2c98540aa085615b` | `d0b502af82b00446684605222146f6f7...` |
  | `vsync_cmd6_sanitizer_head_0xa9951c` | `cpapp-b.bin` | `0xa9951c` | `0x99151c` | 48 B | `d80e2a4ba25a105c` | `d0b502af82b00446684606222146f6f7...` |

### F-06: 协同防抖与增强防抖（Active SteadyShot / Body+Lens 协同）四重软件封禁

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制；次分类：类别 5（镜头通信协议限制）
- **受影响功能**：机身+镜头协同光学防抖、视频增强防抖（Active / Dynamic Active SteadyShot 中的镜头协同模式，AP 属性 0x2779 lens_as_support）、IS_LENS_SHIFT_CYCLE_A 周期同步（cmd 0x5b/0x5c）
- **涉及镜头**：所有第三方 E-mount 镜头（LensModelID >= 0xC000，包括自带 OS/VC 光学防抖的 Sigma/Tamron 镜头）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; appFw.so SHA256: 2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
- **所属二进制模块**：`cpapp-b.bin + appFw.so`
- **函数地址与文件偏移**：`CP 0xa91da8 (raw 0x989da8, 显式品牌范围检查); CP 0xa934e0 (raw 0x98b4e0, DividedInfoSteadyShotInfo); CP 0x4049bc (raw 0x2fc9bc, IS_LENS_SHIFT_CYCLE_A); CP 0xa98c76 (raw 0x990c76); AP 0x2dd24c0 (raw 0x2dd24c0, pid 0x2779)`
- **原始判断逻辑**：
  四重独立封禁叠加：
  1) 显式品牌 ID 范围检查 0xa91da8（甚至不依赖 Z-Flag！）：读取 LensModelID，执行 subs r1, r0, #0x8000; cmp r1, #0x4000; bhs return_0 且 (ID & 0x0FFF) != 0x0FFF。仅允许 0x8000 <= ID < 0xC000 的索尼原厂镜头返回 1，第三方镜头恒返回 0 -> 0xa97bfa 将 0x2044 L+0x8d 强制置为 1 (LENS_AS_SUPPORT) 而非 2 (LENS_AS_ACTIVE_SUPPORT) -> AP 0x2779 lens_as_support。
  2) DividedInfoSteadyShotInfo (0xa934e0 -> 0x407a14(0x08))：被 0x407a60 掩码硬封禁。
  3) DividedInfoSteadyShotInfo v2 (0xa934ba 读取 P[0x16b] bit 2 -> type 0x0f)：被 0xa99352 清零且被 0x407a60 封禁。
  4) IS_LENS_SHIFT_CYCLE_A (0x4049bc & 0xa98c76)：需 cmd 0x5b/0x5c（被 z_mask 禁用）、0x407a14(0x0a)（被 0x407a60 禁用）以及 P[0x161] bits 2:1（被 0xa99352 清零），三重阻断。
- **上下游调用关系**：
  CP 路径 A：0xa91da8 -> 0xa97bfa (0x2044 L+0x8d) -> AP 0x3520f78 (ev+0x88) -> AP 0x2dd24c0 写入 0x2779 (lens_as_support) -> AP HAITA 规则 PRM_HAITA_lens_as_support_lens_information_FEATURE_MANAGER_steadyshot_correct_method_with_body（限制 OPTICAL_AND_ELECTRICAL 协同模式，回退 ONLY_ELECTRICAL 或基础防抖）。
  CP 路径 B：0xa934e0 / 0xa93476 (DividedInfoSteadyShotInfo @ 0x11070f0) -> 0x407a14(0x08/0x0f)。
  CP 路径 C：0x4049bc (IS_LENS_SHIFT_CYCLE_A) -> 0xa98c76 -> 0xa90758(0x5b/0x5c) + 0x407a14(0x0a) + P[0x161]。
- **静态与动态验证证据**：
  静态核验：0xa91da8 显式范围检查指令、0xa97bfa->0x2044->AP 0x2dd24c0 (pid 0x2779) 完整跨核链路、DividedInfoSteadyShotInfo (0x11070f0) 与 IS_LENS_SHIFT_CYCLE_A 均已完成机器指令交叉核验。
  动态验证状态：Python 边界仿真已验证 0x7FFF/0x8000/0xBFFE/0xBFFF/0xC000/0xFFFE 全部返回分支；未执行真机视频防抖实测。
- **限制的技术原因**：既有直接按品牌 ID 段拦截的硬编码准入检查（0xa91da8，不经 Z-Flag 独立拦截），又叠加了防抖标定数据（0x08/0x0f）与镜头偏移周期同步命令（0x5b/0x5c）的 Z-Flag 封禁，导致第三方镜头无法进入机身+镜头闭环协同防抖。
- **是否存在改善空间**：基础层面的 lens_as_support 显式品牌拦截属于纯软件准入限制；但要实现高质量闭环协同防抖，还需第三方镜头同步实现 cmd 0x5b/0x5c 偏移周期同步与 DividedInfoSteadyShotInfo 参数表，避免机身 IBIS 与镜头 OS/VC 互相抵消振荡。
- **潜在稳定性风险**：若强制启用协同模式而镜头未精确同步镜头位移相位/增益标定参数，机身传感器位移与镜头防抖镜组可能产生相位冲突，导致画面果冻、抽搐或防抖劣化。
- **证据可信度**：极高（CP+AP 跨核指令级全链路验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `lens_as_support_brand_gate_0xa91da8` | `cpapp-b.bin` | `0xa91da8` | `0x989da8` | 48 B | `4e6c2debf0b4063c` | `43f6dc40c0f2a0100168002081b3b0b5...` |
  | `IS_LENS_SHIFT_CYCLE_A_0x4049bc` | `cpapp-b.bin` | `0x4049bc` | `0x2fc9bc` | 100 B | `80e246130ee207ab` | `f0b503af4df804bd4af2a17504464af2...` |
  | `IS_LENS_SHIFT_CYCLE_check_0xa98c76` | `cpapp-b.bin` | `0xa98c76` | `0x990c76` | 52 B | `486b95acdfcfb906` | `80b56f46f9f731fefaf718f9052813d1...` |
  | `DividedInfoSteadyShotInfo_init_0xa934e0` | `cpapp-b.bin` | `0xa934e0` | `0x98b4e0` | 64 B | `f1f40ed3ee7b38c8` | `d0b502af43f64c644af655210020c0f2...` |
  | `DividedInfoSteadyShotInfo_v2_bit_0xa934a0` | `cpapp-b.bin` | `0xa934a0` | `0x98b4a0` | 48 B | `d2cae4f8eaaba35f` | `24f04cffb0b13b200ce024f03aff78b1...` |
  | `AP_0x2044_lens_as_support_0x2779` | `appFw.so` | `0x2dd24c0` | `0x2dd24c0` | 96 B | `443d3d495f5b790d` | `968a40b9a2031b8b9e1a93d2051b93d2...` |

### F-07: 呼吸效应补偿（Breathing Compensation）三重软件封禁

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制；次分类：类别 3（缺少镜头校正或标定数据）
- **受影响功能**：视频呼吸效应补偿菜单开关（setting_lens_comp_breathing 0x059c）与实时视角缩放补偿计算
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头（即使第三方镜头在自身闪存中存储合规呼吸补偿数据与凸轮曲线数据，机身仍拒绝下载并强制置灰）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; appFw.so SHA256: 2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
- **所属二进制模块**：`cpapp-b.bin + appFw.so`
- **函数地址与文件偏移**：`CP 0xa928f6 (raw 0x98a8f6, DividedInfoBreathing init); CP 0x1389e0 (raw 0x309e0, 支持度判定); CP 0xa98e84 (raw 0x990e84, P[0x162] bit 1); CP 0x8d9a36 (raw 0x7d1a36, IPC 0x20a4); AP 0x3521660 (raw 0x3521660, breathing_correction_lens_type 0x1c74)`
- **原始判断逻辑**：
  三重独立阻断：
  1) 0x1389e0 支持度评估要求同时满足 (DividedInfoCamcurveData 有效 [0xa58234 || 0xa584dc == 1]) AND (DividedInfoBreathingCorrectionData 有效 [0xa56b12 == 1])，才将状态字节 [0x204d7d4+0x229] 设为 1（支持），否则设为 2（不支持）。
  2) DividedInfoBreathingCorrectionData (0x11070b8, init 0xa928f6, VSYNC 0x407b68) 请求 type_id=0x0d，DividedInfoCamcurveData (0x1107080, init 0xa92af2, VSYNC 0x407bfc) 请求 type_id=0x09/0x10——两者均被 0x407a14(0x407a60 掩码) 在 Z==1 时硬性阻断；且 Camcurve 内置兜底表 0x3e61c0 仅覆盖 10 支原厂旧索尼镜头（无第三方 ID）。
  3) 运行时呼吸同步计算 0x993c68 -> 0xa4e598 -> 0xa4e654 进一步调用 0xa98e84 读取 P[0x162] bit 1，该位被 0xa99352 在 Z==1 时强制清零。
  结果：CP 通过 IPC 0x20a4 (0x8d9a36) 与 0x205a (0x8d7880) 向 AP 上报不支持，AP 0x3521660 设置 0x1c74 breathing_correction_lens_type = NOT_SUPPORT，HAITA 规则禁用 0x059c 菜单项。
- **上下游调用关系**：
  DividedInfoCamcurveData (0xa92af2 -> 0x407a14(0x09)) & DividedInfoBreathingCorrectionData (0xa928f6 -> 0x407a14(0x0d)) -> 存储 0xa573ca / 0xa5694e (CacheFlashBreathingCorrectionData @ 0x3e5b50) -> 0x1389e0 写入 [0x204d7d4+0x229] = 1/2 -> IPC 0x205a (0x8d7880) & IPC 0x20a4 (0x8d9a36) -> AP 0x3521660 (convert_breathing_correction_lens_type_notify) -> AP 属性 0x1c74 (breathing_correction_lens_type) -> PRM_HAITA_breathing_correction_lens_type_lens_information 禁用 setting_lens_comp_breathing (0x059c)。
- **静态与动态验证证据**：
  静态核验：纠正了仅看邻近字符串易产生的误判，通过指令追踪确认 0x3e5b50 字符串属于 0x3e5ae0 (Breathing)，而 0x3e5b74/0x3e61c0 为 Camcurve；完整核验 0x1389e0 双条件 AND 逻辑、0x407a14(0x09/0x0d)、0xa98e84、0x8d9a36 与 AP 0x3521660。
  动态验证状态：已完成端到端条件仿真；未进行真机实镜测试。
- **限制的技术原因**：关键结论：第三方镜头无呼吸补偿并非“仅因缺少标定数据”（类别 3）。固件在 0x407a14(0x0d/0x09) 与 0xa99352(P[0x162]) 层面主动拒绝下载和使用任何第三方镜头的呼吸补偿数据（主类 1）；对未内置标定表的第三方镜头则叠加类别 3。
- **是否存在改善空间**：若机身开放 DividedInfo 0x09/0x0d 通道并提供标准标定表规范，支持固件升级的第三方镜头（如 Sigma/Tamron USB/底座可刷写镜头）即可自行烧录光学呼吸标定数据供机身实时读取。
- **潜在稳定性风险**：呼吸补偿依赖对焦位置到放大倍率的高精度映射表，若标定表缺失或与实际光学设计不符，会导致视频对焦拉焦时画面错误拉伸或边缘跳变。
- **证据可信度**：极高（CP+AP 全链路原始指令验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `DividedInfoBreathing_init_0xa928f6` | `cpapp-b.bin` | `0xa928f6` | `0x98a8f6` | 56 B | `1d55903cee64794b` | `d0b502af04460020a0612081e0606060...` |
  | `Breathing_support_eval_0x1389e0` | `cpapp-b.bin` | `0x1389e0` | `0x309e0` | 80 B | `2f078fe01a9089b0` | `aff25afc1ef1f1dc1ff124dc28b91ef1...` |
  | `Breathing_P162_bit1_0xa98e84` | `cpapp-b.bin` | `0xa98e84` | `0x990e84` | 36 B | `cb9f0df387072c8c` | `80b56f4643f6dc40c0f2a010006880b1...` |
  | `CP_IPC_0x20a4_breathing_0x8d9a36` | `cpapp-b.bin` | `0x8d9a36` | `0x7d1a36` | 50 B | `c73ca78976f6256f` | `406b002ad0f8f00208d149f21062c0f2...` |
  | `AP_convert_breathing_notify_0x3521660` | `appFw.so` | `0x3521660` | `0x3521660` | 96 B | `0ebe3718949a8d67` | `001c00531f04007100060054a0050034...` |

### F-08: 高速连拍辅助链路与光圈/马达高速驱动门控（高速光圈、驱动力表、驱动频率、高频位置回报、cmd 0x49）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制；次分类：类别 4（物理硬件限制）
- **受影响功能**：AF 优先高速光圈驱动（AP 0x1639 lens_iris_drive_high_speed_mode_support）、光圈驱动力数据（DividedInfoIrisDrivabilityData）、高帧率镜头驱动频率协商（LENS_DRIVE_FREQUENCY_A cmd 0x5f）、高频镜头位置回报周期（Send Pos Cycle cmd 0x41）、增强对焦/光圈驱动命令（cmd 0x49）
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头；其中高速光圈驱动兜底白名单仅限 13 支索尼原厂镜头，高速 PosCycle=1 白名单仅限 6 支索尼原厂镜头
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; appFw.so SHA256: 2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
- **所属二进制模块**：`cpapp-b.bin + appFw.so`
- **函数地址与文件偏移**：`CP 0xa91d3c (raw 0x989d3c, 0x1639); CP 0xa8437e/0xa8440a (raw 0x97c37e/0x97c40a, IrisDrivability); CP 0x404a6c/0xa8dd8e (raw 0x2fca6c/0x985d8e, cmd 0x5f); CP 0x3eae54/0xa5f664 (raw 0x2e2e54/0x957664, cmd 0x41); CP 0xa5bd24 (raw 0x953d24, cmd 0x49); AP 0x2dd1f04 (pid 0x1639)`
- **原始判断逻辑**：
  五条与高速连拍/AF-C 追焦响应直接相关的驱动链路在 Z==1 时全部被软件封禁或降级：
  1) 高速光圈驱动 0xa91d3c -> AP 0x1639：路径 1 检查 (P[0x15c] bit 7 && P[0x15f] bit 7)——被 0xa99352 清零；路径 2 为 13 支索尼原厂镜头硬编码白名单 {0x8024, 0x8050, 0x8052, 0x8053, 0x8054, 0x805a, 0x805b, 0x8137..0x813c} -> 第三方镜头恒输出 1 (NOT_SUPPORT)！（对比：0x163a 静音光圈驱动读取 P[0x4d]>>4，未被 Z=1 屏蔽。）
  2) DividedInfoIrisDrivabilityData (0x11070d4)：被 0x407a60 (type 0x0b/0x0e)、z_mask (cmd 0x51..0x53 @ 0xa8437e) 和 0xa99352 (P[0x162] & 0x38 @ 0xa8440a) 三重封禁。
  3) LENS_DRIVE_FREQUENCY_A (cmd 0x5f @ 0x404a6c & 0xa8dd8e)：被 z_mask (cmd 0x5f=0) 与 0xa99352 (P[0x176..0x177] 最大频率字段清零) 双重封禁。
  4) 高频镜头位置回报 Send Pos Cycle (cmd 0x41 @ 0x3eae54)：被 z_mask (cmd 0x41=0) 与 0xa99352 (P[0x162] bit 1 清零) 阻断，且 0xa5f664 仅给 6 支索尼镜头 {0x8130..0x8133, 0x8034, 0x803e} 分配 cycle=1（其余为 2）。
  5) 增强驱动命令 cmd 0x49 (0xa5bd24)：因 z_mask 将 cmd 0x49 置 0，在 0xa5bd7c 强制降级回旧版 cmd 0x3c。
  关于“15fps 连拍封顶”核查：在 ILCE-7CM2 2.01 的 appFw.so（含 0x276c setting_drive_mode_limit_cont_shooting_hi_plus）与 cpapp-b.bin 中均未发现任何针对第三方镜头的显式 15fps 常量封顶（仅存 S&Q 15fps 与 Spot Boost 提示串）——A7C II 机身物理最高连拍上限为 10fps（类别 4），故不存在 15fps 硬限速，但第三方镜头在连拍追焦与收缩光圈连拍期间会因上述 5 条驱动/光圈链路降级而影响实际连拍 AF/光圈跟手性。
- **上下游调用关系**：
  0xa91d3c -> 0xa97bea (0x2044 L+0x8c) -> AP 0x3520d4c (ev+0x70) -> AP 0x2dd1f04 写入 0x1639 (lens_iris_drive_high_speed_mode_support) -> AP HAITA 与 Caution 提示 (CAUTION_ID_FACTOR_LENS_IRIS_DRIVE_HIGH_SPEED_NOT_SUPPORT_MSG)。
  CP 驱动控制环：0xa932b0 (IrisDrivability)、0x404a6c/0xa9049e (cmd 0x5f)、0x3eae54 (cmd 0x41)、0xa5bd24 (cmd 0x49 -> 0x3c)。
- **静态与动态验证证据**：
  静态核验：5 条驱动链路的 CP 指令、13 支与 6 支索尼白名单、AP 0x2dd1f04 (0x1639) 与全局 15fps/Hi+ 字符串及 HAITA 规则普查全部核验完成。
  动态验证状态：已完成全部门控函数与白名单仿真；未进行真机实拍连拍速率基准测试。
- **限制的技术原因**：A7C II 机身物理上限为 10fps（不会像 A1/A9 那样触发 15fps 显式限速），但索尼固件仍通过 Z-Flag 与白名单在 CP 底层封禁了第三方镜头的高速光圈驱动、驱动力表、驱动频率协商与高频位置回报，构成连拍/AF-C 性能层面的软件差异化处理。
- **是否存在改善空间**：cmd 0x41/0x49/0x5f 与高速光圈支持位在协议层本就是由镜头主动上报能力与最大频率值（P[0x176..0x177]），理论上可通过标准能力协商按镜头实测性能分级启用。
- **潜在稳定性风险**：超出第三方镜头步进/线性马达或光圈执行器机械极限的驱动频率可能引发丢步、失焦、光圈卡滞或曝光闪烁。
- **证据可信度**：极高（5 条 CP 链路 + AP 0x1639 均已完成原始指令核验；无 15fps 硬限速为对全镜像普查结论）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `iris_high_speed_gate_0xa91d3c` | `cpapp-b.bin` | `0xa91d3c` | `0x989d3c` | 108 B | `a0dff810db4496da` | `d0b502af43f6dc44c0f2a014206810b3...` |
  | `IrisDrivability_cmd51_53_0xa8437e` | `cpapp-b.bin` | `0xa8437e` | `0x97c37e` | 64 B | `466a961d557308c3` | `80b56f4603f0e6fd01283dd151200cf0...` |
  | `IrisDrivability_P162_0xa8440a` | `cpapp-b.bin` | `0xa8440a` | `0x97c40a` | 36 B | `d35a0b2a5e051cca` | `43f6dc40c0f2a010006830b190f86201...` |
  | `LENS_DRIVE_FREQUENCY_A_0x404a6c` | `cpapp-b.bin` | `0x404a6c` | `0x2fca6c` | 84 B | `e1f0c0583571a073` | `f0b503af4df804bd89f286f144898bf2...` |
  | `LENS_DRIVE_FREQ_P176_0xa8dd8e` | `cpapp-b.bin` | `0xa8dd8e` | `0x985d8e` | 68 B | `52d7b019ddfa2ee7` | `f0b503af2de9000f43f61c220020c0f2...` |
  | `Send_Pos_Cycle_cmd41_0x3eae54` | `cpapp-b.bin` | `0x3eae54` | `0x2e2e54` | 168 B | `b9057069fcb48bb0` | `f0b503af4df804bd82b015460e460446...` |
  | `PosCycle_Sony_6lens_whitelist_0xa5f664` | `cpapp-b.bin` | `0xa5f664` | `0x957664` | 62 B | `5fa62ce07d1abf70` | `0422027043f6dc40c0f2a010006898b1...` |
  | `Drive_cmd49_downgrade_cmd3c_0xa5bd24` | `cpapp-b.bin` | `0xa5bd24` | `0x953d24` | 100 B | `c01490d38f32fffd` | `f0b503af4df804bd04460e4615466068...` |
  | `AP_0x2044_iris_high_speed_0x1639` | `appFw.so` | `0x2dd1f04` | `0x2dd1f04` | 96 B | `88c832dd12dce794` | `937240b90c1a93d28e1a93d2a2030c8b...` |

### F-09: 高精度 19 点镜头畸变校正（0xa9835e，37 处调用方）被 Z=1 屏蔽并降级为旧版 16 点格式

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：镜头畸变校正精度与 RAW ARW 畸变参数标签格式（TC:DIST / WriteRawAppliTagValue 0x7981/0x7983：19 点高精度 0x13 曲线被禁用，强制降级至旧版 16 点/11 点 0x10/0x0b 格式）
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头；兜底白名单 0xab7898 仅含 8 支索尼原厂镜头 {0x8021, 0x8025, 0x8031, 0x8035, 0x803f, 0x8055, 0x805c, 0x8062}
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`Gate 0xa9835e (raw 0x99035e, 37 callers); Sony 8-lens fallback 0xab7898 (raw 0x9af898); Format selector 0xb3b5a2 (raw 0xa335a2); VSync sub-packet 0x13 gate 0x41e9d2 (raw 0x3169d2)`
- **原始判断逻辑**：
  1) 0xa9835e() 检查挂载状态后拼接 32-bit 字 LE32(P[0x15a..0x15d]) 并测试最高位 bit 31（即 P[0x15d] bit 7）。若为 1 则返回 1；否则调用 0xab7898() 检查 8 支索尼原厂镜头位掩码白名单（0x8021 + mask 0x40110011 -> 0x8021/0x8025/0x8031/0x8035/0x803f；0x8055 + mask 0x2081 -> 0x8055/0x805c/0x8062）。
  2) 当 Z==1 时，0xa99352 将 P[0x15b] bit 7、P[0x15d] bit 7 及 P[0x161] bits 4:3 (0xa983b6) 全部清零，同时 0xa9951c 清洗 VSync 子包 0x13/0x44，导致 0xa9835e() 对第三方镜头恒返回 0。
  3) 在畸变计算与 RAW 标签写入路径 0x507aca -> 0xb3b4ba -> 0xb3b5a2：0xa9835e()==1 时采用 19 点高精度曲线（r4=0x13, r0=0x13, 0xa9d0e8 循环拷贝 19 个 u16 至 [0x1a043e4+0x3e]）；0xa9835e()==0 时写入 0xffff 并降级为旧版 16 点/11 点曲线（r4=0x10, r0=0x0b）。
  注：基础畸变校正开关 AP 0x1638 (select_distortion_support=2) 与暗角自动低档 AP 0x22c1 (select_shading_auto_low_support，P[0x52] bit 2) 未被 Z=1 封禁，第三方镜头仍可使用旧版 16 点畸变、色差与暗角校正。
- **上下游调用关系**：
  cmd 0x3d -> 0xa99352 清零 P[0x15b/15d/161] -> 0xa9835e (37 处调用方：0x41ea3a/0x41eb80/0x4223b4/0xa983ba/0xa9d0c6..0xa9f756/0xab780e..0xab812a/0xb3b5a2/0xb3b79e/0xb3ba06) -> 0x507aca (TC:DIST:Warning:WriteRawAppliTagValue1/2, RAW Tag 0x7981/0x7983) 与 0xa9d0c6 (19-element distortion table)。
- **静态与动态验证证据**：
  静态核验：0xa9835e、0xab7898 位掩码解码、0x41e9d2、0xb3b5a2 (0x13 vs 0x10/0x0b)、0xa9d0c6 (19 项循环) 及 0x507a90..0x507b84 (TC:DIST + Tag 0x7981/0x7983) 全部指令级验证完成，与 ExifTool 已知 Sony ARW 16 参数 vs 19 参数畸变格式完全吻合。
  动态验证状态：Python 精确仿真已覆盖全部 8 支原厂白名单与第三方 ID；未执行真机 ARW 导出比对。
- **限制的技术原因**：固件虽保留了第三方镜头的基础光学三项校正（暗角/色差/旧版 16 点畸变），但通过 Z-Flag 清除 P[0x15d] bit 7 与 VSync 子包 0x13 剥夺了第三方镜头使用新版 19 点高阶畸变曲线的权限。
- **是否存在改善空间**：19 点畸变参数是纯静态/实时数学多项式系数，若按数据包格式校验而非按 Z-Flag 剥离，支持新版畸变协议的第三方广角/大变焦镜头可获得更精确的机内及 RAW 畸变校正。
- **潜在稳定性风险**：若第三方镜头误报 P[0x15d] bit 7 而未发送合法 19 点子包 0x13，会导致畸变曲线全 0 或异常变形（但在 0x41e9f0 中本身已有子包存在性校验 cbz r0）。
- **证据可信度**：极高（37 处调用方与 0x507b58 TC:DIST / 0x7981-0x7983 标签指令级交叉核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `Distortion_19pt_gate_0xa9835e` | `cpapp-b.bin` | `0xa9835e` | `0x99035e` | 88 B | `baee31b84a63ce40` | `80b56f4647f27810c0f2101000680128...` |
  | `Distortion_19pt_Sony_8lens_0xab7898` | `cpapp-b.bin` | `0xab7898` | `0x9af898` | 70 B | `8fb8c551989f175d` | `4bf2a860c0f27110018848f22100081a...` |
  | `Distortion_19_vs_16_selector_0xb3b5a2` | `cpapp-b.bin` | `0xb3b5a2` | `0xa335a2` | 64 B | `af29833addea0dc4` | `5cf7dcfe012807d15cf704ff8bf85000...` |
  | `AP_0x2044_distortion_0x1638` | `appFw.so` | `0x2dd1e30` | `0x2dd1e30` | 96 B | `271b644158c7f36e` | `976e40b91e1a93d2a51a93d2a2031e8b...` |

### F-10: 镜头操控交互能力位剥离（AF/MF 开关状态 0x0335、变焦环旋转方向 0x0127、扩展拨杆遥测 Mount_GetLensSwitchInfo）

- **限制分类（Phase 4）**：类别 1 — 品牌或型号相关的软件准入限制
- **受影响功能**：AP 属性 0x0335 (afmf_sw_support)、AP 属性 0x0127 (lens_ring_zoom_direction_support，变焦环方向反转设置) 以及 CP 镜头扩展物理拨杆信息 Mount_GetLensSwitchInfo
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头；其中 Mount_GetLensSwitchInfo 兜底白名单仅含 4 支索尼原厂镜头 {0x8022, 0x8031, 0x8034, 0x8057}
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; appFw.so SHA256: 2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
- **所属二进制模块**：`cpapp-b.bin + appFw.so`
- **函数地址与文件偏移**：`CP 0xa97b4e..0xa97be4 (raw 0x98fb4e, 0x2044 位提取); CP 0x40ca20 (raw 0x304a20, Mount_GetLensSwitchInfo); CP 0xa975c4 (raw 0x98f5c4); AP 0x2dd12d8 (pid 0x0335); AP 0x2dd1618 (pid 0x0127)`
- **原始判断逻辑**：
  1) afmf_sw_support (0x0335)：0xa97b58 提取 P[0x51] bit 3 -> r4[0x14] -> 0x2044 L+0x7f -> AP ev+0x2c -> 0x2dd12d8 (pid 0x0335)。因 0xa99082 在 Z==1 时执行 P[0x51] &= 0x56，bit 3 恒被清零。
  2) lens_ring_zoom_direction_support (0x0127)：0xa97bd4 提取 P[0x15c] bit 5 -> r4[0x1d] -> 0x2044 L+0x8a -> AP ev+0x3c -> 0x2dd1618 (pid 0x0127)。因 0xa99352 在 Z==1 时清零 P[0x15c]，恒输出 1 (NOT_SUPPORT)。
  3) Mount_GetLensSwitchInfo (0x40ca20 & 0xa975d4)：检查 P[0x16b] bit 3（被 0xa99352 清零）或索尼 4 镜头白名单 {0x8022, 0x8031, 0x8034, 0x8057}，未命中时将扩展拨杆槽位 [r4+2] 强制填为 0xfe (不支持)/0。
  注：DMF 开关（0x0129）、防抖开关（0x0128）、OSS 模式开关（0x012a）与镜头功能环（0x0132）等基础位读取 P[0x5f]/未清零区，保留给第三方镜头。
- **上下游调用关系**：
  0xa99082 / 0xa99352 -> 0xa97b4e..0xa97be4 (0x2044) -> AP 0x3520560/0x3520810 -> AP 0x2dd12d8 (0x0335) & 0x2dd1618 (0x0127)。
  0xa99352 -> P[0x16b] bit 3 = 0 -> 0x40ca96 (Mount_GetLensSwitchInfo) & 0xa975d4。
- **静态与动态验证证据**：
  静态核验：通过 appFw.so 0x502ba98+0x5063468 属性名表精确确认 0x0335=afmf_sw_support、0x0127=lens_ring_zoom_direction_support，并交叉核验全部 CP 提取指令与掩码。
  动态验证状态：位级仿真已覆盖全部 31 项 0x2044 属性的 Z=0 vs Z=1 差异矩阵。
- **限制的技术原因**：纯 Z-Flag 掩码剥离导致的操控交互功能缺失，与镜头物理硬件无关。
- **是否存在改善空间**：属于典型的低风险软件交互开关，在协议层放行即可恢复菜单自定义支持。
- **潜在稳定性风险**：风险极低，仅涉及 UI 开关映射与按键/环方向状态同步。
- **证据可信度**：极高（CP+AP 双向属性表与指令全链路验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `IPC_0x2044_bit_extractor_0xa97b4e` | `cpapp-b.bin` | `0xa97b4e` | `0x98fb4e` | 156 B | `8e463eaff4be230f` | `12f8513fc3f3800363741378c3f3c003...` |
  | `Mount_GetLensSwitchInfo_0x40ca20` | `cpapp-b.bin` | `0x40ca20` | `0x304a20` | 136 B | `258f37c59b9e596f` | `400222701b781b0701d4fe2302e00379...` |
  | `LensSwitch_Sony_4lens_0xa975c4` | `cpapp-b.bin` | `0xa975c4` | `0x98f5c4` | 64 B | `5556f38bf847596f` | `c0f2040633420cd148f25706b44508d0...` |
  | `AP_0x2044_afmf_sw_support_0x335` | `appFw.so` | `0x2dd12d8` | `0x2dd12d8` | 96 B | `ed07152f032548e7` | `972e40b9021a93d2861a93d2a203028b...` |
  | `AP_0x2044_zoom_ring_dir_0x127` | `appFw.so` | `0x2dd1618` | `0x2dd1618` | 96 B | `84256b93707f01d7` | `973e40b9021a93d2861a93d2a203028b...` |

### F-11: 核心 PDAF / AF-C / WorldFastest / Scanless 对焦未设品牌封禁，但高阶辅助数据（ZPD 标定表、Eclipse v2、Camcurve、FnoCorrect）缺失或被封

- **限制分类（Phase 4）**：类别 3 — 缺少镜头校正或标定数据；次分类：类别 1（品牌或型号相关的软件准入限制）
- **受影响功能**：焦平面相位检测对焦（PDAF / AF-C）与单镜光学标定（Camera::ZPD::MemUnitFixed、lensfile.bin、DividedInfoEclipseCom v2、DividedInfoCamcurveData、DividedInfoFnoCorrectAbility）
- **涉及镜头**：所有第三方 E-mount 镜头（核心 PDAF 准入与原厂一致，但 ZPD 静态表与 Camcurve 内置表仅收录索尼原厂 VX 型号，且 v2 分片数据被 Z=1 封禁）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; lensfile.bin SHA256: 49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824`
- **所属二进制模块**：`cpapp-b.bin + lensfile.bin`
- **函数地址与文件偏移**：`CP 0xa979c6..0xa979e0 (核心 PDAF 准入); CP 0x5164d8 (raw 0x40e4d8, ZPD 3 张原厂表 0xe8e464/0xe8e970/0xe8f1ac); CP 0xb52518 (raw 0xa4a518, mode 2 回退); CP 0x3e61c0 (raw 0x2de1c0, 10 支索尼内置 Camcurve); CP 0x407da8 (Eclipse v2); CP 0xa9308c (FnoCorrect); CP 0x3c3d46 (WorldFastest); CP 0xa602a0 (Scanless)`
- **原始判断逻辑**：
  1) 核心 PDAF / AF-C 无品牌封禁：0xa979c6 对所有原生 E-mount 镜头（K==4）统一设置 LensAFSupported/PhaseAFSupported/LensFocalPlanePhaseDetectionAFSupport 为支持，不检查 Z-Flag；WorldFastest (0x3c3d46) 与 Scanless AF (0xa602a0) 亦仅排除若干老旧索尼/中心对焦镜头（如 0x8019/0x8051），未拦截第三方 ID。
  2) 缺失原厂静态 ZPD 标定数据（主类 3）：0x5164d8 在 3 张索尼原厂表（0xe8e464 18 项 E-mount + 0xe8e970 31 项 A-mount + 0xe8f1ac 41 项组合/增距镜，共 90 项；对应 lensfile.bin 中 57 个 VX 标定档案）按 LensModelID 查表。第三方镜头恒返回 NULL，在 0xb52538 回退至 mode 2（依赖镜头上报的 DividedInfoEclipseCom 数据）或返回错误码 6。
  3) 叠加软件封禁（次类 1）：DividedInfoEclipseCom (0x407da8) 的 v2 扩展数据（type 0x0a）被 0x407a60 封禁，被迫回退旧版 type 0x00；DividedInfoCamcurveData (type 0x09/0x10) 与 DividedInfoFnoCorrectAbility (type 0x0c) 均被 0x407a60 封禁，且 Camcurve 内置表 0x3e61c0 仅覆盖 10 支索尼原厂镜头。
- **上下游调用关系**：
  PDAF 主通路：0xa979c6 -> 0x2044 (0x11d/0x11e/0x121/0x167)。
  ZPD 标定通路：Camera::ZPD::MemUnitFixed (0xb52414..0xb525ae) -> 0x5164d8 -> lensfile.bin -> 查表未命中回退 mode 2 (DividedInfoEclipseCom 0x407da8 -> 0x407a14(0x0a) 失败 -> 0x407a14(0x00))。
  凸轮曲线与 F 值校正：0xa92af2 -> 0x407a14(0x09) + 0x3e61c0 兜底；0xa9308c -> 0x407a14(0x0c)。
- **静态与动态验证证据**：
  静态核验：完整提取了 cpapp-b.bin 0x5164d8 的 3 张 VX 映射表（共 90 项）、lensfile.bin 全部 57 个 VX 标定文件、0x3e61c0 全部 10 支索尼内置 Camcurve ID 以及 0x3c3d46/0xa602a0 指令。
  动态验证状态：已完成查表与回退分支仿真；未进行真机 PDAF 精度实测。
- **限制的技术原因**：基础 PDAF/AF-C 本身对第三方镜头开放；边缘与大光圈离焦精度差异源于两方面：一是机身内建 lensfile.bin 标定库客观上不可能预置第三方镜头出瞳/遮挡数据（类别 3），二是 Z-Flag 封禁了镜头动态上报的 Eclipse v2 / Camcurve / FnoCorrect 分片数据（类别 1）。
- **是否存在改善空间**：第三方镜头无法进入原厂静态 lensfile.bin，但若开放 DividedInfo 0x0a/0x09/0x0c 动态通道，第三方镜头可在自身闪存中提供等效的出瞳与凸轮曲线标定数据以弥合边缘 PDAF 与变焦追焦差距。
- **潜在稳定性风险**：错误的 ZPD 出瞳遮挡数据会导致画面边缘相位检测出现系统性跑焦（前移/后移）。
- **证据可信度**：极高（CP 查表指令、lensfile.bin 57 档案及 DividedInfo 分支全量核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `ZPD_VX_lookup_0x5164d8` | `cpapp-b.bin` | `0x5164d8` | `0x40e4d8` | 88 B | `a3611a49bff09e77` | `013803282fd8dfe800f0021120304ef2...` |
  | `ZPD_fallback_mode2_0xb52518` | `cpapp-b.bin` | `0xb52518` | `0xa4a518` | 76 B | `c3127a051ca2d81b` | `a8600bd001200121224620740020a074...` |
  | `Camcurve_Sony_11lens_builtin_0x3e61c0` | `cpapp-b.bin` | `0x3e61c0` | `0x2de1c0` | 128 B | `3c2d28435ca25849` | `018948f23002914217dd48f231028a1a...` |
  | `DividedInfoEclipseCom_v2_0x407da8` | `cpapp-b.bin` | `0x407da8` | `0x2ffda8` | 72 B | `bb2e6886440e763f` | `d0b502af04468cf2eaf6062810d1606a...` |
  | `DividedInfoFnoCorrect_init_0xa9308c` | `cpapp-b.bin` | `0xa9308c` | `0x98b08c` | 56 B | `ec94084f63bb3e1d` | `d0b502af04460020a0612081e0606060...` |
  | `WorldFastest_AF_check_0x3c3d46` | `cpapp-b.bin` | `0x3c3d46` | `0x2bbd46` | 96 B | `5f8250dd64639473` | `f6f12ff6012810d13ff26bf5012802d1...` |
  | `Scanless_AF_check_0xa602a0` | `cpapp-b.bin` | `0xa602a0` | `0x9582a0` | 96 B | `242cb290986d6d9b` | `80b56f4638f011fc0179407941ea0020...` |

### F-12: 视频自动对焦（Video AF / AF 过渡速度）：无直接品牌封禁，受间接子系统降级影响

- **限制分类（Phase 4）**：类别 2 — 镜头能力不足导致的兼容性限制；次分类：类别 1（品牌或型号相关的软件准入限制）
- **受影响功能**：视频自动对焦与 AF 过渡速度控制（CheckSetMovieAfDriveSpeed）
- **涉及镜头**：所有第三方 E-mount 镜头（视频 AF 准入本身开放，但间接丧失凸轮曲线、驱动频率协商与呼吸补偿）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`CheckSetMovieAfDriveSpeed 0x362cd0 (raw 0x25acd0)`
- **原始判断逻辑**：
  0x362cd0 参数检查仅校验模式与速度档位范围，不读取 Z-Flag、不检查 LensModelID，视频 AF 功能本身无品牌白名单或默认拒绝路径。但视频拍摄中依赖的平滑变焦追焦凸轮曲线（DividedInfoCamcurveData，F-03/F-11）、高速驱动频率协商（cmd 0x5f，F-08）及呼吸效应补偿（F-07）均因 Z=1 被屏蔽；同时若第三方镜头采用旧式步进/DC 马达（cmd 0x08 能力位声明低驱动能力），则触发类别 2 能力兼容降级。
- **上下游调用关系**：
  AP 视频 AF 设置 -> CP 0x362cd0 (CheckSetMovieAfDriveSpeed) -> CP 对焦控制环（间接引用 Camcurve 0xa573ca、LENS_DRIVE_FREQUENCY_A 0x404a6c、Breathing 0xa5694e）。
- **静态与动态验证证据**：
  静态核验：已反汇编核验 0x362cd0 及视频 AF 相关 AP HAITA 规则，确认无直接 LensModelID/Z-Flag 检查。
  动态验证状态：静态证实无直接品牌门控；未做实拍视频追焦平滑度对比测试。
- **限制的技术原因**：视频 AF 开关及速度控制本身对第三方开放；实际视频体验差异来自镜头马达硬件能力差异（类别 2）叠加 Z-Flag 间接禁用的三项视频辅助子系统（类别 1）。
- **是否存在改善空间**：放开 F-03/F-07/F-08 相关的辅助数据与频率协商后，具备高速线性马达的第三方镜头视频跟焦与防呼吸表现可接近原厂。
- **潜在稳定性风险**：无新增风险；需依赖镜头马达实际响应带宽。
- **证据可信度**：高（0x362cd0 指令级确认无品牌检查，间接链路均已指令核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `CheckSetMovieAfDriveSpeed_0x362cd0` | `cpapp-b.bin` | `0x362cd0` | `0x25acd0` | 64 B | `bf268365327220af` | `f0b503af4df804bd0e46044678f16cf2...` |

### F-13: A-mount 经典转接镜头静态光学修正库（OldAmtCL.bin）仅含 32 支 Minolta/Sony A 卡口镜头

- **限制分类（Phase 4）**：类别 3 — 缺少镜头校正或标定数据
- **受影响功能**：LA-EA 转接环挂载老式无内置校正数据的 A-mount 镜头时的静态暗角/色差/畸变校正
- **涉及镜头**：通过 LA-EA 转接环使用的旧式第三方 A-mount 镜头（原生 E-mount 第三方镜头不使用 OldAmtCL.bin，而是通过 LIF 动态上报校正参数）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); OldAmtCL.bin SHA256: 40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e`
- **所属二进制模块**：`cp/OldAmtCL.bin (161,766 B)`
- **函数地址与文件偏移**：`OldAmtCL.bin file offset 0x0000..0x0107 (32-entry header, magic 0x4949 "II")`
- **原始判断逻辑**：
  OldAmtCL.bin 头部为 "II" + 版本 0x0100 + 条目数 0x0020 (32) + 标志 0x0080，随后 32 项 8 字节目录（u16 A-mount LensID, u16 0x000f, u32 数据偏移），收录 0x001c..0x0046 及 0x63e3/0x64bf 等 32 支老式 Minolta/Sony A 卡口镜头静态校正表，不包含第三方 A-mount 镜头。对比：原生 E-mount 镜头由镜头通过 LIF 实时发送光学三项数据至 job_Mount_YC_SetAberrationDataInfo (0x4047cc)，暗角低档（0x22c1）与基础畸变（0x1638）对第三方 E-mount 镜头开放（仅 19 点高精度畸变被 F-09 封禁）。
- **上下游调用关系**：
  LA-EA 转接老式 A 卡口镜头 -> 机身加载 OldAmtCL.bin 按 A-mount ID 查表；原生 E-mount 镜头 -> LIF -> 0x4047cc (job_Mount_YC_SetAberrationDataInfo) -> 0xa8fa0e。
- **静态与动态验证证据**：
  静态核验：已解析 OldAmtCL.bin 全部 32 条目录项及 SHA256，并交叉核验原生 E-mount 0x1638/0x22c1 属性未被 Z=1 屏蔽。
  动态验证状态：测试集直接解析并断言 OldAmtCL.bin 32 条目录结构。
- **限制的技术原因**：早期 Minolta/Sony A-mount 镜头内部无闪存存储光学修正参数，机身只能内建有限的原厂静态库；此属客观数据缺失（类别 3），非针对第三方 E-mount 的软件封锁。
- **是否存在改善空间**：对第三方 A-mount 老镜头一般通过后期 RAW 软件（如 Lightroom/DxO 配置文件）补偿，无需修改机身静态表。
- **潜在稳定性风险**：无稳定性风险。
- **证据可信度**：极高（OldAmtCL.bin 二进制结构 100% 解析验证）

### F-14: 索尼原厂 E-mount 增距镜（SEL14TC / SEL20TC）配对限制

- **限制分类（Phase 4）**：类别 4 — 物理硬件限制；次分类：类别 3（缺少镜头校正或标定数据）
- **受影响功能**：使用索尼原厂 SEL14TC / SEL20TC 增距镜进行光学增距与组合 ZPD/光学校正
- **涉及镜头**：所有第三方 E-mount 长焦镜头（Sigma/Tamron 等无法物理安装或通信配对索尼 SEL14TC/SEL20TC）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; lensfile.bin SHA256: 49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824`
- **所属二进制模块**：`cpapp-b.bin + lensfile.bin`
- **函数地址与文件偏移**：`CP 0xe8f1ac (raw 0xd871ac, ZPD 表 3 含 0x8144xxxx / 0x81c3xxxx 增距组合条目); lensfile.bin VX89058924 等组合档案; CP 0x35d38c (CheckSetETelecon 机身电子增距无品牌限制)`
- **原始判断逻辑**：
  1) 物理硬件限制（主类 4）：SEL14TC/SEL20TC 前组突出镜片要求配套长焦镜头尾部留有专用凹槽机械空间，绝大多数第三方 E-mount 镜头物理不可安装。
  2) 组合标定与通信协议限制（次类 3 + 类别 5）：cpapp-b.bin 0xe8f1ac 与 lensfile.bin 为“原厂特定长焦 + 原厂增距镜”硬编码组合 ID（如 0x8144xxxx/0x81c3xxxx、VX89058924 等）提供联合 ZPD 标定；且增距镜自身通过专用 LIF 透传/合并协议重写组合 LensModelID 与焦距/光圈。
  注：机身机内数字电子增距 CheckSetETelecon (0x35d38c) 经核验不含品牌限制。
- **上下游调用关系**：
  索尼长焦 + SEL14TC/20TC 组合 LensModelID -> 0x5164d8 查找 0xe8f1ac -> 加载 lensfile.bin 组合 VX 档案。
- **静态与动态验证证据**：
  静态核验：已从 0xe8f1ac 提取全部组合 ID 条目，从 lensfile.bin 提取全部组合 VX 名称，并核验 0x35d38c 无品牌检查。
  动态验证状态：静态表与结构已纳入自动化测试集。
- **限制的技术原因**：光学机械后组突出结构（物理限制）+ 组合镜头专用透传通信协议（协议限制）+ 静态组合标定数据缺失（标定缺失）共同决定，而非单靠机身软件开关即可解除。
- **是否存在改善空间**：受物理后组空间与增距镜自身固件限制，机身侧无单独软件改善空间。
- **潜在稳定性风险**：强行机械转接会导致镜片碰撞损毁。
- **证据可信度**：极高（0xe8f1ac 与 lensfile.bin 组合条目直接验证）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `ZPD_VX_lookup_0x5164d8` | `cpapp-b.bin` | `0x5164d8` | `0x40e4d8` | 88 B | `a3611a49bff09e77` | `013803282fd8dfe800f0021120304ef2...` |

### F-15: 镜头固件版本判断、libInfraLensCommunicator.so 与原厂单镜怪癖兜底表（无第三方版本封锁）

- **限制分类（Phase 4）**：类别 2 — 镜头能力不足导致的兼容性限制
- **受影响功能**：镜头固件版本号读取（AP 0x1387 lens_version）、AP 通信代理 libInfraLensCommunicator.so、以及若干原厂旧镜硬件怪癖兼容分支
- **涉及镜头**：所有 E-mount 镜头（确认不存在基于镜头固件版本号的第三方一刀切封锁；14 支原厂旧镜 0xef2bac、3 支原厂老镜 0x404e88 等均为原厂单镜硬件怪癖兼容表）
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; libInfraLensCommunicator.so SHA256: e61bf145f050dd037802871395c38d1c0471518130d5bcd2f621268da8c8f6ab`
- **所属二进制模块**：`cpapp-b.bin + libInfraLensCommunicator.so`
- **函数地址与文件偏移**：`CP 0x3e3ca2 / 0xa9173a (P[0x27..0x28] 镜头版本读取); CP 0xa603ae + 0xef2bac (raw 0xdeabac, 14 支原厂镜头表); CP 0x404e88 (raw 0x2fce88, 3 支原厂镜头 0x8036/37/38); libInfraLensCommunicator.so (14,544 B)`
- **原始判断逻辑**：
  1) 镜头固件版本 P[0x27..0x28] 经 0x3e3ca2/0xa91748 透传至 EXIF、日志及 AP 0x1387 (lens_version)，静态普查未发现任何“第三方镜头版本号 < X 则拒绝/降级”分支。
  2) libInfraLensCommunicator.so 仅包含 20 个薄封装 OSAL IPC 导出符号（GetMountedLensInfo、GetSuopportedCommandIds、ReadBackup 等），无任何品牌/型号过滤逻辑。
  3) cpapp-b.bin 中存在多张原厂单镜硬编码表（如 0xef2bac 14 支原厂旧镜驱动参数、0x404e88 对 0x8036/0x8037/0x8038 在特定模式下屏蔽 cmd 0x41..0x49、0xa60386 单检 0x8035、0xa576b8 兜底 0x8135/0x8136/0x803d 等），经指令逐一核验均属于原厂已售旧镜的固件/硬件缺陷补丁（类别 2），不应与 Z-Flag 品牌封锁混淆。
- **上下游调用关系**：
  LIF cmd 0x07 P[0x27..0x28] -> CP 0xa91748 -> IPC 0x2044 -> AP 0x1387 (lens_version)；AP 固件升级/信息读取 -> libInfraLensCommunicator.so -> OSAL IPC -> CP。
- **静态与动态验证证据**：
  静态核验：已导出 libInfraLensCommunicator.so 全部符号、解析 0xef2bac 全部 14 项记录、反汇编 0x404e88 全部指令及 P[0x27..0x28] 全镜像读者。
  动态验证状态：已纳入自动化测试集校验 0xef2bac 与 0x404e88 精确内容。
- **限制的技术原因**：区分“品牌级准入封锁”（F-01..F-10）与“原厂老旧型号硬件/固件缺陷补丁”（F-15）是精准逆向的关键，避免把原厂历史兼容性补丁误判为对第三方镜头的歧视。
- **是否存在改善空间**：无需改善（属正常历史硬件兼容逻辑）。
- **潜在稳定性风险**：若误删原厂旧镜兼容补丁，会导致对应索尼早期镜头出现对焦/通信异常。
- **证据可信度**：极高（全表与符号指令级核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `Sony_3lens_quirk_0x404e88` | `cpapp-b.bin` | `0x404e88` | `0x2fce88` | 96 B | `bdda41665928c0b7` | `4af2b1700021c0f2b110017043f6dc41...` |

### F-16: E-mount 基础 LIF 协议边界与未公开 v2 扩展通信协议（cmd 0x5a 协商、DividedInfo 载荷格式、实时同步断言）

- **限制分类（Phase 4）**：类别 5 — 镜头通信协议限制；次分类：类别 1（品牌或型号相关的软件准入限制）
- **受影响功能**：E-mount LIF v2 双向能力协商（cmd 0x5a）、DividedInfo types 0x08..0x10 严格二进制载荷格式、高频同步帧协议（cmd 0x41/0x5b/0x5c/0x5f）与增距镜透传协议
- **涉及镜头**：所有仅实现基础 E-mount 公开规范（cmd 0x01..0x40）或逆向子集、未获索尼未公开 v2 LIF 协议与 DividedInfo 载荷格式规范授权的第三方镜头
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
- **所属二进制模块**：`cpapp-b.bin`
- **函数地址与文件偏移**：`cmd 0x5a negotiation 0xa95bde (raw 0x98dbde, 8 call sites); DividedInfo parsers 0x407b68/0x407bfc/0x407da8/0xa93060/0xa93260/0xa93476; PosCycle assertion 0xf880c5`
- **原始判断逻辑**：
  除 Z-Flag 软件拦截外，CP 固件在协议层存在清晰的新旧规范断层：
  1) 0x404e68 z_mask 恰好在 cmd 0x40 处截断（仅放行 0x01..0x40 与 0x4b/0x4c），对应索尼早期公开的基础 E-mount 协议与后续私有扩展协议（0x41..0x63）的分界。
  2) 现代特性（cmd 0x5a 32 字节双向能力协商、cmd 0x5b/0x5c 偏移周期、cmd 0x5f 驱动频率、DividedInfo 0x08..0x10 分片数据结构）均采用未公开的严格帧格式与状态机校验（如 LIF: datasize is over、MakeDividedInfoCmdError、PosCycleSendError DividedPosNum < SendComNum），且 VSync 周期存在严格时序约束。
  3) 因此，即便不考虑 Z-Flag，任何未完整实现上述私有线协议（wire protocol）的第三方镜头也客观受限于镜头通信协议差异。
- **上下游调用关系**：
  CP 初始化 cmd 0x5a (0xa95bde) / VSync 周期分片下载 (cmd 0x3a/0x3b) / 实时控制命令 (0x41/0x49/0x5b/0x5f) <-> 镜头 MCU LIF 协议栈。
- **静态与动态验证证据**：
  静态核验：已验证 cmd 0x5a 8 处调用点、6 个 DividedInfo 状态机与尺寸/命令校验断言字符串，以及 z_mask 在 0x40 处的精确截断边界。
  动态验证状态：协议边界已在测试集中通过掩码与命令集覆盖校验；未对第三方实镜执行物理总线抓包。
- **限制的技术原因**：索尼仅向第三方开放/被业界逆向稳定掌握的是基础 E-mount LIF 命令子集（0x01..0x40），而后续演进的 v2 协商与高阶 DividedInfo/协同同步协议未纳入基础开放规范，形成软件准入（类别 1）与协议规范封闭（类别 5）的双重耦合。
- **是否存在改善空间**：需由卡口主导方发布标准化的 LIF v2 扩展规范与合规认证测试套件，方可消除协议层不确定性。
- **潜在稳定性风险**：非规范实现的私有扩展帧容易触发 CP 断言错误或通信重试超时，进而导致镜头掉线（F--）或机身重启。
- **证据可信度**：高（协议截断边界、cmd 0x5a 与 DividedInfo 严格状态机校验均已静态核验）
- **已核验机器码 / 数据窗口（直接读取自未修改 2.01 固件）**：

  | 窗口标识 | 模块 | VA | 文件偏移 | 长度 | 窗口 SHA256（前 16 位） | 首部原始字节（Hex） |
  |---|---|---|---|---:|---|---|
  | `LIF_cmd_z_mask_0x404e68` | `cpapp-b.bin` | `0x404e68` | `0x2fce68` | 13 B | `5b772f660d423916` | `ffffffffffffffff000c000000` |
  | `DividedInfo_z_mask_0x407a60` | `cpapp-b.bin` | `0x407a60` | `0x2ffa60` | 32 B | `01d0fabd251fcbbe` | `01000000000000000000000000000000...` |

### F-17: 尚未取得足够动态证据的疑似限制（动态时序/AF-C 追焦滞后与高帧率机身 15fps 封顶跨机型对照）

- **限制分类（Phase 4）**：类别 6 — 尚未取得足够证据的疑似限制；次分类：类别 5（镜头通信协议限制）
- **受影响功能**：1) 第三方镜头在 A7C II 上实拍 AF-C 连续追焦延迟与光圈连拍降速的量化幅度；2) 运行时通信清洗器（0xa86cea/0xa86e62、0xa92002/0xa92176）对 cmd 0x0a 遥测位图与闭环伺服微调的动态效果；3) 同代高连拍机身（如 A1/A9 III 20–30fps 平台）的 15fps 显式封顶是否在共享 CP 代码库中以机型宏编译裁剪
- **涉及镜头**：所有判定 Z=1 的第三方 E-mount 镜头
- **固件版本及 SHA256**：`ILCE-7CM2 Official 2.01 ALLLANG (BODYDATA.DAT SHA256: eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31); cpapp-b.bin SHA256: f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428; appFw.so SHA256: 2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
- **所属二进制模块**：`cpapp-b.bin (0xa86cea, 0xa86e62, 0xa92002, 0xa92176) + 跨机型对照需求`
- **函数地址与文件偏移**：`CP 0xa86cea (raw 0x97ecea); CP 0xa86e62 (raw 0x97ee62); CP 0xa92002 (raw 0x98a002); CP 0xa92176 (raw 0x98a176)`
- **原始判断逻辑**：
  已静态确认 0xa86cea/0xa86e62/0xa92002/0xa92176 均调用 0xa9902a() 在 Z==1 时跳过或裁剪 cmd 0x0a/运行时遥测位，但由于本阶段未接入真机高速示波/LIF 总线逻辑分析仪或完整闭环模拟镜头跑通 AF-C 伺服回路，尚无法量化这些运行时遥测裁剪对实际追焦合焦率/连拍 FPS 的毫秒级影响。同时，A7C II 2.01 固件中未找到 15fps 限速常量，无法仅凭单机型固件断定索尼在其他 20–30fps 机型上实现 15fps 限速的精确函数位置。
- **上下游调用关系**：
  Z-Flag (0xa9902a) -> 0xa86cea/0xa86e62/0xa92002/0xa92176 -> 实时 LIF cmd 0x0a / 伺服反馈环路。
- **静态与动态验证证据**：
  静态核验：4 个调用点均已确认调用 0xa9902a()。
  动态验证状态：尚未开展真机 LIF 抓包实测或跨机型（A1/A9 III）固件对比分析，严格归入类别 6 保持审慎。
- **限制的技术原因**：纯静态分析可 100% 证明门控与清洗逻辑存在，但无法脱离物理马达负载与真实光路测得闭环追踪精度与实际连拍帧率降幅。
- **是否存在改善空间**：后续可在不修改固件的前提下，使用无源 LIF 总线逻辑分析仪对原厂镜头与 Sigma/Tamron 镜头在 A7C II 2.01 上进行同步抓包对照，量化真实性能差异。
- **潜在稳定性风险**：无（纯只读观测研究）。
- **证据可信度**：中（代码分支存在性 100% 确认，但动态性能量化影响尚未实测）

---

## 6. 交付物清单与自动化复现验证指南

本研究的全部交付物位于 `third-party-lens-research/` 目录，上游 `a7c2-qemu/` 仓库保持完全洁净：

1. **研究报告**：[`REPORT.md`](REPORT.md)（本文档）
2. **结构化镜头限制数据库**：[`lens_restriction_db.json`](lens_restriction_db.json) 与同步索引 [`lens_restriction_db.md`](lens_restriction_db.md)
3. **自动化只读验证测试集**：[`tests/test_lens_restrictions.py`](tests/test_lens_restrictions.py) 与说明 [`tests/README.md`](tests/README.md)

### 自动化验证执行命令与实测结果

```bash
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 -m pytest -v \
  "third-party-lens-research/tests/test_lens_restrictions.py"
```

- **执行结果**：`46 passed in 0.91s`（零跳过、零警告、零 mock）。
- **涵盖校验**：7 个固件文件 SHA256、17 项发现 Phase 5 全 12 字段完整性、全部 40+ 代码/数据窗口字节级比对、全部 12/10/37 处 Thumb-2 `BL` 调用点与 AArch64 `MOVZ` 属性 ID 校验、6 个 `DividedInfo` RTTI 虚表、90 项 ZPD 表、57 个 `lensfile.bin` 档案、32 项 `OldAmtCL.bin` 目录、21 个边界 `LensModelID` 判定测试、6 组全能力第三方镜头反事实对比测试，以及上游 `a7c2-qemu/report/lens-init-contract/verify_product_enum.py` 53/53 回归核验。
