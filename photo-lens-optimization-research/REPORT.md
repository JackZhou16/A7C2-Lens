# Sony A7C II（ILCE-7CM2 2.01）静态照片第三方镜头限制深度研究与 Adobe `.lcp` 矫正文件机内集成可行性报告

> **2026-12-18 更正**：本报告关于类型 `0x03`“色彩暗角”的判断、OldAmtCL 查找键偏移和镜头状态缓冲组数已在 [`../lens-correction-research/2026-12-18-lens-correction.md`](../lens-correction-research/2026-12-18-lens-correction.md) 中更正。

> **研究基线**：Sony `ILCE-7CM2` 官方 `2.01 ALLLANG` 固件
> - `cpapp-b.bin` SHA256：`f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
> - `appFw.so` SHA256：`2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
> - `OldAmtCL.bin` SHA256：`40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e`（161,766 字节）
> - `lensfile.bin` SHA256：`49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824`（262,592 字节）
> - **安全与边界声明**：本研究仅进行离线固件静态逆向、数学编解码验证与受控 Thumb-2 二进制仿真；**不绕过任何原厂安全启动/签名机制，不生成真机刷写包，不修改原始固件与 `a7c2-qemu` 上游仓库**。

---

## 1. 核心结论（先给明确答案）

### 问题 A：能否把 Photoshop / Adobe Camera Raw 的 `.lcp`（或 Lensfun）镜头矫正文件集成到 A7C II 机身内部？

结论分为**数学编解码层**与**机内工程集成层**两个维度：

1. **数学与二进制编解码层：100% 可行，精度极高** `[EMULATION_CONFIRMED]`
   - 本研究从 `cpapp-b.bin` 中完整破译了 Sony 机内与 LIF 协议共用的 **6 字节（`0xa864f2 -> 0xa8e8e0`）**、**9 字节全画幅（`0xa86526 -> 0xa8ed3e`）**、**8 字节全画幅（`0xa8656c -> 0xa8ed3e`）**三次拉格朗日细分曲线编解码器及 **Q0.8 三线性插值器（`0xa8fbc0`）**。
   - 使用本研究实现的转换器（`converter/lcp_parser.py` + `converter/sony_optical_codec.py`），可将标准 Adobe `.lcp`（Brown-Conrady 畸变、径向暗角、R/B 倍率色差）及 Lensfun PTLens 配置文件直接编码为 Sony 机内二进制格式，并在 **未修改的原版 `cpapp-b.bin` ARM Thumb-2 二进制仿真环境**（`converter/emu_verify.py`）中通过 64/64 组逐比特（0 LSB 误差）校验：
     - **畸变（Distortion）转换 RMSE**：`0.0015% ~ 0.0173%`（33 MP 传感器边角 `< 0.5 px`）
     - **暗角（Shading/Vignetting）转换 RMSE**：`0.0002 ~ 0.0016 EV`（`< 1/600` 档曝光，肉眼不可分辨）
     - **倍率色差（CA R/B）转换 RMSE**：`0.00002% ~ 0.00006%`（`< 0.002 px`）

