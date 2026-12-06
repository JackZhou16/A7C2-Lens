# Sony A7C II (2.01) AF-C 完整闭环控制链分析

> **目标二进制**：AP `appFw.so`（ARM64，SHA256 `2ea02f7e...52df539b`）+ CP `cpapp-b.bin`（ARM/Thumb-2，基址 `0x108000`，SHA256 `f5a47758...56a1428`）  
> **证据标注**：文中所有控制分支、函数地址与数据流均已按 `STATIC_CONFIRMED` / `EMULATION_CONFIRMED` / `NOT_VERIFIED` 严格标注。

---

## 1. 端到端 AF-C 闭环架构图 (`STATIC_CONFIRMED`)

```mermaid
flowchart TD
    S1["1. 像面相位差传感器 PDAF 采样\n(VSync / 子 VSync 中断触发)"] --> S2["2. 失焦量计算与光学灵敏度换算\n读 [0x19f2ecc+0x1c] (cmd 0x06 field 0x42)\n0x3e48ee / 0x3e4ab4 / 0xa5e95a / 0xa5ec3a"]
    S2 --> S3["3. 运动预测与目标焦点计算\npredictFcPos (0x3e7b80)\n[未发现第三方 ID 降级分支]"]
    S3 --> S4{"4. 目标范围限幅\n0xa4adee / 0xa4ae1a\n检查 P[0x160] bit 7"}
    S4 -->|"Sony Z=0 (bit7=1)"| S4A["保留完整 16-bit\n[0x0000 .. 0xFFFF]"]
    S4 -->|"第三方 Z=1\n(0xa99352 清零 P[0x160])"| S4B["强制半量程截断!\n[0x0000 .. 0x7FFF]"]
    S4A --> S5{"5. 马达指令派发闸门\nsupport[0x41..0x4a, 0x5f]\n0xa98ace(44处) / 0xa98b02(19处)\n0xa5d830 / 0xa5bd24"}
    S4B --> S5
    S5 -->|"Sony Z=0 (异步通路)"| S6A["即时异步 LIF 通道 0x406238\n• cmd 0x43 BL:MOVE_FC (12B+ext)\n• cmd 0x49 MoveFcVel2 (8B+4th arg)\n• cmd 0x41/0x42 PosCycle 子VSync回报\n• cmd 0x5f DriveFreq 驱动频率协商"]
    S5 -->|"第三方 Z=1\n(z_mask 0x404e68 封禁)"| S6B["旧版 VSync 同步队列 0xa5c366\n• 退回 cmd 0x1d (0x3e9b9c 丢弃扩展参数)\n• 退回 cmd 0x3c (0xa5c5c8 丢弃第4参数)\n• 无 PosCycle (每 VSync 仅 1 次位置)\n• 无 cmd 0x5f 频率协商"]
    S6A --> S7["6. 物理 LIF UART1/DMA1 ↔ 镜头马达"]
    S6B --> S7
    S7 --> S8{"7. VSync / 异步反馈接收\ncmd 0x05/0x06 -> 0x4056ec / 0x4057a0"}
    S8 -->|"Z=1 触发清洗"| S8B["0xa9940e & 0xa9951c 清洗\n清 field 0x41[2..3] & bits[6:5](0xa5f958)\n清 field 0x42[3..6], 0x43[0], 0x44(6B)"]
    S8 -->|"Z=0 原样透传"| S8A["完整遥测进入 0x136000..0x136640"]
    S8B --> S8A
    S8A --> S9["8. 更新 0x25e1d6c 环形缓冲 & [0x19f2ecc]\n0x1365e6 查 0xa98b02():\n• Sony: 走 0xa90f00 异步状态 + 0xa5be82 快速完成\n• 第三方: 走 0xa5bda6 2-bit seq/停转超时等待"]
    S9 --> S10["9. CP→AP IPC 0x2004 (AF_LOCKSTATE)\n& 下一轮控制计算"]
    S10 --> S1
```

