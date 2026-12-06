# Sony A7C II (2.01) LIF 协议与 AF-C 字段数据库

> **固件基线**：`ILCE-7CM2` 官方 `2.01 ALLLANG`  
> **目标模块**：`cpapp-b.bin`（装载基址 `0x108000`，SHA256 `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`）  
> **严谨性声明**：本文档严格区分已通过机器指令交叉确认的字段与尚未确认语义的字节。**任何未通过下游消费者代码确认语义的字段均明确标注为 `UNIDENTIFIED / NOT_VERIFIED`，绝不臆断标记为对焦遥测。**

---

## 1. LIF 物理帧格式与顶层命令表 (`STATIC_CONFIRMED`)

- **总线封装**（继承自 `a7c2-qemu/report/lif-runtime-input-contract/` 并由 `virtual_lens.py` 验证）：
  - `[0xF0, LE16(len), flags, opaque, payload..., LE16(checksum), 0x55]`
  - `checksum = sum(frame[1 : 3 + len]) & 0xFFFF`
- **顶层命令表**：指针 `0x1107030 -> 0x120553c`，结构体 `{u16 cmd, u16 tx_len, u16 rx_len}`，覆盖 `cmd 0x00..0x63` 共 100 条命令。
- **传输通道分化（AF-C 性能最关键分层）**：
  1. **即时异步通道 `0x406238`**（子 VSync 立即发送，由 `cmd 0x41..0x4a`、`0x5f` 等现代命令使用）
  2. **VSync 同步队列 `0xa5c366`**（15 字节队列 `0xa5c366 -> 0x3e9584 -> 0xa5c422 -> 0x405eec(3) -> 0xa91e54 -> 0xa910a8(2) -> UART1/DMA1`，按 VSync 节拍串行派发，由旧版 `cmd 0x1d/0x1f/0x3c` 使用）

---

## 2. 核心 LIF 命令数据库（初始化 / 遥测 / 对焦驱动 / 伺服同步）

