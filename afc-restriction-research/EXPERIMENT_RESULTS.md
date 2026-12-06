# Phase 6 受控反事实仿真实验结果报告

> **证据等级**：`EMULATION_CONFIRMED`（基于确定性 ARMv7/Thumb-2 二进制子系统仿真器 [`thumb2_emu.py`](emulator/thumb2_emu.py) 直接解码执行 `cpapp-b.bin` 2.01 原始及内存补丁机器指令，挂接有状态虚拟镜头 [`virtual_lens.py`](emulator/virtual_lens.py) 与闭环测试台 [`afc_harness.py`](emulator/afc_harness.py)）。  
> **环境透明声明**：本机（macOS）缺少完整 Linux `a7c2-qemu` 双核全系统依赖（`bwrap`/`libseccomp`/`qemu-11.1.2.tar.xz`），故构建了直接执行真实 `cpapp-b.bin` Thumb-2 机器码的子系统仿真器，仅在 RTOS/DMA/UART/libc 边界设置 HLE 钩子，**零逻辑伪造**。完整原始输出见 [`experiment_results.json`](emulator/experiment_results.json)。  
> **虚拟时间声明**：表格中的 `VelTk`、`CycTk` 为**虚拟总线节拍（1 VSync = 16 virtual sub-ticks）**，仅反映异步即时派发 vs VSync 同步排队的相对时序结构，**严禁直接换算为真机毫秒数或实拍合焦率**。

---

## 1. 18 组单变量反事实实验总表

每组实验严格仅改变 **1 个自变量**（`E34` 为验证推荐最小双补丁组合，`Fault_*` 为异常注入测试），每组真实执行 **6,700 – 8,500 条 `cpapp-b.bin` Thumb-2 指令**、追踪 **380 – 455 次函数调用**。

| 实验组 | 唯一变量变化 | `Z` | 高阶命令数 (`>=0x41`) | `0x41` PosCycle | `0x43` AsyncMove | `0x49` AsyncVel | `0x5F` DriveFreq | `0xa4adee` 目标限幅 (入 `0xb800`) | `0xa5f958` Seq位 | `0xa5bda6` 完成拍 (`VelTk`) | 虚拟控制周期 (`CycTk`) | `cmd 0x0a` 字段数 (`0x05`/`0x06`) | `cmd 0x28` EC `[0x18..20]` |
|---|---|---:|---:|:---:|:---:|:---:|---:|:---:|---:|---:|---:|:---:|:---:|
| **`A_Sony_Original`** | 基线：Sony GM (`0x813c`) + Sony 能力 | `0` | `34` | **Y** | **Y** | **Y** | `480` | `0xb800` | `2` | `1` (state=3) | `2` | `23 / 9` | `INTACT` |
| **`B_Sigma_Original`** | 基线：Sigma 现代镜 (`0xC001`) + Sigma 能力 | `1` | `2` (`0x4b/4c`) | N | N (`0x1d`) | N (`0x3c`) | `-` | `0x7fff` | `0` | `15` (未快完) | `32` | `18 / 6` | `ZEROED` |
| **`C_Sigma_OnlyIDChanged`** | 保持 B 全参数，**仅改 `LensModelID` `0xC001→0x813c`** | `0` | `34` | **Y** | **Y** | **Y** | `480` | `0xb800` | `2` | `1` | `2` | `23 / 9` | `INTACT` |
| **`D_Sigma_OnlyClassChanged`** | 保持 B 全参数（保留 `0xC001`），**仅改 `ctx[0x17]=2→Z=0`** | `0` | `34` | **Y** | **Y** | **Y** | `480` | `0xb800` | `2` | `1` | `2` | `23 / 9` | `INTACT` |
| **`E1_Sigma_Patch_P1a`** | 保持 B，**仅打 `P1a`** (`0xa9200c` & `0xa9217a`) | `1` | `2` | N | N | N | `-` | `0x7fff` | `0` | `15` | `32` | **`18 / 6`** *(双锁!)* | `ZEROED` |
| **`E2_Sigma_Patch_P1b`** | 保持 B，**仅打 `P1b`** (`0xa86cf0` & `0xa86e68`) | `1` | `2` | N | N | N | `-` | `0x7fff` | `0` | `15` | `32` | `18 / 6` | **`INTACT`** |
| **`E3_Sigma_Patch_P2a`** | 保持 B，**仅打 `P2a`** (`z_mask` 4B 纯数据) | `1` | **`13`** | **Y** | **Y** | **Y** | `-` | `0x7fff` | `0` | **`1`** | **`2`** | `16 / 6` *(停发旧0x9/a)* | `ZEROED` |
| **`E4_Sigma_Patch_P2b`** | 保持 B，**仅打 `P2b`** (`0xa99352` 6B AF-C 能力) | `1` | `2` | N | N | N | `-` | **`0xb800`** | `0` | `15` | `32` | `18 / 6` | `ZEROED` |
| **`E5_Sigma_Patch_P3`** | 保持 B，**仅打 `P3`** (`0xa9951c` 8B `0x41` 反馈) | `1` | `2` | N | N | N | `-` | `0x7fff` | **`2`** | `15` | `32` | `18 / 6` | `ZEROED` |
| **`E6_Sigma_Patch_P4`** | 保持 B，**仅打 `P4`** (`0x404e26` 局部 `Z=0` 代理) | `1` | `34` | **Y** | **Y** | **Y** | `-` | `0x7fff` | `0` | `1` | `2` | `16 / 6` | `ZEROED` |
| **`E34_Sigma_Patch_P2a_P2b`** | 保持 B，**应用推荐最小组合 `P2a + P2b` (共 10B)** | `1` | **`13`** | **Y** | **Y** | **Y** | **`480`** | **`0xb800`** | `0` | **`1`** | **`2`** | `16 / 6` | `ZEROED` |
| **`F0_Legacy3P_Unpatched`** | Group F：不支持扩展能力的旧第三方镜 (`0xC002`)，未打补丁 | `1` | `2` | N | N (`0x1d`) | N (`0x3c`) | `-` | `0x7fff` | `0` | `15` | `32` | `18 / 6` | `ZEROED` |
| **`F1_Legacy3P_Patch_P2a_P2b`** | Group F 旧镜在 **`P2a + P2b`** 下运行（兼容性保护验证） | `1` | **`2`** | **N** | **N (`0x1d`)** | **N (`0x3c`)** | **`-`** | **`0x7fff`** | `0` | `15` | `32` | `18 / 6` | `ZEROED` |
| **`S1a_IdentitySwap_SonyCaps_SigmaID`** | **身份互换**：Sony 完整能力 + Sigma ID (`0xC001`) | `1` | `2` | N | N | N | `-` | `0x7fff` | `0` | `15` | `32` | `18 / 6` | `ZEROED` |
| **`S2a_CapSwap_SonyID_LegacyCaps`** | **能力位互换**：Sony ID (`0x813c`) + 旧镜最低能力位 | `0` | `2` | N | N (`0x1d`) | N (`0x3c`) | `-` | `0x7fff` | `2` | `15` | `32` | `18 / 6` | `INTACT` |
| **`A_WL_Sony_PosCycle6ID`** | 参照组：Sony 6 镜 PosCycle 白名单 (`0x8130`) | `0` | `34` | Y (`int=1`) | Y | Y | `480` | `0xb800` | `2` | `1` | `2` | `23 / 9` | `INTACT` |
| **`Fault_BadChecksum`** | 异常注入：LIF 校验和损坏 (`P2a+P2b`) | `1` | `13` | N (err) | Y (err) | Y (err) | `-` | `0xb800` | `0` | `1` | `0` | `16 / 6` | `ZEROED` |
| **`Fault_RxTimeout`** | 异常注入：LIF 接收超时 (`P2a+P2b`) | `1` | `13` | N (err) | Y (err) | Y (err) | `-` | `0xb800` | `0` | `1` | `0` | `16 / 6` | `ZEROED` |