---

## 2. 分阶段控制链机器指令级追踪 (`STATIC_CONFIRMED`)

### 阶段 1–2：失焦量与光学灵敏度换算
- **实时对焦状态核心结构体 `[0x19f2ecc]`**（全 CP 共 **67 处** `movw/movt` 引用）：
  - `+0x00 / +0x02` (`u16`)：`CurrentFcPos`（来自 `cmd 0x06` field `0x41[0..1]`）
  - `+0x04` (`u16`)：次级对焦编码位置（来自 `cmd 0x06` field `0x41[2..3]` — **`Z=1` 被 `0xa9951c` 归零！**）
  - `+0x1c / +0x1e` (`u16`)：`FcSensitivity << 1`（来自 `cmd 0x06` field `0x42[0..1]`），被 **`0x3e48ee`、`0x3e494e`、`0x3e4ab4`、`0x3e4b14`、`0x3e9804`、`0xa4aa74`、`0xa4ab0a`、`0xa5a84c`、`0xa5e95a`、`0xa5eaf6`、`0xa5ec3a`** 共 11 处乘除法直接用于失焦↔焦点步数转换与合焦窗口判定。
  - `+0x2c / +0x30` (`u32`)：`FarLimit / NearLimit`（来自 `cmd 0x06` field `0x41[7..8] / [5..6]`）
  - `+0x34 / +0x38` (`u32`)：动态夹紧后的限位（仅当 `P[0x51] bit 5 == 1` 时在 `0x1364c0..0x1364fa` 使用 `cmd 0x06` field `0x47` 更新；**`Z=1` 被 `0xa99082` 清零 `P[0x51] bit 5`**）
  - `+0x4c / +0x4e` (`u16`)：来自 `cmd 0x05` field `0x12`（**`Z=1` 被 `0xa92002` + `0xa99352` 双锁关闭**）

### 阶段 3：运动预测与目标计算
- **`predictFcPos` (`0x3e7b80..0x3e7c73`)**：执行 64-bit 时间差分线性外推与阈值判断，未调用 `0xa9902a()`，未读取 `LensModelID`。
- **全 AF/Focus 代码段 `LensModelID` (`P[0x2b..0x2c]`) 普查结果**：共找到 16 处读取点（含 `0xa5fa5c` 的 52 项查找表 `0xef2a04` 与 `0xa603b2` 的空表 `0x1203be8`），**全部为特定索尼原厂镜头型号（`0x80xx`/`0x81xx`）的个体怪癖修正，无任何 `>= 0xC000` 第三方镜头 ID 降级判断**（`STATIC_CONFIRMED`）。

### 阶段 4：目标位置限幅 (`P[0x160] bit 7`)
- **`0xa4adee(mode, val)`**（7 处调用方：`0xa4a9ae/be/d2`、`0xa4ad40/4e/5c`、`0xa4e1c0`）与 **`0xa4ae1a(val)`**（3 处调用方：`0x5eb318`、`0xa4aae6`、`0xa4ad04`）及 **`0xa4ae48()`**（`0xa5e9a6`）：
  ```c
  uint32_t max_pos = (P[0x160] & 0x80) ? 0xFFFF : 0x7FFF;
  return clamp(val, 0, max_pos);
  ```
- **第三方触发机制**：`0xa99352` (`0xa9936a: strb r1, [r3, #2]`) 无条件将 `P[0x160]` 清零，导致所有第三方镜头的对焦指令目标被强制截断在 **`0x7FFF`**（`STATIC_CONFIRMED`, `EMULATION_CONFIRMED`）。

### 阶段 5–6：马达指令派发与通信通道分叉（AF-C 核心瓶颈）
所有现代异步对焦/伺服能力门控集中于 `0xa98ace..0xa98ba4` 六个函数，它们均检查公共硬件标志 **`0xa9125c()`**（核验 ROM `[0x1206f84] == 0x01` 且 `[0x19f8cd4] == 0`，**不查 `Z-Flag`**）与 `support[cmd]@0x1719e40`（由 `0x404de0` 生成）：