| Cmd | 名称 / 语义 | 方向 | TX / RX 长度 | 发送条件与频率 | 消费者 / 处理函数 | 异常响应处理 | 是否受镜头身份 (`Z-Flag`) 影响 | 证据等级 |
|---|---|---|---|---|---|---|---|---|
| `0x01` | 镜头支持命令位图 | CP↔Lens | 1B / 13B | 挂载初始化一次 | `0x404de0` 过滤后写入 `support[0..99]@0x1719e40` | 校验失败重试初始化 | **直接受影响**：`Z=1` 切换至 `z_mask@0x404e68`，强清 32 条命令 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x05` | VSync 动态遥测包 A | Lens→CP | 变长 (max 225B) | 每 VSync（由 `cmd 0x0a` 位图裁剪） | `0x4056ec -> 0xa9940e`（清洗）→ `0x136000..0x1361f1`（解包至 `0x25e1d6c` 环形缓冲） | `0xa9038c` 返回 `!=1` 则跳过本帧解包 | **直接受影响**：`0xa92002` 阻断 4 字段；`0xa9940e` 清洗 7 字段 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x06` | VSync 动态遥测包 B（核心对焦反馈） | Lens→CP | 变长 (max 128B) | 每 VSync（由 `cmd 0x0a` 位图裁剪） | `0x4057a0 -> 0xa9951c`（清洗）→ `0x1361f2..0x136640`（更新 `[0x19f2ecc]` 实时对焦状态） | `0xa9038c` 返回 `!=1` 则跳过本帧更新 | **直接受影响**：`0xa92176` 阻断 3 字段；`0xa9951c` 清洗 5 字段 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x07` | 镜头身份与基础属性 | CP↔Lens | 4B / 64B | 挂载初始化一次 | `0x40b9d4` 读 `u16LE(+0x0a)` 调 `0xa98fe8(LensModelID)`；`0x40ba00 -> 0xa99036` | 失败则判定挂载异常 | **身份源头 + 清洗**：提供 `LensModelID`；`Z=1` 清洗 `+1..+2/+8/+9/+0xc..0x22` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x08` | 镜头机械/对焦/光学参数表 | CP↔Lens | 4B / 204B | 挂载初始化一次 | 拷贝至 `P[0x44..0x10f]`；`0x40ad2e -> 0xa99082` | 失败中止初始化 | **重度受影响**：`Z=1` 掩码 `P[0x51..0x54]`（清 `P[0x51] bit 5`）并覆写 `P[0x64..0x10d]` 共 170B | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x09` | 扩展初始化状态 | CP↔Lens | 4B / 16B | 挂载初始化一次 | `0x40bb06 -> 0xa99392` | 失败降级基础模式 | **受影响**：`Z=1` 对 `buf[1..3]` 掩码 `0x800270` 并清零 `buf[4..7, 10..11]` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x0a`** | **VSync 动态遥测字段选择位图** | **CP→Lens** | **17B** (cmd + 8B `0x05` + 8B `0x06`) / 4B | 挂载完成/模式切换时配置 | `0xa91e96` 构建并写 `[0x1b1aa12..0x1b1aa21]`，`0xa923d0` 快照至 `[0x1b1aa23..0x1b1aa32]` | 镜头不支持则仅回基础字段 | **双重封锁**：`0xa92002` & `0xa92176` 直接跳过 7 个字段 + `0xa99352`/`z_mask` 清零上游能力位 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x1d` | 旧版同步对焦位置驱动 | CP→Lens | 4B+ / sync | `support[0x43]==0` 时每 VSync 队列发送 | `0xa5d830` 回退至 `0x3e9b9c -> 0xa5c366` | 依赖 VSync 状态回报 | **被动降级目标**：`Z=1` 封禁 `0x43` 后全部位置驱动被迫退回此路径 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x1f` | 旧版同步对焦搜索/停止 | CP→Lens | 8B / sync | `0xa98b02()==0` 时经同步队列发送 | `0xa5c6c0` / `0xa5d7a2` 回退至 `0xa5c366` | VSync 超时重试 | **被动降级目标**：`Z=1` 封禁 `0x44..0x49` 导致降级 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x28` | `LENS_EC` 36B 曝光/光圈状态包 | Lens→CP | 36B | 周期/曝光同步 | `0xa86e30`（含调用点 **`0xa86e62`** → `0xa993ca`）→ 写入 `0x1ac09f6` 28B 环 | 无数据则沿用上帧 | **直接受影响（单锁）**：`Z=1` 强置 `buf[9] bit0=1`、清零 `buf[0x18..0x20]` (9B) & `buf[0x23]` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x35` | `LENS_EC` 40B 曝光/光圈状态包 | Lens→CP | 40B | 周期/曝光同步 | `0xa86ca6`（含调用点 **`0xa86cea`** → `0xa993f4`）→ 写入 `0x1ac09f6` & `0x1ac0aca` | 无数据则沿用上帧 | **直接受影响（单锁）**：`Z=1` 强置 `buf[9] bit0=1`、清零 `buf[0x24..0x27]` (4B) | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x3a/0x3b` | `DividedInfo` 分片数据请求/传输 | CP↔Lens | 变长分片 | 初始化/变焦按需下载 | `0x407a14` 门控全部 6 个 RTTI 子类（Camcurve/Breathing/SteadyShot/Eclipse/Iris/Fno） | 尺寸超限报 `datasize is over` | **直接受影响**：`Z=1` 掩码 `0x407a60` 仅放行 `type 0x00`，封禁 `0x01..0xFF` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x3c` | 旧版同步对焦速度驱动 (`MoveFcVel`) | CP→Lens | 5B / sync | `support[0x49]==0` 时 VSync 队列发送 | `0xa5bd24` 回退至 `0xa5c5c8 -> 0xa5c366`；`0xa5bda6` 监控完成 | 依赖 2-bit seq 匹配或 13-tick 停转超时 | **被动降级目标**：`Z=1` 封禁 `0x49` 后退回，丢弃第 4 参数且无快速完成 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x3d` | 镜头扩展能力位与 DividedInfo 位图 | CP↔Lens | 4B / 64B | 挂载初始化一次 | 拷贝至 `P[0x139..0x178]`；`0x40afba -> 0xa99352` | 缺失按旧镜处理 | **重度受影响**：`Z=1` 掩码 `P[0x15a..15b]&=0x0c01`，全清 `P[0x15c..0x178]` (29B) | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x41`** | **Send Pos Cycle（子 VSync 高频位置回报配置）** | **CP→Lens** | **4B / 4B** | `0xa98ace()==1` 时异步发送 (`0xa5f0c6 -> 0x3eae54`) | `0xa98ace`（全 CP **44 处调用方**）；`0xa5f664` 选 `div=4, interval=1(6索尼镜)/2(其他)` | 错误记录 `PosCycleSendError` | **直接封禁**：`z_mask` 强制 `support[0x41]=0`；`P[0x162] bit 1` 被 `0xa99352` 清零 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x42`** | **子 VSync 位置周期回报配对命令** | **Lens→CP** | 异步回传 | 与 `0x41` 配对启用 | `0xa98ace` 同时要求 `support[0x41]==1 && support[0x42]==1` | 缺帧回退主 VSync 位置 | **直接封禁**：`z_mask` 强制 `support[0x42]=0` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x43`** | **Async `BL:MOVE_FC`（异步对焦位置驱动 v2）** | **CP→Lens** | **12B / 8B** | `support[0x43]==1 && 0xa9125c()==1` 即时异步派发 | `0xa5d830` 等 5 处 + `0xa98b88` 4 处 → `0x3e9c20 -> 0x3eb5b8 -> 0x406238`，回调 `0x3eb620` | 失败由回调上报状态 | **直接封禁**：`z_mask` 强制 `support[0x43]=0`；扩展参数位 `P[0x162] bit 0` 被 `0xa99352` 清零 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x44..0x48`** | **AsyncBL 异步伺服套件（时间同步/搜索/停止/状态）** | **CP↔Lens** | `0x45`: 20B/4B; `0x46`: 4B/4B | `0xa98b02()` 要求 `0x44..0x49` 全为 1 | `0xa98b02`（**19 处调用方**含 `0x1365e6/620`, `0xa4a976`, `0xa5c6c0`, `0xa5d7a2`, `0xa5da9e`） | 降级至同步队列 `0xa5c366` | **直接封禁**：`z_mask` 全部清零 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x49`** | **AsyncBL `MoveFcVel2`（异步对焦速度驱动 v2）** | **CP→Lens** | **8B / 4B** | `support[0x49]==1 && 0xa9125c()==1` 即时异步派发 | `0xa5bd24 -> 0xa5c5f2 -> 0xa5f05e -> 0x406238`，回调 `0xa5f082`；`0xa5be82` 快速完成 | 回调异常触发重试 | **直接封禁**：`z_mask` 强制 `support[0x49]=0`，强制退回 `cmd 0x3c` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x4a`** | **AsyncBL 扩展伺服/连拍同步** | **CP↔Lens** | 异步 | `0xa98b6c` (13 处) & `0xa98ba4` (6 处) | `0x3eb6dc` 等 19 处 AF/连拍协同调用点 | 回退传统同步 | **直接封禁**：`z_mask` 强制 `support[0x4a]=0` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x50` | 变长 `LENS_EC` 新版状态包 | Lens→CP | 变长 | `support[0x50]==1` 时取代 `0x28/0x35` | `0xa86a68 -> 0xa86fa4` | 回退 `0x28/0x35` | **直接封禁**：`z_mask` 强制 `support[0x50]=0` | `STATIC_CONFIRMED` |
| `0x5a` | v2 扩展能力协商 | CP↔Lens | 变长 | `support[0x5a]==1` | `0xa95bde` 等 8 处 + `0xa92182`（`cmd 0x06` field `0x48` 使能条件） | 跳过扩展字段 | **直接封禁**：`z_mask` 强制 `support[0x5a]=0` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x5f`** | **`LENS_DRIVE_FREQUENCY_A`（高速驱动频率协商）** | **CP→Lens** | **8B / 4B** | `proto>=5 && support[0x5f]==1` 且目标频率非零变更时 | `0x404a6c -> 0x406238`，频率由 `0xa8dd8e` 按 `P[0x176..0x177] * 1000 / 16` 计算 | 发送失败打印日志 | **双重封禁**：`z_mask` 清 `support[0x5f]` + `0xa99352` 清 `P[0x176..0x177]` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |

---

## 3. `cmd 0x0a` 位图布局与 `cmd 0x05` / `cmd 0x06` 全部 39 字段逐项语义表

`cmd 0x0a` 载荷共 17 字节：`byte[0] = 0x0a`，`byte[1..8]` 对应 `cmd 0x05` 字段 `0x00..0x1b`（位 `fid` 位于 `byte[1 + (fid >> 3)]` 的 `bit (fid & 7)`），`byte[9..16]` 对应 `cmd 0x06` 字段 `0x40..0x4a`（位 `fid - 0x40` 位于 `byte[9 + ((fid - 0x40) >> 3)]`）。

### 3.1 `cmd 0x05`（ROM Schema `0x1206dfd`，28 字段，最大 225B）

| Field | 长度 | `cmd 0x0a` 字节/位 | `0x136000` 写入环形缓冲 `0x25e1d6c` 偏移 | 已确认语义 / 单位 | 下游消费者 | `Z=1` 影响（`0xa92002` / `0xa9940e`） | 证据等级 |
|---|---|---|---|---|---|---|---|
| `0x00` | 8B | `r4[1] bit 0` | `+0x6e..0x75` (4×`u16`) | 镜头状态/基础光学 4×`u16`（具体物理单位 `UNIDENTIFIED`） | `0x136188` | 保留 | `STATIC_CONFIRMED`（结构）/ `NOT_VERIFIED`（单位） |
| `0x01` | 1B | `r4[1] bit 1` | 未直接进 `0x25e1d6c` | `UNIDENTIFIED` | 其他子系统 | 保留 | `NOT_VERIFIED` |
| `0x02` | 8B | `r4[1] bit 2` | 未直接进 `0x25e1d6c` | `UNIDENTIFIED` | 其他子系统 | 保留 | `NOT_VERIFIED` |
| `0x03` | 3B | `r4[1] bit 3` | 未直接进 `0x25e1d6c` | 含位标志 byte[2]（具体位义 `UNIDENTIFIED`） | 未知 | `0xa9940e`: `buf[2] &= 0xc1` | `STATIC_CONFIRMED`（掩码）/ `NOT_VERIFIED`（语义） |
| `0x04` | 10B | `r4[1] bit 4` | `+0x10..0x19` → `[0x19f2ecc +0x0c/+0x0e/+0x10/+0x12/+0x14]` | **光学/变焦/对焦辅助位置组**（`u16[0] -> +0x0c`，`u8[3] -> +0x14`，`u16[4] -> +0x10`，`u16[6] -> +0x12`，`u16[8] -> +0x0e`） | `0x135cec/dba`, `0x3e3e70`, `0xa4d342`, `0xa5f920` | `0xa9940e`: `buf[2] &= 0xe0` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x05` | 28B | `r4[1] bit 5` | `+0x76..0x91` | 扩展光学/防抖/镜头状态块（后半区段语义 `UNIDENTIFIED`） | `0x1361d8` | `0xa9940e`: 清零 `buf[0x0e..0x17]` (10B) & `buf[0x1a..0x1b]` (2B) | `STATIC_CONFIRMED`（清洗）/ `NOT_VERIFIED`（子字段） |
| `0x06` | 2B | `r4[1] bit 6` | 未直接进 `0x25e1d6c` | `UNIDENTIFIED` | 未知 | 保留 | `NOT_VERIFIED` |
| `0x07` | 6B | `r4[1] bit 7` | 未直接进 `0x25e1d6c` | 含 24-bit 位图 `buf[2..4]`（语义 `UNIDENTIFIED`） | 未知 | `0xa9940e`: `u24(buf[2..4]) &= 0x7b8003` | `STATIC_CONFIRMED`（掩码）/ `NOT_VERIFIED`（语义） |
| `0x08` | 1B | `r4[2] bit 0` | `+0x1a` → `[0x1b188dc]` bits[3:0] | **镜头运行状态标志位**（bits 0,1,4,5 解包至 `0x1b188dc`） | `0x13605c`, `0x136444..0x13645e` | `0xa9940e`: `buf[0] &= 0x33`（保留 0,1,4,5，抹 2,3,6,7） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x09` | 2B | `r4[2] bit 1` | `+0x1b..0x1c` | **仅当 `support[0x43]==0` 时在 `0xa91ff2` 请求的旧版兼容字段**（具体单位 `UNIDENTIFIED`） | `0x136078`, `0xa91ff2` | `0xa9940e`: 2 字节全清零！ | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x0a` | 8B | `r4[2] bit 2` | 未直接进 `0x25e1d6c` | 仅当 `support[0x43]==0` 时在 `0xa91ff2` 请求（`UNIDENTIFIED`） | `0xa91ff2` | `Z=1` 因 `0x43=0` 反被置位请求 | `STATIC_CONFIRMED` |
| `0x0b`..`0x0d` | 各 6B | `r4[2] bits 3..5` | `+0x1d..0x2e` | 三组 6B 状态/光学字段（精确物理单位 `UNIDENTIFIED`） | `0x136098/d8/118` | 保留 | `STATIC_CONFIRMED`（偏移）/ `NOT_VERIFIED`（单位） |
| `0x0e`..`0x11` | 1/6/3/3B | `r4[2] bits 6..7`, `r4[3] bits 0..1` | 未直接进 `0x25e1d6c` | `UNIDENTIFIED` | 其他子系统 | `0x0f/0x10/0x11` 由 `P[0x161] bit 5` & `0xa981f4` 控制 | `NOT_VERIFIED` |
| **`0x12`** | **4B** | **`r4[3] bit 2`** | **`+0x5a..0x5d` → `[0x19f2ecc +0x4c/+0x4e]` (2×`u16`)** | **受 `0xa92002` 门控的双 `u16` 字段**（进入实时对焦状态结构体 `+0x4c/+0x4e` 及 `0x407236`；确切物理量纲 `HYPOTHESIS / NOT_VERIFIED`） | `0x136158`, `0x136434..0x136440`, `0x407236` | **双锁屏蔽**：`0xa92002` 跳过 + `0xa99352` 清零 `P[0x15b] bit 4` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x13`** | **4B** | **`r4[3] bit 3`** | 未进 `0x25e1d6c` | **19 点畸变校正实时参数** | `0xab6520`, `0x41e9f0` | **双锁屏蔽**：`0xa92002` 跳过 + `0xa99352` 清零 `P[0x15b] bit 7` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x14`** | **4B** | **`r4[3] bit 4`** | 未进 `0x25e1d6c` | 写入 `[0x1a03a18]`（关联 `P[0x15c] bit 5`；具体量纲 `UNIDENTIFIED`） | `0xa8db14` | **双锁屏蔽**：`0xa92002` 跳过 + `0xa99352` 清零 `P[0x15c] bit 5` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x15`..`0x17` | 8/36/40B | `r4[3] bits 5..7` | 未进 `0x25e1d6c` | `0x16` 由 `P[0x15a..15d]` 最高位 (`P[0x15d] bit 7`) 控制；`0x17` 由 `P[0x161] bit 5` 控制（`UNIDENTIFIED`） | `0xa92130`, `0xa91fae` | `0x16/0x17` 因 `0xa99352` 清零 `P[0x15d]/P[0x161]` 被间接关闭 | `STATIC_CONFIRMED`（门控）/ `NOT_VERIFIED`（语义） |
| **`0x18`** | **8B** | **`r4[4] bit 0`** | 未进 `0x25e1d6c` | 扩展遥测 8B（物理含义 `UNIDENTIFIED`） | 未知 | **三重封锁**：`0xa92002` 跳过 + `0xa99352` 清 `P[0x161] bit 6` + `0xa994f8` 全清 8B | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x19`..`0x1b` | 4/6/3B | `r4[4] bits 1..3` | 未进 `0x25e1d6c` | 由 `P[0x161] bit 5` 在 `0xa91fb2`/`0xa91fe6` 置位（`UNIDENTIFIED`） | 未知 | 因 `0xa99352` 清零 `P[0x161]` 被间接关闭 | `STATIC_CONFIRMED`（门控）/ `NOT_VERIFIED`（语义） |

