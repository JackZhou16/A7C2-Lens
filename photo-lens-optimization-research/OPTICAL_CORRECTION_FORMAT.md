# Sony ILCE-7CM2 2.01 机内光学像差校正二进制格式与编解码规范

> **目标固件**：Sony `ILCE-7CM2`（A7C II）官方 `2.01 ALLLANG`
> - `cpapp-b.bin` SHA256: `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428`
> - `OldAmtCL.bin` SHA256: `40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e`（161,766 字节）
> - `lensfile.bin` SHA256: `49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824`（262,592 字节）

---

## 1. `lensfile.bin` 格式（PDAF ZPD 渐晕/出瞳标定，非图像像差校正） `[STATIC_CONFIRMED]`

通过反汇编 `ExtractFromCombinedLensData`（`cpapp-b.bin @ 0x513a08..0x513b6e`）与二进制解析确认：

| 偏移 | 类型 | 说明 |
|---|---|---|
| `0x0000` | `uint32` | 条目数量 `count = 57` (`0x39`) |
| `0x0004` | `char[57][16]` | 镜头 VX 标识字符串（如 `VX8900`..`VX9202`、含增距镜组合 `VX89058924`） |
| `0x0394` | `uint32[57]` | 各条目的字节长度数组 |
| `0x0478` | `uint32[57]` | 各条目的文件偏移数组（首条目起始于 `0x0560`） |
| `0x0560+` | 载荷块 | 均以魔数 `"LF"` (`4c 46 10 00`) 开头，内含 `"ED"` (`45 44 08 00`, Eclipse Data) 区块 |

- **消费者**：`Camera::ZPD::MemUnitFixed`（`0xb52414`），用于相位检测自动对焦（PDAF）的大光圈出瞳渐晕误差标定。
- **关键结论**：`lensfile.bin` **完全不包含**畸变、暗角、色差等图像光学像差表，无法用于导入 Photoshop `.lcp` 文件。

---

## 2. `OldAmtCL.bin` 格式（3D 静态光学像差校正查找表） `[EMULATION_CONFIRMED]`

通过反汇编 `0x404730`（Flash 映射加载）、`0xa8ff6e`（`"II"` 目录解析）、`0x4047cc`（`job_Mount_YC_SetAberrationDataInfo` 3D 查表）及在 `Thumb2Emulator` 中实际执行确认：

### 2.1 文件头与镜头目录

| 偏移 | 类型 | 实测值 / 说明 |
|---|---|---|
| `0x0000` | `uint16` | Magic `0x4949`（ASCII `"II"`，`0xa8ff9a` 校验） |
| `0x0002` | `uint16` | Version `0x0100` |
| `0x0004` | `uint16` | 镜头数量 `count = 32` (`0x0020`) |
| `0x0006` | `uint16` | 头部字段 `0x0080` |
| `0x0008` | `DirEntry[count]` | 每项 8 字节：`{uint16 lens_id, uint16 flags, uint32 subhdr_offset}` |

- 全部 32 支镜头均为 2011 年前的 Minolta / Sony **A 卡口**镜头（ID 范围 `0x001c..0x0046`，以及 Minolta 28-75mm `0x63e3`、17-35mm `0x64bf`）。
- `flags` 位掩码定义（`0xa9003c..0xa900b4`）：
  - Bit 0 (`0x01`)：暗角亮度 `type_id = 0x02` → 写入 `[out + 0x000]`（32 字节 = 16×`int16`）
  - Bit 1 (`0x02`)：倍率色差 R/B `type_id = 0x16 / 0x17` → 写入 `[out + 0x348]` & `[out + 0x368]`（数据块含 2 个平面，第二平面偏移 `na * nz * nd * bpe`）
  - Bit 2 (`0x04`)：径向畸变 `type_id = 0x15` → 写入 `[out + 0x328]`
  - Bit 3 (`0x08`)：色彩暗角 `type_id = 0x03` → 写入 `[out + 0x0e8]`
  - Bit 4 (`0x10`)：扩展表 `type_id = 0x18` → 写入 `[out + 0x390]`

### 2.2 64 字节（`0x40`）子头布局（经真实二进制执行核验轴顺序）

