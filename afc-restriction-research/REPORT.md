# Phase 6 — Sony A7C II (2.01) 第三方镜头 AF-C 连续自动对焦限制深度逆向与候选补丁研究报告

> **研究基线**：Sony `ILCE-7CM2` (A7C II) 官方固件 `2.01 ALLLANG`  
> **固件校验**：
> - `BODYDATA.DAT` SHA256：`eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31`
> - `cpapp-b.bin` SHA256：`f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`（基址 `0x108000`）
> - `appFw.so` SHA256：`2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b`
>
> **安全与范围承诺**：本研究全程保持上游 `a7c2-qemu/` 仓库与原始固件文件 100% 洁净未修改，不生成任何真机刷写包，不修改原厂安全/签名机制，不自动刷写相机，且严禁将虚拟仿真节拍直接换算为真机对焦毫秒数。  
> **回归基线**：原有 Phase 1–5 全部 46 项测试 + Phase 6 新增 62 项测试 = **108 / 108 PASS**（见 [`test_afc_restrictions.py`](tests/test_afc_restrictions.py)）。

---

## 1. 六大核心研究问题结论摘要

| # | 核心研究问题 | 研究结论 | 证据等级 |
|---|---|---|---|
| **1** | **Sony 如何识别第三方镜头？** | 通过 `cpapp-b.bin 0xa98fe8` 读取 `cmd 0x07` 中的 `LensModelID`（`P[0x2b..0x2c]`）执行精确位判定：`Z = ((id & 0x0FFF) != 0x0FFF) && ((id >> 14) > 2)`（零售 `ctx[0x17] == 0`），将 `0xC000..0xFFFE`（不含 `*FFF`）写入全局 `[0x1b1ad1d] = 1`；另在呼吸补偿 `0xa91da8` 存在独立 `P[0x2c] < 0xC0` 直接检查。 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **2** | **是否根据镜头身份改变 AF-C 控制策略？** | **是，但发生在通信协议层与能力准入层，而非运动预测算法内部。** 全 AF 段 `predictFcPos` 与增益计算未发现针对 `>=0xC000` 的独立降级分支（`AFC-R09`）；但 `Z=1` 触发的 5 层门控将全部 **95 处** 现代异步 AF-C 调用点降级为旧版每 VSync 一次的同步队列控制路径。 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **3** | **具体限制了哪些通信数据、控制参数与机制？** | ① **异步对焦通道（最核心）**：`z_mask@0x404e68` 封禁 `cmd 0x41/0x42` (PosCycle 子 VSync 位置回报)、`0x43` (异步 `BL:MOVE_FC`)、`0x44..0x49` (异步速度驱动 `MoveFcVel2`/快速完成 `0xa5be82`)、`0x4a` (连拍同步) 与 `0x5f` (最大驱动频率)，强制退回同步 `0x1d/0x1f/0x3c`；<br>② **对焦目标量程与扩展参数**：`0xa99352` 清零 `P[0x160]` bit 7（导致 `0xa4adee/e1a` 将目标从 `0xFFFF` 限幅至 `0x7FFF`）、`P[0x162]` 与 `P[0x176..0x177]`；<br>③ **遥测与机械参数清洗**：`0xa99082` 清 `P[0x51] bit 5` 并覆写 `cmd 0x08` 170B 机械参数；`0xa9951c` 每 VSync 抹除 `cmd 0x06` field `0x41[2..3]`（`[0x19f2ecc+0x04]`）与 `0x41[4]` bits[6:5]（`0xa5f958`）；`0xa92002/0xa92176` 双锁封禁 `cmd 0x0a` 7 个字段；`0xa86cea/0xa86e62` 清洗 `cmd 0x35/0x28` EC 包。 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **4** | **限制是否属于必要的协议兼容性保护？** | **分级判定**：对 `DividedInfo` 私有二进制标定表（`0x407a14`）和旧镜未实现的 `cmd 0x08` 机械表存在合理隔离初衷；但 **`z_mask` 封禁 `0x41..0x4a/0x5f` 与 `0xa99352` 清零 `P[0x160]/P[0x162]/P[0x176..177]` 属于过度一刀切**——因为 `0x404e38 (cbz r2)` 与下游消费方在读取前本身就强制校验镜头自身 `cmd 0x01`/`0x3d` 声明位，不支持的旧镜（Group F）即使解除上述限制也能 100% 自动安全回退。 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **5** | **是否可以在保留真实镜头身份的前提下解除限制？** | **可以。** 反事实实验 `Group D`、`E3` (`P2a`) 与 `E34` (`P2a+P2b`) 均在完整保留真实 `LensModelID = 0xC001`（甚至保持全局 `Z=1`）的前提下恢复了全部现代异步 AF-C 驱动与 `0xFFFF` 量程。 | `EMULATION_CONFIRMED`（真机 `NOT_VERIFIED`） |
| **6** | **如何构建影响范围最小、可回滚的候选补丁？** | **首选 `P2a_afc_zmask_data_only`（`0x404e70` 纯数据 4 字节：`00 0c 00 00 -> ff 0f 00 40`）**，零代码指令修改，仅放行镜头自身声明的 11 条 AF-C 异步命令；如需同时解除 `0x7FFF` 限幅、`0x43` 扩展字与 `0x5f` 频率，配套叠加 **6 字节 `P2b_cmd3d_afc_caps`**（合计 10 字节，Sony 零变化，Group F 零风险，逐字节可逆）。 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED`（真机 `NOT_VERIFIED`） |

---

## 2. `0xa9902a()` 与 `0xa98fe8()` 完整反编译及全镜像调用链 (`STATIC_CONFIRMED`, `EMULATION_CONFIRMED`)

### 2.1 `0xa9902a()` 完整反汇编与语义（raw `0x99102a`, 12 字节）
```asm
00a9902a: f64a 501d   movw  r0, #0xad1d
00a9902e: f2c0 10b1   movt  r0, #0x1b1    ; r0 = 0x01b1ad1d
00a99032: 7800        ldrb  r0, [r0]      ; r0 = *(uint8_t *)0x01b1ad1d (0 或 1)
00a99034: 4770        bx    lr            ; 不修改 CPSR 任何条件标志位!
```
- **等价 C 代码**：`uint8_t is_third_party_lens_zflag(void) { return *(volatile uint8_t *)0x01b1ad1d; }`
- **全局变量 `0x1b1ad1d` 全镜像引用**：仅 **2 处**——`0xa98fe8`（唯一写入者）与 `0xa9902a`（唯一读取者）。

### 2.2 生产者 `0xa98fe8(uint16_t lens_id)`（raw `0x990fe8`, 66 字节）与初始化路径
- **全镜像仅 2 处调用者**：
  1. `0x40b9fc`（`cmd 0x07` 接收解析函数 `0x40b9d4`，传入 `u16LE(cmd07_rx + 0x0a)`）
  2. `0x409d7a`（挂载恢复路径，传入 `P[0x2b] | (P[0x2c] << 8)`，`P = *(uint32_t *)0x1a03cdc`）
- **核心逻辑（含 `0x1211317` = `ctx[0x17]` 三态工程覆盖字节，零售 2.01 固件恒为 `0x00`）**：
  ```c
  void update_z_flag_0xa98fe8(uint16_t lens_id) {
      *(uint8_t *)0x01b1ad1d = 0;
      uint8_t mode = *(uint8_t *)0x01211317; // ctx[0x17]
      if (mode == 1) {
          *(uint8_t *)0x01b1ad1d = 1;        // 工程强制限制所有镜头
          return;
      }
      if (mode != 0) {
          return;                            // mode >= 2: 工程强制解除所有镜头限制
      }
      // 零售路径 (mode == 0): 仅与 LensModelID 有关，与协议版本/能力位无关!
      uint16_t low12 = lens_id & 0x0FFF;
      uint16_t top2  = lens_id >> 14;
      if (low12 != 0x0FFF && top2 > 2) {     // 0xC000..0xFFFE 排除 0xCFFF/DFFF/EFFF/FFFF
          *(uint8_t *)0x01b1ad1d = 1;
      }
  }
  ```

### 2.3 `0xa9902a()` 全镜像直接与间接调用者枚举（共 12 处直接 `BL`，0 处间接指针）
全镜像扫描 `u32(0xa9902a)` 与 `u32(0xa9902b)` 均为 **0 命中**；Thumb-2 `BL/B.W` 扫描穷尽全部 **12 处直接调用点**：

| # | 调用点 VA | Raw Offset | 所属函数 | 用途 |
|---:|---|---|---|---|
| 1 | `0x404e26` | `0x2fce26` | `0x404de0` | LIF `cmd 0x01` 支持位图过滤（切换 `0xf8f997` vs `z_mask@0x404e68`） |
| 2 | `0x4056ec` | `0x2fd6ec` | `cmd 0x05` VSync RX | 若 `Z==1` 调用 `0xa9940e` 清洗 `cmd 0x05` 7 个字段 |
| 3 | `0x4057a0` | `0x2fd7a0` | `cmd 0x06` VSync RX | 若 `Z==1` 调用 `0xa9951c` 清洗 `cmd 0x06` 5 个字段 |
| 4 | `0x407a22` | `0x2ffa22` | `0x407a14` | `DividedInfo` 总闸门（应用 `0x407a60` 掩码，仅留 type `0x00`） |
| 5 | `0x40ad2e` | `0x302d2e` | `cmd 0x08` 初始化 RX | 若 `Z==1` 调用 `0xa99082` 清洗 `P[0x51..0x54]` 并覆写 `P[0x64..0x10d]` |
| 6 | `0x40afba` | `0x302fba` | `cmd 0x3d` 初始化 RX | 若 `Z==1` 调用 `0xa99352` 掩码 `P[0x15a..15b]` 并清零 `P[0x15c..0x178]` |
| 7 | `0x40ba00` | `0x303a00` | `cmd 0x07` 初始化 RX | 若 `Z==1` 调用 `0xa99036` 清洗 `cmd 0x07` |
| 8 | `0x40bb06` | `0x303b06` | `cmd 0x09` 初始化 RX | 若 `Z==1` 调用 `0xa99392` 清洗 `cmd 0x09` |
| **9** | **`0xa86cea`** | **`0x97ecea`** | **`0xa86ca6`** | **【目标点 1】`cmd 0x35` 40B `LENS_EC` 状态包清洗门控** |
| **10** | **`0xa86e62`** | **`0x97ee62`** | **`0xa86e30`** | **【目标点 2】`cmd 0x28` 36B `LENS_EC` 状态包清洗门控** |
| **11** | **`0xa92002`** | **`0x98a002`** | **`0xa91e96`** | **【目标点 3】`cmd 0x0a` 位图中 `cmd 0x05` 4 个遥测位门控** |
| **12** | **`0xa92176`** | **`0x98a176`** | **`0xa91e96`** | **【目标点 4】`cmd 0x0a` 位图中 `cmd 0x06` 3 个遥测位门控** |

---

## 3. 四处目标 Z-Flag 门控调用点逐指令深度逆向 (`STATIC_CONFIRMED`, `EMULATION_CONFIRMED`)

> **关键勘误（禁止仅凭“Z-Flag”望文生义）**：① 第 4 处调用点 **`0xa92176` (`0xa9217a: cbnz r0, 0xa921e4`) 根本不读写 ARM CPSR Z 标志位**，而是直接测试函数返回值 `r0 != 0`；② 第 1/2 处 `Z=1` 代表**第三方 (`r0==1`)**，而第 3 处 `Z=1` 代表**索尼原厂 (`r0==0`)**，极性恰好相反！

| 目标点 | Raw Offset | 所属函数 & 调用链 | CPSR Z-Flag 最后写入指令 | 分支指令 & 极性 | 第三方 (`r0=1`) 跳过/执行的具体操作 | 是否存在双锁 |
|---|---|---|---|---|---|---|
| **`0xa86cea`** | `0x97ecea` | `0xa86ca6` (`cmd 0x35` 40B EC 包，由 `0xa86a74` 调用) | `0xa86cee: cmp r0, #1` (`Z=1` 当 `r0==1` 第三方) | `0xa86cf0: bne 0xa86cf8`（Sony 跳过清洗，第三方**落入**清洗） | 执行 `0xa993f4(buf)`：`buf[0x09] = (buf[0x09] & 0x06) \| 0x01`（强置 bit 0→写入 `[0x1ac0aca+idx*10+2]` bit 7，抹 bits 7:3），并清零 `buf[0x24..0x27]` (4B) | **单锁**（`P1b` 单独生效） |
| **`0xa86e62`** | `0x97ee62` | `0xa86e30` (`cmd 0x28` 36B EC 包，由 `0xa86ae6` 调用) | `0xa86e66: cmp r0, #1` (`Z=1` 当 `r0==1` 第三方) | `0xa86e68: bne 0xa86e70`（Sony 跳过清洗，第三方**落入**清洗） | 执行 `0xa993ca(buf)`：`buf[0x09] = (buf[0x09] & 0x06) \| 0x01`，清零 **`buf[0x18..0x20]` (9B → 拷贝至 `0x1ac09f6[0x0e..0x16]` 被 `0xa84d8e/0xa84db0` 读取)** 及 `buf[0x23]` (1B) | **单锁**（`P1b` 单独生效） |
| **`0xa92002`** | `0x98a002` | `0xa91e96` (`cmd 0x0a` 17B 位图构建，由 `0xa94760` 调用) | `0xa9200a: cmp r0, #0` (`Z=1` 当 `r0==0` 索尼原厂) | `0xa9200c: bne.w 0xa92114`（第三方**跳过** 4 个字段置位块） | 跳过 `cmd 0x05` 4 个遥测字段：<br>• `0x12` (4B, `P[0x15b] bit 4`, `0x136158 -> [0x19f2ecc+0x4c/4e]` & `0x407236`)<br>• `0x13` (4B, `P[0x15b] bit 7`, 19 点畸变)<br>• `0x14` (4B, `P[0x15c] bit 5`, `0xa8db14 -> [0x1a03a18]`)<br>• `0x18` (8B, `P[0x161] bit 6`, 另被 `0xa994f8` 全清) | **双锁/三锁**（与 `0xa99352` 及 `0xa9940e` 叠加） |
| **`0xa92176`** | `0x98a176` | `0xa91e96` (`cmd 0x0a` 17B 位图构建，由 `0xa94760` 调用) | **无**（`cbnz` 直接测试 `r0 != 0`，不修改也不依赖 CPSR Z-Flag） | `0xa9217a: cbnz r0, 0xa921e4`（第三方**跳过** 3 个字段置位块） | 跳过 `cmd 0x06` 3 个遥测字段 (`r4[10]`)：<br>• `0x48` (8B, `mount==5 && support[0x5a]==1`, `0x13634c -> ring+0x5e..65`)<br>• `0x49` (8B, `P[0x15d] bit 4`, `0x13639c -> ring+0x66..6d`)<br>• `0x4a` (24B, `P[0x15d] bit 5`) | **双锁**（与 `z_mask` 清 `0x5a` 及 `0xa99352` 清 `P[0x15d]` 叠加） |