### 3.2 `cmd 0x06`（ROM Schema `0x1206e7f`，11 字段 `0x40..0x4a`，最大 128B — **核心 AF-C 对焦遥测包**）

| Field | 长度 | `cmd 0x0a` 字节/位 | `0x25e1d6c` 偏移 | 已确认语义 / 字节位布局 / 单位 | 下游消费者 | `Z=1` 影响（`0xa92176` / `0xa9951c` / `0xa99082`） | 证据等级 |
|---|---|---|---|---|---|---|---|
| `0x40` | 2B | `r4[9] bit 0` | `+0x2f..0x30` | **镜头对焦/控制状态位图**：byte0 bit6 (`0xa5f97a`), bit5 (`0xa5f99c`); byte1 bit1 (`0xa5f9be`), bit2 (`0xa5f9e0`) | `0x136228`, `0xa5f97a..0xa5f9e0` | `0xa9951c`: `u16 &= 0x067f`（抹除 bit7 及 byte1 bits 7:3, 0） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x41`** | **11B** | **`r4[9] bit 1`** | **`+0x31..0x3b`** | **核心对焦位置与限位遥测**（单位：镜头编码器步数 `u16`）：<br>- `[0..1]` → `[0x19f2ecc+0x00/+0x02]`：**当前实际焦点位置 (`CurrentFcPos`)**<br>- `[2..3]` → `[0x19f2ecc+0x04]`：**次级对焦编码位置**<br>- `[4]` bits[6:5]：`0xa5f958` 读取（2-bit 驱动/状态位）<br>- `[5..6]` → `[0x19f2ecc+0x30]`：**焦点近端限位 (`NearLimit`)**<br>- `[7..8]` → `[0x19f2ecc+0x2c]`：**焦点远端限位 (`FarLimit`)**<br>- `[9..10]` → `[0x19f2ecc+0x3c]`：**参考/标定焦点位置 (`RefPos`)** | `0x136246`, `0x136460..0x136522`, `0xa5bdfa/e10/e38`, `0xa5ec68`, `0xa5f958`, `0xa60ed0/f98` | `0xa9951c` **每帧抹除 `[2..3]=0`（清空 `[0x19f2ecc+0x04]`）且 `[4]&=0x10`（抹除 `0xa5f958` bits[6:5]）**；保留 `[0..1]` 主位置与 `[5..10]` 限位 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x42`** | **9B** | **`r4[9] bit 2`** | **`+0x3c..0x44`** | **对焦灵敏度 / 失焦换算系数 (`FcSensitivity`)**：<br>- `[0..1]` (`<<1`) → `[0x19f2ecc+0x1c/+0x1e]`：失焦量↔马达步数换算核心系数<br>- `[2]` → `[0x19f2ecc+0x20]`：模式字节<br>- `[3..6]`：`UNIDENTIFIED` (4B)<br>- `[7..8]` → `[0x19f2ecc+0x22]`：辅助参数 (`0xa5123a`) | `0x3e48fc/956/abc/b1c`, `0x3e980e`, `0xa4aa7c/b12`, `0xa5a854`, `0xa5e96c/b04/c54`, `0xa5123a` | `0xa9951c`: **清零 `[3..6]` (4B)**；保留灵敏度 `[0..1]`、`[2]`、`[7..8]` | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x43`** | **4B** | **`r4[9] bit 3`** | **`+0x45..0x48`** | **对焦马达运动/完成状态**：<br>- `[0]`：`UNIDENTIFIED`<br>- `[1..2]`：`UNIDENTIFIED`<br>- `[3]` bits[6:4]：`ubfx r4, [rec+0x48], #4, #3`（`0`=空闲、`1`=运动中、`2`=到位、`3`=限位/完成） | `0x136286`, `0x136588..0x136640`, `0xa5bda6` | `0xa9951c`: **`[0]=0`，`[3] &= 0x73`**（保留马达状态 bits[6:4] 与 bits[1:0]，剥离 bits 7,3,2） | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x44` | 6B | `r4[9] bit 4` | `+0x49..0x4e` | 畸变/镜头扩展状态（`0xa92144` 在 `mount==5 \|\| support[0x43]==0` 时置位；子字节 `UNIDENTIFIED`） | `0x1362bc` | `0xa9951c`: **全部 6 字节清零** | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| `0x45` | 7B | `r4[9] bit 5` | `+0x4f..0x55` → `[0x19f2ecc+0x24..0x2a]` | 7 字节光学/状态字段（各子字节精确单位 `UNIDENTIFIED`） | `0x1362fc`, `0x136546..0x13657a` | 保留 | `STATIC_CONFIRMED`（路径）/ `NOT_VERIFIED`（单位） |
| `0x46` | 45B | `r4[9] bit 6` | 未在 `0x136000` 解包 | `UNIDENTIFIED`（`0xa91e96` 未默认置位） | 未知 | 未请求 | `NOT_VERIFIED` |
| **`0x47`** | **4B** | **`r4[9] bit 7`** | **`+0x56..0x59` → `[0x19f2ecc+0x34/+0x38]`** | **动态对焦端位限幅 (2×`u16`)**：`0x1364c0` 用 `min(FarLimit, u16[+0x58])` 与 `max(NearLimit, u16[+0x56])` 动态夹紧焦点行程（仅 `mount==4` 在 `0xa92158` 请求且需 `P[0x51] bit 5 == 1`） | `0x13631c`, `0x1364c0..0x1364fa` | **`0xa99082` 清零 `P[0x51] bit 5`**，彻底关闭该字段请求与消费 | `STATIC_CONFIRMED`, `EMULATION_CONFIRMED` |
| **`0x48`** | **8B** | **`r4[10] bit 0`** | **`+0x5e..0x65` (4×`u16`)** | 受 `0xa92176` & `support[0x5a]` 门控的 4×`u16` 遥测（具体物理单位 `UNIDENTIFIED`） | `0x13634c`, `0x137812..0x13781e` | **双锁屏蔽**：`0xa92176` 跳过 + `z_mask` 清零 `support[0x5a]` | `STATIC_CONFIRMED`（门控与布局）/ `NOT_VERIFIED`（物理单位） |
| **`0x49`** | **8B** | **`r4[10] bit 1`** | **`+0x66..0x6d` (4×`u16`)** | 受 `0xa92176` & `P[0x15d] bit 4` 门控的 4×`u16` 遥测（具体物理单位 `UNIDENTIFIED`） | `0x13639c`, `0x137822..0x13783c` | **双锁屏蔽**：`0xa92176` 跳过 + `0xa99352` 清零 `P[0x15d] bit 4` | `STATIC_CONFIRMED`（门控与布局）/ `NOT_VERIFIED`（物理单位） |
| **`0x4a`** | **24B** | **`r4[10] bit 2`** | 未在 `0x136000` 解包 | 受 `0xa92176` & `P[0x15d] bit 5` 门控的 24B 遥测（`UNIDENTIFIED`） | 其他子系统 | **双锁屏蔽**：`0xa92176` 跳过 + `0xa99352` 清零 `P[0x15d] bit 5` | `STATIC_CONFIRMED`（门控）/ `NOT_VERIFIED`（语义） |