| 偏移 | 类型 | 字段含义 |
|---|---|---|
| `+0x00` | `uint16` | `lens_id` |
| `+0x02` | `uint16` | `sub_type`（`0x0001` Shading、`0x0002` CA-R/B、`0x0004` Distortion、`0x0008` ShadingColor、`0x0010` Extra） |
| `+0x04` | `uint8` | `bpe`：单网格点压缩字节数（`6` = APS-C 11 节点截断；`8` = 全画幅 16 节点） |
| `+0x05` | `uint8` | 版本/标志字节（实测均为 `0x01`） |
| `+0x06` | `uint16` | `n_aperture`（光圈轴节点数，最多 16；`+0x08` 起为 `uint8[16]` 相对最大光圈的 1/8 档增量码） |
| `+0x18` | `uint16` | `n_zoom`（焦距轴节点数，定焦镜头为 `1`；`+0x1a` 起为 `uint8[16]` Sony 焦距编码） |
| `+0x2a` | `uint16` | `n_distance`（对焦距离轴节点数；`+0x2c` 起为 `uint8[16]` 降序距离码，如 `[255, 68, 52, 43, 36]`） |
| `+0x3c` | `uint32` | `data_offset`：3D 压缩网格起始文件偏移，网格线性索引为 `((iz * n_aperture) + ia) * n_distance + id` |

---

## 3. Sony 6 字节 / 8 字节 / 9 字节光学曲线编解码器 `[EMULATION_CONFIRMED]`

原生 E 卡口 LIF（`0x403280` / `0x4044da` / `0xa8f642`）与 `OldAmtCL.bin`（`0xa8face`）**共享完全相同的核心曲线解包引擎**。

### 3.1 6 字节解包器：`0xa864f2 -> 0xa8e8e0`（APS-C 11 节点，边缘截断）

输入 6 字节 `(b0, b1, b2, b3, b4, b5)` 与 `type_id`：

1. **模式选择**：
   - 若 `type_id ∈ {3, 4, 5, 6, 0x15, 0x16, 0x17, 0x18}`（位掩码 `0x01e00078`）：`mode = 1`（畸变、色差、色彩暗角）
   - 若 `type_id == 0x02`：`mode = 0`（亮度暗角，中心强置 0 且非负钳位）
   - 其余：`mode = 2`
2. **解包锚点与指数位移**：
   - `shift = sign_extend_4bit(b0 >> 4)` $\in [-8, +7]$
   - `y[10] = sign_extend_12bit(((b0 & 0x0F) << 8) | b1)` $\in [-2048, +2047]$
   - 四个有符号 8 位后向差分：`d0..d3 = int8(b2..b5)`
3. **恢复偶数主节点**（从 APS-C 边角 $k=10$ 向中心 $k=2$ 递推）：
   $$y[8] = y[10] - d_0, \quad y[6] = y[8] - d_1, \quad y[4] = y[6] - d_2, \quad y[2] = y[4] - d_3$$
4. **中心节点 $y[0]$**：
   - `mode == 0`（Shading）：$y[0] = 0$
   - `mode == 1`（Distortion / CA / ShadingColor）：**二次多项式外推** $y[0] = 3(y[2] - y[4]) + y[6]$
5. **4 点三次拉格朗日插值填充奇数节点**（向零截断整数除法 `/ 16`）：
   $$y[1] = \operatorname{trunc}\!\left(\frac{5 y[0] + 15 y[2] - 5 y[4] + y[6] + 8}{16}\right)$$
   $$y[9] = \operatorname{trunc}\!\left(\frac{5 y[10] + 15 y[8] - 5 y[6] + y[4] + 8}{16}\right)$$
   $$y[k] = \operatorname{trunc}\!\left(\frac{-y[k-3] + 9 y[k-1] + 9 y[k+1] - y[k+3] + 8}{16}\right), \quad k \in \{7, 5, 3\}$$
6. **幂次移位缩放与截断填充**：
   - 若 `mode == 0` 且 $y[i] < 0$ 则钳位为 `0`；否则 `shift >= 0` 时右移 `y[i] >> shift`，`shift < 0` 时左移 `y[i] << (-shift)`。
   - `0xa864f2` 尾部将 `y[11..15]` 全部复制为 `y[10]`（因 APS-C 对角线约为全画幅的 $28.2 / 43.27 \approx 10/15$）。