2. **直接导入 A7C II 原厂机身固件层：受 5 重硬性架构与安全壁垒阻断** `[STATIC_CONFIRMED]` `[EMULATION_CONFIRMED]`
   - **误区澄清 1（`lensfile.bin`）**：固件中 262 KB 的 `lensfile.bin` 仅存储 57 支镜头的 **PDAF ZPD 出瞳渐晕标定数据（`"LF"` / `"ED"`）**，**不含任何畸变/暗角/色差表**，无法通过 `.lcp` 生成。
   - **误区澄清 2（现代 Sigma/Tamron E 卡口镜头本就不缺机内校正）**：`0xa981f4` 门控仅检查 `P[0x52] & 0x60 == 0x60`，**完全不受 Z-Flag（第三方身份）限制** `[EMULATION_CONFIRMED]`。现代 Sigma/Tamron E 卡口镜头在出厂固件中已内置校正数据，开机后直接通过 LIF 协议向机身实时发送全画幅 9 字节 16 点暗角、色差和畸变曲线，机内 JPEG/EVF 与 RAW 标签（`0x7034` / `0x7035` / `0x7036` / `0x7981`）均已原生工作。
   - **壁垒 3（`OldAmtCL.bin` 硬门控在 A 卡口转接环路径）**：`OldAmtCL.bin` 确实是 Sony 唯一的机内静态 3D 光学像差库（32 支 2011 年前 Minolta/Sony A 卡口老镜头），但 CP 中调用 `0xa8ff6e` 的全部两处入口（`0xa8fcb0 -> 0xa8fd22` 与 `0x4031de -> 0x403506`）均强制检查 `0xa84c90() == 1`，即要求 **`[0x19f996c] == 5`（LA-EA 转接环 A 卡口镜头）**；**原生 E 卡口镜头（`[0x19f996c] == 4`）永远不会查询 `OldAmtCL.bin`** `[EMULATION_CONFIRMED]`。且该文件位于签名只读固件分区，机身无 SD 卡导入功能。
   - **壁垒 4（`SetManualLensCorrection` 在 AP 层已被彻底移除）**：虽然 CP 中仍残留旧款 PlayMemories "Lens Compensation" 应用对应的 IPC 处理器 `0x3581b8`（`PID 0x4098`，9 字节写入 `[0x165a720 + 0xcc9..0xcd1]`，并通过 `0x507bb0` 混合进畸变曲线），但 AP `appFw.so` 中 `PID_SET_MANUAL_LENS_CORRECTION`（`0x9114ee0`）和 `PRM_launch_lens_comp`（`0x4cc9df9`）**均无任何调用者** `[STATIC_CONFIRMED]`；且 `0x507bb0` 仅支持单自由度滑块，无法精确表达 `.lcp` 的高阶胡须畸变与多阶色差。
   - **壁垒 5（物理单位 ↔ 镜头原始编码器码值鸿沟）**：`.lcp` 使用物理单位（mm / APEX Av / 米），而机内 3D 查表使用各镜头专属的 8-bit 变焦/对焦编码器码值（例如 `OldAmtCL.bin` 中的 `zoom=[30..55]`、`dist=[255,68,52,43,36]`）。对于缺乏电子触点或未暴露编码器映射的老式第三方/手动镜头，即便有 `.lcp` 也无法自动实时插值。

3. **最具现实可行性的无损机内集成路径：智能电子卡口转接环 / LIF 中间层** `[EMULATION_CONFIRMED]`
   - 因为 `0xa981f4` 对原生 E 卡口 LIF **9 字节全画幅光学校正完全不设品牌/Z-Flag 限制**，对于无内置校正数据的第三方/手动/转接镜头，**无需修改相机固件或触碰原厂签名**，可在带 MCU 的电子转接环（或卡口 LIF 协议中间层）中导入用户 `.lcp` 文件，利用本研究破译的 `encode_9b_curve()` 实时编码并按 LIF 协议上报给 A7C II，即可实现**原生 EVF/JPEG/ARW 实时暗角、色差和 16 点畸变校正**。

---

### 问题 B：所有与静态照片相关的第三方镜头限制盘点与优化空间评估

我们在 Phase 1–6 的基础上，对 A7C II 2.01 固件中**全部静态照片相关子系统**做了完整排查（剥离纯视频功能如呼吸补偿、视频动态防抖），结果汇总如下：