---

## 4. `cmd 0x43` (`BL:MOVE_FC`) 12 字节异步对焦载荷精确位布局 (`STATIC_CONFIRMED`, `EMULATION_CONFIRMED`)

基于 `0x3e9c20..0x3e9d06` 原始 Thumb-2 反汇编与仿真验证：

| 偏移 | 长度 | 含义 | 来源与门控 |
|---|---|---|---|
| `+0x00` | 1B | 命令号 `0x43` | 常量 `movs r0, #0x43` |
| `+0x01` | 1B | 保留/状态 `0x00` | 清零 |
| `+0x02..+0x03` | 2B | **目标焦点位置 (`LE16`)** | 经 `0xa4adee` 限幅（`P[0x160] bit 7 == 0` 时截断于 `0x7FFF`，为 `1` 时支持 `0xFFFF`） |
| `+0x04..+0x05` | 2B | 速度/驱动参数 (`LE16`) | 调用参数 `r1` |
| `+0x06` | 1B | 驱动模式字节 | 调用参数 `r2` |
| `+0x07..+0x08` | 2B | 控制标志字 (`r4` / `[sp+0xb..0xc]`) | 打包 `r3[1:0]`, `arg[+0x10][1:0]<<12`, `arg[+0x14][2:0]<<9`, `arg[+0x18][1:0]<<4`, `arg[+0x1c]<<6`；当 `P[0x162] bit 0 == 1` 且 `proto >= 2` 时 **`0x3e9cec` 置位 `bit 15` (`0x8000`)** |
| `+0x09` | 1B | 实时控制序号/标志 `[0x1b187ea]` | `ldrb r0, [0x1b187ea]` |
| `+0x0a..+0x0b` | 2B | **扩展 16-bit 对焦参数** | **仅当 `P[0x162] bit 0 == 1` (`0x3e9cd4`) 时写入**；`Z=1` 因 `0xa99352` 清零 `P[0x162]` 恒为 `0x0000` |