1. **子 VSync 高频位置回报 (`cmd 0x41/0x42`, `PosCycle`)**：
   - 门控：`0xa98ace()`（**44 处调用方**）要求 `ctx[0x20]!=0 && support[0x41]==1 && support[0x42]==1 && 0xa9125c()!=0`。
   - 派发：`0xa5f0c6 -> 0x3eae54 -> 0x406238`。周期参数由 `0xa5f664` 选择：`div = 4`，`interval = 1`（仅 6 支索尼镜 `0x8130..0x8133, 0x8034, 0x803e`）或 `2`（其他全部镜头含索尼 GM `0x813c`）。
   - `Z=1` 时因 `z_mask` 清零 `0x41/0x42`，第三方镜头 **0 次子 VSync 回报**，被迫每 VSync 仅采 1 次位置。
2. **异步对焦位置驱动 (`cmd 0x43`, `BL:MOVE_FC`)**：
   - 派发点：`0xa5d830` 等 5 处 + `0xa98b88`（4 处）检查 `support[0x43]==1 && 0xa9125c()==1`。
   - Sony 走 **`0x3e9c20 -> 0x3eb5b8 -> 0x406238`**（12B 异步帧，含 `P[0x162] bit 0` 扩展 16-bit 参数）；第三方退回 **`0x3e9b9c`**（旧版 VSync 同步队列，丢弃 `r2/r3/stack` 扩展参数）。
3. **异步对焦速度驱动 (`cmd 0x49`, `MoveFcVel2`) 与全套 AsyncBL (`cmd 0x44..0x49`)**：
   - 门控：`0xa98b02()`（**19 处调用方**含 `0x1365e6/620`、`0xa4a976`、`0xa5c6c0`、`0xa5d7a2`、`0xa5da9e`）要求 `0x44..0x49` 全支持。
   - `0xa5bd24`：Sony 走 **`0xa5c5f2 -> 0x406238` (`cmd 0x49`)** 保留第 4 参数；第三方退回 **`0xa5c5c8 -> 0xa5c366` (`cmd 0x3c`)** 丢弃第 4 参数并延迟至 VSync 边界。
   - `0xa5d7a2`（被 `0xa4a9de` 调用）：Sony 走异步 `0xa5c6ea`；第三方退回同步队列 `0xa5c366`。
   - `0xa5bda6` 完成状态机：Sony 在 `0xa5be82..0xa5be92` 检查 `support[0x49]==1 && 0xa9125c()==1` 实现 1 拍即时完成（`state=3`）；第三方被迫依赖 2-bit seq 匹配或 13-tick 停转超时（`0xa5be9a`）。
4. **最大镜头驱动频率协商 (`cmd 0x5f`, `LENS_DRIVE_FREQUENCY_A`)**：
   - `0x404a6c` 检查 `proto >= 5 && support[0x5f] == 1`，由 `0xa8dd8e` 按 `P[0x176..0x177] * 1000 / 16` 计算目标频率并经 `0x406238` 发送。`Z=1` 遭 `z_mask` + `0xa99352` 双重封禁。
5. **连拍 AF 同步 (`cmd 0x4a`)**：
   - `0xa98b6c`（13 处）与 `0xa98ba4`（6 处）被 `z_mask` 强制封禁。

### 阶段 7–9：AP ↔ CP 通信链路 (`STATIC_CONFIRMED`)
继承并复核 `a7c2-qemu/report/af-request-completion-frontier.md` 与 Phase 1–5 成果：
- **AP → CP**：
  - `appFw.so 0x3539574` (`set_focus_drive`) → 12B type-5 IPC 消息，**`cmd = 0x4020`, `SID = 0x90030001`**（异步触发，不阻塞 AP UI 线程）。
  - `appFw.so 0x353f04c` (`set_eye_af_mode`) → **`cmd = 0x4102`, `SID = 0x90030001`**。