| 编号 | 静态照片功能 | 是否受第三方限制 | 触发机制与关键地址 | 证据等级 | 改善空间与建议路径 |
|---|---|---|---|---|---|
| `PHOTO-AF-01` | **AF-C 连续追焦遥测与半程限幅** | **是（核心限制）** | `0xa9902a` `Z=1` 触发 `z_mask`（`0x41..0x4a/0x5f`）、`AF_TRACK_RANGE` 限幅 `0x7FFF`、`0xa99352` 屏蔽 `P[0x15b..0x161]` | `EMULATION_CONFIRMED` | **高（离线研究）**：见 Phase 6 最小候选补丁 `P1a/P1b/P2a/P3`，需先经无侵入 LIF 抓包验证第三方镜头实际 `cmd 0x0a` 载荷能力 |
| `PHOTO-AF-02` | **AF-C 静态连拍高速光圈驱动 (`0x1639`)** | **是（双重门控）** | `0xa91d3c` 查 `cmd 0x3d` + `P[0x15c] bit 7` + `P[0x15f] bit 7`（被 `Z=1` 清零），失败则回退 13 支 Sony ID 硬编码白名单（`0x8024`、`0x8050..0x805b` 掩码 `0x0c1d`、`0x8137..0x813c`） | `EMULATION_CONFIRMED` | **中（有条件）**：依赖第三方镜头是否真实实现 LIF `cmd 0x51..0x53` 与 `DividedInfo 0x0b/0x0c/0x0e`；强开不兼容镜头可能导致光圈超调/卡死 |
| `PHOTO-IBIS-01` | **静态 5 轴机身+镜头协同防抖 (`0x2779`)** | **是（协议+Z-Flag）** | `0xa98c76` 要求 `DividedInfo 0x0a`（`0x407a14` 受 `Z=1` 限制）+ `cmd 0x5b/0x5c`；`0x4049bc` 将 `cmd 0x5b` 模式钳位至 `P[0x161] bits[2:1]`（被 `Z=1` 清零） | `STATIC_CONFIRMED` | **低-中（高风险）**：需镜头端提供 Sony 私有陀螺/OIS 同步标定帧，第三方 OS/VC 镜头未必兼容，强开易引发防抖正反馈震荡 |
| `PHOTO-OPT-02` | **19 点高精度畸变校正（ARW `0x7983`）** | **是（Z-Flag+8 镜白名单）** | `0xa9835e` 要求 `P[0x15d] bit 7`（被 `Z=1` 清零）或 `0xab7898` 8 支 Sony FE 白名单（`0x8021/25/31/35/3f/55/5c/62`）；`0xa983b6` 读 `P[0x161] bits[4:3]` | `EMULATION_CONFIRMED` | **低-中（后期完全可替代）**：第三方镜头已被原生允许 16 点全画幅畸变（`0x7981`/`0x7036`）；极复杂胡须畸变建议在 RAW 后期用 `.lcp` 校正，精度高于机内 19 点 |
| `PHOTO-OPT-03` | **无 ROM 老/手动镜头机内静态校正表 (`OldAmtCL.bin`)** | **是（卡口硬门控）** | `0xa84c90` 要求 `[0x19f996c]==5`（仅 A 卡口转接环），原生 E 卡口 `==4` 永不触发 | `EMULATION_CONFIRMED` | **中（硬件中间层/后期）**：推荐使用带 MCU 的电子卡口转接环通过 9 字节 LIF 注入 `.lcp`，或使用 RAW/DNG 后期工作流 |
| `PHOTO-OPT-04` | **机内手动镜头补偿 UI (`SetManualLensCorrection`)** | **是（UI 已移除）** | CP `0x3581b8` / `0x507bb0` 存活，但 AP `appFw.so` 对 `PID 0x4098` (`0x9114ee0`) 与 `PRM_launch_lens_comp` 零调用 | `STATIC_CONFIRMED` | **低**：即便恢复仅能提供单自由度二次滑块近似，远不如 `.lcp` 或 9 字节 LIF |
| `PHOTO-AF-03` | **PDAF ZPD 出瞳渐晕标定 (`lensfile.bin`)** | **否（标定数据依赖）** | `0x513a08` 从 `lensfile.bin` 读取 57 支镜头 `"LF"/"ED"`，其余走 LIF `DividedInfo 0x00` 或通用出瞳模型 | `STATIC_CONFIRMED` | **不适用于 `.lcp`**：需暗室光学测绘大光圈相位差出瞳特性 |
| `PHOTO-OPT-05` | **原厂 1.4× / 2.0× 增距镜兼容性** | **是（物理+白名单）** | 增距镜前组突出物理干涉 + 固件 ID 白名单 | `STATIC_CONFIRMED` | **无（物理硬件限制）** |
| `PHOTO-OPT-01` | **全画幅 9 字节暗角 / 色差 / 16 点畸变校正** | **否（完全开放）** | `0xa981f4` 仅查 `P[0x52] & 0x60 == 0x60`，不受 Z-Flag 影响 | `EMULATION_CONFIRMED` | **无需解除**：现代 Sigma/Tamron 已原生满血支持 |
| `PHOTO-FEAT-01` | **静态对焦包围（Focus Bracketing）** | **否（完全开放）** | `lc_FocusBrk.cpp` (`0x39d3a0`) 仅查对焦驱动能力，无品牌门控 | `STATIC_CONFIRMED` | **无需解除** |
| `PHOTO-FEAT-02` | **防畸变电子快门 & A7C II 10 fps 静态连拍** | **否（A7C II 无瓶颈）** | `PRM_HAITA` 仅与闪光灯/像素转换互斥；A7C II 10 fps 硬件上限低于 15 fps 第三方门限 | `STATIC_CONFIRMED` | **无需解除** |