---

## 5. 需求关注遥测字段核查清单

| 目标字段 | LIF 对应位置 | 状态 | 说明 |
|---|---|---|---|
| **实际焦点位置** | `cmd 0x06` field `0x41[0..1]` → `[0x19f2ecc+0x00]` | `STATIC_CONFIRMED` | 第三方保留（主位置）；次级编码位置 `0x41[2..3]` 被 `0xa9951c` 清零 |
| **目标焦点位置** | TX: `cmd 0x43[2..3]` / `cmd 0x1d[2..3]` | `STATIC_CONFIRMED` | `Z=1` 因 `P[0x160] bit 7 = 0` 被 `0xa4adee/e1a` 截断至 `0x7FFF` |
| **马达速度与加速度** | TX: `cmd 0x49` / `cmd 0x3c` 速度与方向；`cmd 0x43[4..5]`；`cmd 0x5f` 最大驱动频率 | `STATIC_CONFIRMED` | `Z=1` 封禁 `0x49`/`0x43`/`0x5f` 且丢弃 `0x49` 第 4 参数与 `P[0x176..177]`；加速度专用回报字段在 `cmd 0x05/0x06` 中 `NOT_VERIFIED` |
| **镜头运动状态** | `cmd 0x06` field `0x43[3]` bits[6:4] (`0..3`) | `STATIC_CONFIRMED` | `0xa9951c` 通过 `&= 0x73` 保留了 bits[6:4]，但剥离了 bits 7,3,2 与 `[0]` |
| **对焦完成状态** | `cmd 0x06` field `0x43[3]` bits[6:4] + `0xa90f00` 异步队列 + `0xa5bda6` (`0xa5be82`) | `STATIC_CONFIRMED` | `Z=1` 封禁 `0x44..0x49` 后禁用异步队列与 `0xa5be82` 快速完成，被迫等待 2-bit seq 或停转超时 |
| **镜头响应延迟** | `cmd 0x08` 机械表 `P[0x64..0x10d]` + 子 VSync `PosCycle` (`0x41/0x42`) | `STATIC_CONFIRMED`（路径）/ `HYPOTHESIS`（精确字段索引） | `Z=1` 覆写 `cmd 0x08` 170B 并封禁 `cmd 0x41/0x42` 子 VSync 高频位置采样 |
| **时间戳** | `0x136222` 写 `strd r8, r6, [ring+8]`（由 `0xa9035a`/`0xa90388` 提供 VSync 计数/槽号） | `STATIC_CONFIRMED` | 为 CP 本地 VSync 计数值，非镜头侧时间戳；线缆时间戳字段 `NOT_VERIFIED` |
| **光学参数** | `cmd 0x06` field `0x42[0..1]` (`FcSensitivity` → `[0x19f2ecc+0x1c]`)、`cmd 0x05` field `0x04`、`DividedInfo` | `STATIC_CONFIRMED` | 主灵敏度保留；`DividedInfo` (Camcurve/Breathing/Eclipse v2) 被 `0x407a14` 全封 |
| **伺服同步信息** | `cmd 0x41/0x42` (`PosCycle`)、`cmd 0x4a` (连拍同步)、`cmd 0x5f` (`DriveFreq`)、`cmd 0x06` `0x41[4]` bits[6:5] (`0xa5f958`) | `STATIC_CONFIRMED` | **全部受 `Z=1` 限制**：`0x41/42/4a/5f` 被 `z_mask` 封禁，`0x41[4]` bits[6:5] 被 `0xa9951c` 抹除 |