---

## 2. 关键因果结论与反事实洞察

### 2.1 单变量因果锁定（A vs B vs C vs D vs S1a vs S2a）
1. **品牌段身份是限制的唯一充分原因**：对比 `A`、`B`、`C`、`S1a`，仅仅将 `LensModelID` 在 `0x813c` 与 `0xC001` 间切换，全部 95 处 AF-C 异步通道闸门、目标限幅、驱动频率协商、EC 状态包与遥测位图即刻在“完整异步模式”与“同步降级模式”间翻转。
2. **保留真实 `LensModelID` 即可解除全部 AF-C 限制**：`Group D` 保持 `LensModelID = 0xC001` 不变、仅改变 `Z-Flag` 分类结果后，**全部 17 项 Z-Flag 控制的 AF-C 与能力指标完全恢复至与索尼原厂 `Group A` 一致**；同时真机代码 `0xa91da8`（呼吸补偿 `0x2779`）因直接检查 `P[0x2c] < 0xC0` 仍准确返回 `0`，反证 `Group D` 未伪造真实镜头身份。
3. **原生能力检查已具备兼容安全网**：`S2a` 即使给旧能力镜头赋予索尼原厂 ID (`0x813c`, `Z=0`)，CP 仍因 `0x404e3e (cbz r2)` 与 `0xa4adee (P[0x160] bit 7 == 0)` 自动安全回退至同步 `cmd 0x1d/0x3c` 与 `0x7FFF` 限幅。