- **CP → AP**：
  - **`cmd = 0x2004`, `SID = 0x90030001 -> 0x80020002`**（`cpapp-b.bin 0x8d4c88` 生产，`appFw.so 0x3532960` 消费）：offset `+8` 传递合焦锁态 `AF_LOCKSTATE_{CLEAR, CMP, ALERT, UNFOCUSING, FOCUSING}`。
  - **`cmd = 0x2044`**：向 AP 上报 31 项镜头能力属性（其中 `0x1639` 高速光圈、`0x0127` 变焦环方向、`0x0335` 受 `Z=1` 清零；`0x2779` 呼吸补偿由 `0xa91da8` 直接判断 `LensModelID < 0xC000`）。
  - **`cmd = 0x20a4`**：呼吸补偿数据就绪通知（受 `0x407a14` type `0x0d` + `0xa91da8` 双重门控）。

---

## 3. 八项差异化控制机制核查汇总

| 检查项 | 是否存在第三方差异化？ | 触发条件 | 实际下游作用 | 证据等级 |
|---|---|---|---|---|
| **Sony 专属控制路径** | **是** | `Z=0` (`0xa98fe8`) → `normal_mask` + 未清洗 `P[0x15a..178]` | 独占 `cmd 0x41..0x4a/0x5f` 异步子 VSync 通道（95 处直接调用点）与 `0xFFFF` 全量程 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **第三方镜头降级控制路径** | **是** | `Z=1` → `z_mask` + `0xa99352` + `0xa99082` + `0xa9951c` | 强制降级回同步 VSync 队列 (`cmd 0x1d/0x1f/0x3c`)、`0x7FFF` 限幅与精简遥测 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **不同的对焦控制周期** | **是（通信周期层）** | `z_mask` 封禁 `0x41..0x49` & `0x5f` | 索尼可在子 VSync 异步派发与高频采样（虚拟总线 2 ticks vs 32 ticks）；第三方锁死 1×/VSync 同步队列 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **不同的马达速度/加速度限制** | **部分存在** | `z_mask` 封禁 `0x49`/`0x5f`；`0xa99352` 清 `P[0x176..177]`；`0xa99082` 覆写 `cmd 0x08` | 无法协商高驱动频率 (`cmd 0x5f`)、丢失 `cmd 0x49` 第 4 参数与 `cmd 0x08` 原生机械时序表；未发现单独写死第三方限速常数 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **不同的控制器增益** | **未发现直接证据** | — | `[0x19f2ecc+0x1c]` 灵敏度系数保留；全 AF 段未见第三方 ID 专属增益表 | `STATIC_CONFIRMED`（反证） |
| **不同的预测对焦策略** | **间接影响** | `0x41/0x42` PosCycle 被封 + `DividedInfo` Camcurve(`0x09/0x10`) 被封 | `predictFcPos` 算法本身无第三方分支，但缺少子 VSync 高频位置样本与 Camcurve 标定数据会降低动态输入分辨率 | `STATIC_CONFIRMED`（算法同源）/ `HYPOTHESIS`（实拍追踪精度影响） |
| **不同的反馈数据过滤策略** | **是** | `Z=1` 触发 `0xa9940e` (`cmd 0x05`) & `0xa9951c` (`cmd 0x06`) | 每 VSync 抹除 `cmd 0x06` field `0x41[2..3]`、`0x41[4]` bits[6:5] (`0xa5f958`)、`0x42[3..6]`、`0x43[0]`、`0x44` 等 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **AF-C 连拍特殊同步限制** | **是** | `z_mask` 封禁 `cmd 0x4a` (`0xa98b6c` 13 处 / `0xa98ba4` 6 处) + 同步队列阻塞 | 禁用异步连拍 AF 同步指令 `cmd 0x4a`（同时 `cmd 0x51..0x53` 高速光圈驱动力传输被封，影响连拍收光圈/对焦协同） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