---

## 4. Phase 6 交付物导航与证据等级总览

所有交付物位于独立目录 [`afc-restriction-research/`](../afc-restriction-research)：

| 交付文件 | 内容说明 | 主要证据等级 |
|---|---|---|
| [`REPORT.md`](REPORT.md) | Phase 6 完整逆向与补丁研究总报告（本文件） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`AF_CONTROL_FLOW.md`](AF_CONTROL_FLOW.md) | PDAF → 预测 → 限幅 → 异步/同步派发 → LIF → 反馈 → AP/CP IPC 完整控制链 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`LIF_PROTOCOL.md`](LIF_PROTOCOL.md) | 顶层 LIF 命令、`cmd 0x0a` 位图与 `cmd 0x05`/`0x06` 全 39 字段数据库（未知字段严格标 `UNIDENTIFIED / NOT_VERIFIED`） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED`, `NOT_VERIFIED` |
| [`RESTRICTION_MAP.json`](RESTRICTION_MAP.json) | 9 项 AF-C 限制与反证结构化 JSON 数据库 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`EXPERIMENT_RESULTS.md`](EXPERIMENT_RESULTS.md) | 18 组单变量反事实仿真实验报告（Groups A–F、身份/能力互换、异常注入） | `EMULATION_CONFIRMED` |
| [`PATCH_CANDIDATES.md`](PATCH_CANDIDATES.md) | P1–P4 共 6 份离线候选补丁完整 11 项规格书与安全性对比 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`patches/`](patches) | 6 组独立离线 `.patch.json` / `.hexpatch` 与只读校验脚本 [`patch_registry.py`](patches/patch_registry.py) | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`emulator/`](emulator) | 真实 Thumb-2 指令集仿真器 [`thumb2_emu.py`](emulator/thumb2_emu.py)、[`virtual_lens.py`](emulator/virtual_lens.py)、[`afc_harness.py`](emulator/afc_harness.py)、[`run_experiments.py`](emulator/run_experiments.py) | `EMULATION_CONFIRMED` |
| [`tests/test_afc_restrictions.py`](tests/test_afc_restrictions.py) | 62 项 Phase 6 自动化回归测试（与原有 46 项联合运行 **108/108 PASS**） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| [`HARDWARE_VALIDATION.md`](HARDWARE_VALIDATION.md) | 非侵入式物理总线抓包与 7 项光学/机电真机对焦性能实测方案 | `NOT_VERIFIED`（待真机执行升级至 `HARDWARE_CONFIRMED`） |