### 2.2 逐项补丁隔离效应（E1 – E6 & E34）
- **`E1` (`P1a` 单独验证) — 双锁机制实证**：仅 NOP 掉 `0xa9200c` 和 `0xa9217a` 后，分支覆盖率显示两处跳转均已消除，但 `cmd 0x0a` 位图仍为 `ffff0300000000003f00000000000000`（`18/6`），因为上游 `0xa99352` 与 `z_mask` 已将对应的 `P[0x15b..0x161]` 与 `support[0x5a]` 归零。回归测试 `test_sigma_p1a_with_upstream_caps_unlocks_all_7_cmd0a_fields` 进一步证实，一旦上游能力位保留，`P1a` 立即解锁全部 7 个字段（`0x12/13/14/18/48/49/4a`）。
- **`E2` (`P1b` 单独验证) — 单锁即时生效**：EC `cmd 0x28/0x35` 的 `buf[9]` 与 `0x1ac09f6[0x0e..0x16]` 立即完整保留，零干扰 AF-C 驱动。
- **`E3` (`P2a` 单独验证) — 纯数据 4 字节撬动 87 处异步闸门**：仅改 `z_mask[8..11]` 为 `ff 0f 00 40`，`Z-Flag` 保持 `1`、`LensModelID` 保持 `0xC001`，高阶命令数精准增至 `13` 条（`0x41..0x4c, 0x5f`），`cmd 0x41/0x43/0x49` 全部切入异步通道 `0x406238`，虚拟周期由 `32` 降至 `2`、`0xa5bda6` 由未快完降至 `1` 拍完成；且真实机器指令 `0xa91ff2` 检测到 `support[0x43]==1` 后自动停止请求旧兼容字段 `0x09/0x0a`（`cmd 0x0a` 由 `18/6` 变为 `16/6`）。
- **`E34` (`P2a + P2b` 推荐最小 10 字节组合)**：在 `E3` 基础上叠加 `P2b` 6 字节，补齐 `0xFFFF` 全量程目标（`0xb800` 不再截断）、`cmd 0x43` 扩展标志 (`ext_flag=True`) 与 `cmd 0x5f` 频率协商 (`480`)，同时保持所有非 AF-C 扩展子系统（AP `0x1639/0x2779/0x0127`、DividedInfo、EC）零越界暴露。

### 2.3 Group F 兼容性保护与异常路径验证（F0 vs F1, Fault_*）
- **`F0` 与 `F1` 完全一致**：不支持扩展协议的旧第三方镜头 (`0xC002`) 在 `P2a + P2b`（乃至全部 7 种候选补丁变体）下均保持 `0x41/43/49/5f = N`、目标限幅 `0x7FFF`、自动走同步 `0x1d/0x3c`、**0 次 NACK / 总线错误**。
- **异常注入 (`Fault_BadChecksum` / `Fault_RxTimeout`)**：`decode_lif_frame` 精确检出校验和错位与超时，CP 向上层 AP IPC `0x2004` 输出 **`AF_LOCKSTATE_ALERT`**，未引发未定义崩溃。

---

## 3. 条件分支覆盖率关键点对比（Group A vs Group B vs E34）

| 分支指令 PC | 汇编指令 | Group A (`Sony`) | Group B (`Sigma 原厂`) | Group E34 (`Sigma + P2a+P2b`) |
|---|---|---|---|---|
| `0x404e36` | `cbz r0, 0x404e3e` (`Z==0` 走 normal_mask) | taken=98, not_taken=0 | taken=0, not_taken=98 | taken=0, not_taken=98 *(仍走 z_mask!)* |
| `0xa5d84a` | `bne 0xa5d88a` (`support[0x43]!=1` 退同步) | taken=0, not_taken=1 | taken=1, not_taken=0 | **taken=0, not_taken=1** *(进异步 0x43!)* |
| `0x3e9cda` | `beq 0x3e9cf6` (`P[0x162] bit 0 == 0`) | taken=0, not_taken=1 | *(未到达)* | **taken=0, not_taken=1** *(写扩展字!)* |
| `0xa5bd56` | `bne 0xa5bd7c` (`support[0x49]!=1` 退 `0x3c`) | taken=0, not_taken=1 | taken=1, not_taken=0 | **taken=0, not_taken=1** *(进异步 0x49!)* |
| `0xa4ae06` | `it mi` (`P[0x160] bit 7 == 1 -> 0xFFFF`) | taken=2, not_taken=0 | taken=0, not_taken=2 | **taken=2, not_taken=0** *(全 16-bit!)* |
| `0xa86cf0` | `bne 0xa86cf8` (`cmd 0x35` 跳过清洗) | taken=1, not_taken=0 | taken=0, not_taken=1 | taken=0, not_taken=1 *(未越界触碰)* |
| `0xa9200c` | `bne.w 0xa92114` (`cmd 0x0a` 跳 4 字段) | taken=0, not_taken=1 | taken=1, not_taken=0 | taken=1, not_taken=0 *(未越界触碰)* |
| `0xa9217a` | `cbnz r0, 0xa921e4` (`cmd 0x0a` 跳 3 字段) | taken=0, not_taken=1 | taken=1, not_taken=0 | taken=1, not_taken=0 *(未越界触碰)* |