---

## 2. 逆向证据链详述

### 2.1 `OldAmtCL.bin` 挂载路径与原生 E 卡口不可达证明 `[EMULATION_CONFIRMED]`

1. 开机时 `0xa6e8be` 调用 `0x404730`，通过 `0xbe933a` 与只读地址映射表 `0xcee7b0` 将 `OldAmtCL.bin` 的基址与大小写入 RAM `[0x1719c60..0x1719c67]`。
2. 静态扫描整个 `cpapp-b.bin`，`0xa8ff6e`（`OldAmtCL.bin` `"II"` 查找函数）仅有 **2 处调用者**：
   - `0xa8fcb0 -> 0xa8fd22`（单张拍摄更新，由 `0x34d4b6` 调用）
   - `0x4031de -> 0x403506`（镜头初始化/参数刷新回退路径）
3. 两处调用路径在进入 `0xa8ff6e` 前，均强制调用 `0xa84c90()` 并要求返回 `1`：
   - `0xa84c90` 原始指令（`0xa84c90..0xa84cb8`）：同时检查 `[0x19f9970] > 3`（初始化完成）与 **`[0x19f996c] == 5`**。
   - `0xa84b98` 通过 `0xa8b1f2 -> 0xa909b0()` 将当前卡口协议类型写入 `[0x19f996c]`：其中 `4` 表示**原生 E 卡口镜头**，`5` 表示**通过 LA-EA 转接环连接的 A 卡口镜头**。
4. 在 `Thumb2Emulator` 中执行原版 `0xa84c90`：
   - `[0x19f996c] = 4`（原生 E 卡口）→ 返回 **`0`**（阻断）
   - `[0x19f996c] = 5`（LA-EA A 卡口转接）→ 返回 **`1`**（放行）

### 2.2 原生 E 卡口 9 字节光学曲线为何对第三方完全开放 `[EMULATION_CONFIRMED]`

- E 卡口 LIF 光学曲线接收函数 `0x403280`、`0x4044da`、`0xa8f642` 在选择 6 字节（`0xa864f2`）或 9 字节全画幅（`0xa86526`）解包器时，统一调用 `0xa981f4()`。
- 反汇编 `0xa981f4..0xa9823a` 证实其条件为：`[0x1107178] == 1`（E 卡口机身）且 `(0xa909b0() & ~1) == 4` 且 **`(P[0x52] & 0x60) == 0x60`**。
- 对比 Phase 6 逆向的 `0xa99352`（第三方 `Z=1` 能力屏蔽函数）：`0xa99352` 仅清零 `P[0x15b..0x161]` 等扩展字节，**完全不触碰 `P[0x52]`**。在仿真器中将 `P[0x15b..0x161]` 全部清零、仅置 `P[0x52] = 0x60`，执行原版 `0xa981f4` 仍返回 **`1`**。

### 2.3 19 点畸变（`0xa9835e`）与高速光圈（`0xa91d3c`）的精确门控 `[EMULATION_CONFIRMED]`