### 3.2 9 字节全画幅 LIF 解包器：`0xa86526 -> 0xa8ed3e`（完整 16 节点）

在 6 字节基础上增加 3 个有符号 8 位前向差分 `(b6, b7, b8) = (d_fwd_15, d_fwd_14, d_fwd_12)`，将曲线从 $k=10$ 延伸至全画幅边角 $k=15$：

$$y[12] = y[10] + d_{\text{fwd},12}, \quad y[14] = y[12] + d_{\text{fwd},14}, \quad y[15] = y[14] + d_{\text{fwd},15}$$

再以相同的 4 点三次拉格朗日模板插值 $y[1]$、$y[13]$ 及 $y[11], y[9], y[7], y[5], y[3]$，最后统一执行 `shift` 移位。
- **关键门控核验 (`0xa981f4`)**：E 卡口 LIF 仅检查 `[0x1107178]==1`、协议版本 `4/5` 及 `P[0x52] & 0x60 == 0x60`，**完全不查 Z-Flag 或品牌 ID**。

### 3.3 8 字节全画幅 `OldAmtCL.bin` 解包器：`0xa8656c -> 0xa8ed3e`

`OldAmtCL.bin` 中全画幅镜头（`bpe = 8`，如 SAL2470Z `0x0034`、SAL50F14 `0x002c`）省略 `d_fwd_15`（强置为 0），字节排列为 `[d_fwd_14, d_fwd_12, b0, b1, d0, d1, d2, d3]`；调用 `0xa8ed3e` 得到 `tmp[0..14]` 后整体右移 1 格至 `out[1..15]`，再置 `out[0] = out[1]` 与 `out[1] = round_away_from_zero((out[0] + out[2]) / 2)`。

### 3.4 3D 三线性插值器：`0xa8fbc0`

按 `距离 → 光圈 → 焦距` 顺序对 8 个角点的 16 元素 `int16` 曲线执行定点 `Q0.8` 线性插值：

$$v_{\text{out}} = \operatorname{int16}\!\left(v_0 + \frac{\operatorname{uint32}\!\left(w \cdot (v_1 - v_0)\right) \gg 8}{1}\right), \quad w \in [0, 255]$$

---

## 4. 物理定点数单位与 ARW / EXIF 写入管线 `[STATIC_CONFIRMED]`

- **RAW / EXIF 标签写入**（`0x507a70` → `0xb3b4ba` → `0xabccb4`）：
  - `0x7034`（`ChromaticAberrationCorrParams`）：32×`int16`（16 点 R + 16 点 B），比例约 $1/2^{20}$ 径向缩放差（`OldAmtCL.bin` 实测典型值 ±500 ~ ±1900，对应 0.05% ~ 0.18% 横向色差）。
  - `0x7035`（`VignettingCorrParams`）：16×`int16`（`mode=0` 非负），按 $G(r) = 2^{V(r)/8192}$ 映射为增益（`8192 = +1.0 EV`；`OldAmtCL.bin` SAL16105 广角全开实测 `11136` = `+1.36 EV`）。
  - `0x7036` / `0x7981`（`DistortionCorrParams` 16 点）：`0x22` 字节（`u16` 计数 + 16×`int16`），按 $s(r) = 1 + D(r) / 16384$（`Q2.14`）映射径向缩放比例（`OldAmtCL.bin` SAL16105 实测 `-856` = `-5.22%` 桶形畸变）。
  - `0x7983`（19 点高精度畸变）：`0x28` 字节（头部 + 19×`int16`），受 `0xa9835e` 门控（要求 `P[0x15d] bit 7` 或 `0xab7898` 8 支 Sony FE 白名单）。
- **`SetManualLensCorrection`（`PID 0x4098`，`0x3581b8` / `0x507bb0`）**：
  - 写入 9 字节参数至 `[0x165a720 + 0xcc9..0xcd1]`，`0x507bb0` 仅以单自由度滑块在基线曲线与 `0x507cec` / `0xf22de6` / `0xf22dfc`（最大 `3055 / 16384 = ±18.65%`）之间做固定权重混合；且 AP `appFw.so` 无任何 UI/调用入口。