- **`0xa9835e`（19 点畸变，ARW `0x7983`）**：检查 32 位字段 `P[0x15a..0x15d] < 0`（即 `P[0x15d] bit 7`），或调用 `0xab7898` 匹配 8 支硬编码 Sony FE 镜头（`0x8021, 0x8025, 0x8031, 0x8035, 0x803f, 0x8055, 0x805c, 0x8062`）。第三方镜头在 `Z=1` 下 `P[0x15d]` 被清零且不在白名单内，`0xa9835e` 返回 `0`，`0xb3b5a2` 自动回退至 16 点畸变（`0x7981`/`0x7036`）。
- **`0xa91d3c`（AF-C 高速光圈 `0x1639`）**：检查 `cmd 0x3d` 支持且 `P[0x15c] bit 7 == 1` 时返回 `P[0x15f] bit 7`；否则回退至 13 支 Sony 镜头 ID 白名单（`0x8024`、`0x8050, 0x8052, 0x8053, 0x8054, 0x805a, 0x805b`、`0x8137..0x813c`）。第三方镜头因 `Z=1` 清零 `P[0x15c]`/`P[0x15f]` 而被阻断。

---

## 3. Adobe `.lcp` → Sony 格式转换 PoC 与真实二进制仿真验证结果 `[EMULATION_CONFIRMED]`

我们在 [samples/sample_sigma_24_70_f28_dg_dn.lcp](samples/sample_sigma_24_70_f28_dg_dn.lcp) 构建了符合 Adobe XMP/RDF 规范的 24-70mm f/2.8 全画幅测试配置文件（覆盖 24/50/70 mm × f/2.8 & f/8.0），通过 [converter/emu_verify.py](converter/emu_verify.py) 在未修改的 `cpapp-b.bin` 上执行全链路仿真：

| 测试焦段 / 光圈 | 9B LIF 畸变 RMSE | 9B LIF 暗角 RMSE | 9B LIF 色差 R / B RMSE | 8B OldAmtCL 畸变 RMSE | 8B OldAmtCL 暗角 RMSE | 原版 Thumb-2 逐比特一致 |
|---|---|---|---|---|---|---|
| 24mm f/2.8 | `0.0173%` | `0.0005 EV` | `0.00006%` / `0.00003%` | `0.0109%` | `0.0016 EV` | **100% 一致 (0 LSB)** |
| 24mm f/8.0 | `0.0157%` | `0.0002 EV` | `0.00006%` / `0.00003%` | `0.0120%` | `0.0005 EV` | **100% 一致 (0 LSB)** |
| 50mm f/2.8 | `0.0015%` | `0.0006 EV` | `0.00002%` / `0.00003%` | `0.0022%` | `0.0009 EV` | **100% 一致 (0 LSB)** |
| 50mm f/8.0 | `0.0015%` | `0.0002 EV` | `0.00006%` / `0.00002%` | `0.0022%` | `0.0003 EV` | **100% 一致 (0 LSB)** |
| 70mm f/2.8 | `0.0015%` | `0.0005 EV` | `0.00002%` / `0.00002%` | `0.0051%` | `0.0008 EV` | **100% 一致 (0 LSB)** |
| 70mm f/8.0 | `0.0026%` | `0.0002 EV` | `0.00004%` / `0.00006%` | `0.0055%` | `0.0004 EV` | **100% 一致 (0 LSB)** |

此外，我们将转换生成的 512 字节离线内存版 `OldAmtCL.bin`（`lens_id = 0x7701`）直接送入原版 `cpapp-b.bin` 的 **`0xa8ff6e -> 0x4047cc -> 0xa8fa0e -> 0xa8face -> 0xa8656c -> 0xa8fbc0`** 完整链路执行：
- 在精确节点（24mm, f/2.8）返回 `ret = 1`，输出 16 点畸变与暗角曲线与预期逐比特一致；
- 在中间焦段（37mm，恰好位于 24mm 与 50mm 中点，权重 `w_zoom = 128`）自动触发 `0xa8fbc0` Q0.8 三线性插值，输出曲线与参考实现逐比特一致。

---

## 4. 四条优化路线综合评估（按实用性与安全性排序）

1. **路线一（立即可用、零风险）：原生机内 16 点校正 + RAW/LCP 后期工作流**
   - 适合所有现代 Sigma / Tamron / Samyang / Viltrox E 卡口镜头：机身菜单开启「阴影补偿 / 色差补偿 / 失真补偿 = 自动」即可利用无限制的 9 字节 LIF 校正；拍摄 RAW 时在 Lightroom / Camera Raw / Darktable 中直接加载厂商 `.lcp`，可绕过 16 点 vs 19 点差异并获得更高阶的色彩暗角与切向畸变校正。
2. **路线二（无损硬件扩展、适合老镜头与转接镜头）：支持 `.lcp` 导入的智能电子卡口转接环**
   - 利用本研究破译的 `0xa8ed3e` 9 字节全画幅编码算法与 `0xa981f4` 无品牌门控特性，由转接环 MCU 读取用户导入的 `.lcp`（或 Lensfun）曲线，在镜头通信初始化与光圈/焦距变更时通过标准 LIF 帧发送 9 字节全画幅校正数据，无需触碰相机固件即可让无 ROM 第三方/手动镜头实现机内实时 JPEG/EVF 光学矫正。
3. **路线三（离线固件研究方向，面向静态追焦与光圈/防抖）：精准最小化门控研究**
   - 针对静态照片中**真正存在软件差异化限制**的子系统，按收益与安全性排序为：
     1. **AF-C 连续追焦遥测与追踪范围**（Phase 6 `P1a/P1b/P2a/P3`，最高静态照片收益）；
     2. **AF-C 高速光圈驱动 (`0x1639` / `0xa91d3c`)**（次高收益，但必须先抓包确认目标第三方镜头支持 `cmd 0x51..0x53`）；
     3. **19 点畸变 (`0xa9835e`)**（仅当镜头固件实际支持 `cmd 0x05` field `0x13` / `cmd 0x06` field `0x44` 时有效，否则无增益）；
     4. **协同防抖 (`0xa98c76` / `0x4049bc`)**（协议耦合度最高、震荡风险最大，不建议在未测得镜头私有陀螺协议前解除）。
4. **路线四（明确不建议 / 越界红线）：直接修改签名只读分区刷写真机**
   - `cpapp-b.bin` 与 `OldAmtCL.bin` 均位于原厂签名验证的只读固件镜像中；任何尝试绕过原厂安全启动或生成非官方真机刷写包的行为均伴随变砖与安全风险，**严格超出本研究范围**。

---

## 5. 交付物清单

- [REPORT.md](REPORT.md)：本主研究报告
- [OPTICAL_CORRECTION_FORMAT.md](OPTICAL_CORRECTION_FORMAT.md)：`lensfile.bin`、`OldAmtCL.bin`、6B/8B/9B 编解码器与 ARW 标签规范
- [STILL_PHOTO_RESTRICTION_MATRIX.json](STILL_PHOTO_RESTRICTION_MATRIX.json)：静态照片第三方限制与优化路径结构化数据库
- [converter/lcp_parser.py](converter/lcp_parser.py)：Adobe `.lcp`（XMP/RDF XML）与 Lensfun PTLens 解析器
- [converter/sony_optical_codec.py](converter/sony_optical_codec.py)：Sony 6B/8B/9B 编解码器、三线性插值器、`.lcp` 转换器与离线 `OldAmtCL.bin` 构建器
- [converter/emu_verify.py](converter/emu_verify.py)：基于原版 `cpapp-b.bin` 的 ARM Thumb-2 逐比特与端到端仿真验证引擎
- [samples/sample_sigma_24_70_f28_dg_dn.lcp](samples/sample_sigma_24_70_f28_dg_dn.lcp)：测试用 Adobe `.lcp` 配置文件
- [tests/test_photo_lcp_optimization.py](tests/test_photo_lcp_optimization.py)：自动化回归与仿真验证测试集
