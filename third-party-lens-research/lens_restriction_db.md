# Sony ILCE-7CM2 (2.01) 第三方镜头限制数据库索引

> 本文件由 `lens_restriction_db.json` 自动生成，所有地址、文件偏移、掩码与查找表均直接提取自未修改的 Sony ILCE-7CM2 官方 2.01 ALLLANG 固件二进制。

## 1. 固件与二进制身份校验（SHA256）

| 模块文件 | 字节数 | SHA256 |
|---|---:|---|
| `BODYDATA.DAT` | 1,139,929,560 | `eb4943e6099754d64deaef5047942e9bfe258f232d0b7bc39fa23b3cd10e1e31` |
| `appFw.so` | 99,960,744 | `2ea02f7ecbc5bb917316fe8ef4ce5ffd87eb66efaae78ba2ce11420552df539b` |
| `cpapp-b.bin` | 18,090,880 | `f5a477588698ef965748903b8959a39ce4f59ffd4aee4d4234ef1670f56a1428` |
| `libObj.so` | 2,997,608 | `c0897d72a40bf0a161fa7f89e9a34eef4d19e0506c7817a5c11a6f53897cdbbc` |
| `libInfraLensCommunicator.so` | 14,544 | `e61bf145f050dd037802871395c38d1c0471518130d5bcd2f621268da8c8f6ab` |
| `OldAmtCL.bin` | 161,766 | `40d17dbba34f0a31d281db4b487ece12b9d518838faa26afca5f7fdb83d3062e` |
| `lensfile.bin` | 262,592 | `49a08398bd47b917bc54497f247ef19fcb77df593610aea15e4ae0c466e24824` |

## 2. Phase 4 六类限制分类统计

| 类别编号 | 限制分类 | 发现数量 | 对应条目 |
|---:|---|---:|---|
| 1 | 品牌或型号相关的软件准入限制 | 10 | F-01, F-02, F-03, F-04, F-05, F-06, F-07, F-08, F-09, F-10 |
| 2 | 镜头能力不足导致的兼容性限制 | 2 | F-12, F-15 |
| 3 | 缺少镜头校正或标定数据 | 2 | F-11, F-13 |
| 4 | 物理硬件限制 | 1 | F-14 |
| 5 | 镜头通信协议限制 | 1 | F-16 |
| 6 | 尚未取得足够证据的疑似限制 | 1 | F-17 |

## 3. 镜头限制总览表（F-01 ~ F-17）

| ID | 主分类 | 次分类 | 标题 | 所属模块 | 关键函数 VA（文件偏移） | 可信度 |
|---|---|---|---|---|---|---|
| **F-01** | 1 (品牌或型号相关的软件准入限制) | — | 第三方镜头身份分类器（Z-Flag 判定引擎） | `cpapp-b.bin (ARM/Thumb-2, load base 0x108000)` | `Producer 0xa98fe8 (raw 0x990fe8)` | 极高 |
| **F-02** | 1 (品牌或型号相关的软件准入限制) | 5 | LIF 扩展通信命令白名单降级（32 条扩展命令强制禁用） | `cpapp-b.bin` | `Filter 0x404de0 (raw 0x2fcde0)` | 极高 |
| **F-03** | 1 (品牌或型号相关的软件准入限制) | — | DividedInfo 分片镜头数据下载总闸门（封禁除 type 0x00 外的全部 255 种扩展数据） | `cpapp-b.bin` | `Gate 0x407a14 (raw 0x2ffa14)` | 极高 |
| **F-04** | 1 (品牌或型号相关的软件准入限制) | — | cmd 0x3d 扩展能力位全量清零器（P[0x15a..0x15b] 掩码 0x0C01，P[0x15c..0x178] 全清零） | `cpapp-b.bin` | `Sanitizer 0xa99352 (raw 0x991352)` | 极高 |
| **F-05** | 1 (品牌或型号相关的软件准入限制) | — | cmd 0x07/0x08/0x09 与 VSync 实时遥测数据包清洗器（逐帧剥离扩展字段） | `cpapp-b.bin` | `0xa99036 (raw 0x991036, cmd 0x07)` | 极高 |
| **F-06** | 1 (品牌或型号相关的软件准入限制) | 5 | 协同防抖与增强防抖（Active SteadyShot / Body+Lens 协同）四重软件封禁 | `cpapp-b.bin + appFw.so` | `CP 0xa91da8 (raw 0x989da8, 显式品牌范围检查)` | 极高 |
| **F-07** | 1 (品牌或型号相关的软件准入限制) | 3 | 呼吸效应补偿（Breathing Compensation）三重软件封禁 | `cpapp-b.bin + appFw.so` | `CP 0xa928f6 (raw 0x98a8f6, DividedInfoBreathing init)` | 极高 |
| **F-08** | 1 (品牌或型号相关的软件准入限制) | 4 | 高速连拍辅助链路与光圈/马达高速驱动门控（高速光圈、驱动力表、驱动频率、高频位置回报、cmd 0x49） | `cpapp-b.bin + appFw.so` | `CP 0xa91d3c (raw 0x989d3c, 0x1639)` | 极高 |
| **F-09** | 1 (品牌或型号相关的软件准入限制) | — | 高精度 19 点镜头畸变校正（0xa9835e，37 处调用方）被 Z=1 屏蔽并降级为旧版 16 点格式 | `cpapp-b.bin` | `Gate 0xa9835e (raw 0x99035e, 37 callers)` | 极高 |
| **F-10** | 1 (品牌或型号相关的软件准入限制) | — | 镜头操控交互能力位剥离（AF/MF 开关状态 0x0335、变焦环旋转方向 0x0127、扩展拨杆遥测 Mount_GetLensSwitchInfo） | `cpapp-b.bin + appFw.so` | `CP 0xa97b4e..0xa97be4 (raw 0x98fb4e, 0x2044 位提取)` | 极高 |
| **F-11** | 3 (缺少镜头校正或标定数据) | 1 | 核心 PDAF / AF-C / WorldFastest / Scanless 对焦未设品牌封禁，但高阶辅助数据（ZPD 标定表、Eclipse v2、Camcurve、FnoCorrect）缺失或被封 | `cpapp-b.bin + lensfile.bin` | `CP 0xa979c6..0xa979e0 (核心 PDAF 准入)` | 极高 |
| **F-12** | 2 (镜头能力不足导致的兼容性限制) | 1 | 视频自动对焦（Video AF / AF 过渡速度）：无直接品牌封禁，受间接子系统降级影响 | `cpapp-b.bin` | `CheckSetMovieAfDriveSpeed 0x362cd0 (raw 0x25acd0)` | 高 |
| **F-13** | 3 (缺少镜头校正或标定数据) | — | A-mount 经典转接镜头静态光学修正库（OldAmtCL.bin）仅含 32 支 Minolta/Sony A 卡口镜头 | `cp/OldAmtCL.bin (161,766 B)` | `OldAmtCL.bin file offset 0x0000..0x0107 (32-entry header, magic 0x4949 "II")` | 极高 |
| **F-14** | 4 (物理硬件限制) | 3 | 索尼原厂 E-mount 增距镜（SEL14TC / SEL20TC）配对限制 | `cpapp-b.bin + lensfile.bin` | `CP 0xe8f1ac (raw 0xd871ac, ZPD 表 3 含 0x8144xxxx / 0x81c3xxxx 增距组合条目)` | 极高 |
| **F-15** | 2 (镜头能力不足导致的兼容性限制) | — | 镜头固件版本判断、libInfraLensCommunicator.so 与原厂单镜怪癖兜底表（无第三方版本封锁） | `cpapp-b.bin + libInfraLensCommunicator.so` | `CP 0x3e3ca2 / 0xa9173a (P[0x27..0x28] 镜头版本读取)` | 极高 |
| **F-16** | 5 (镜头通信协议限制) | 1 | E-mount 基础 LIF 协议边界与未公开 v2 扩展通信协议（cmd 0x5a 协商、DividedInfo 载荷格式、实时同步断言） | `cpapp-b.bin` | `cmd 0x5a negotiation 0xa95bde (raw 0x98dbde, 8 call sites)` | 高 |
| **F-17** | 6 (尚未取得足够证据的疑似限制) | 5 | 尚未取得足够动态证据的疑似限制（动态时序/AF-C 追焦滞后与高帧率机身 15fps 封顶跨机型对照） | `cpapp-b.bin (0xa86cea, 0xa86e62, 0xa92002, 0xa92176) + 跨机型对照需求` | `CP 0xa86cea (raw 0x97ecea)` | 中 |

## 4. CP → AP `0x2044` 全部 31 项镜头能力属性 Z=1 影响矩阵

| 事件偏移 | CP `0x2044` 来源字段 | AP 属性 ID | AP 属性名 | 第三方镜头（Z=1）影响 |
|---|---|---|---|---|
| `ev+0x08` | `L+0x6d` | `0x011e` | `LensAFSupported` | preserves |
| `ev+0x0c` | `L+0x6e` | `0x011f` | `lens_only_center_focus` | preserves |
| `ev+0x10` | `L+0x6f` | `0x0120` | `LensContrastAFSupport` | preserves |
| `ev+0x14` | `L+0x70` | `0x011d` | `PhaseAFSupported` | preserves |
| `ev+0x18` | `L+0x71` | `0x0125` | `LensDMFSupported` | preserves |
| `ev+0x1c` | `L+0x72` | `0x0121` | `LensFocalPlanePhaseDetectionAFSupport` | preserves |
| `ev+0x20` | `L+0x73` | `0x012e` | `focus_actuator_type` | preserves |
| `ev+0x24` | `L+0x74` | `0x0124` | `LensAF_ASupported` | preserves |
| `ev+0x28` | `L+0x7e` | `0x011c` | `LensAFMFDMF_SW_Priority` | preserves |
| `ev+0x2c` | `L+0x7f (r4[0x14] = P[0x51] bit 3)` | `0x0335` | `afmf_sw_support` | WIPED_BY_Z1 (0xa99082 masks P[0x51] &= 0x56) |
| `ev+0x30` | `L+0x82 (r4[0x15] = P[0x5f] bit 4)` | `0x0129` | `DMF_switch_on_lens_available` | preserves |
| `ev+0x34` | `L+0x83 (r4[0x16] = P[0x5f] bit 5)` | `0x0128` | `steady_shot_button_on_lens_available` | preserves |
| `ev+0x38` | `L+0x86 (r4[0x17] = P[0x5f] bits 7:6)` | `0x012a` | `Lens_OSS_mode_sw_Support` | preserves |
| `ev+0x3c` | `L+0x8a (r4[0x1d] = P[0x15c] bit 5)` | `0x0127` | `lens_ring_zoom_direction_support` | WIPED_BY_Z1 (0xa99352 zeroes P[0x15c..0x178]) |
| `ev+0x40` | `L+0x87/0x88` | `0x0132` | `lens_functionring_support` | preserves |
| `ev+0x44` | `L+0x7c` | `0x0115` | `LensPowerExclusionFactor4K8K` | preserves |
| `ev+0x48` | `L+0x7a` | `0x0117` | `LensPowerExclusionFactorHFR` | preserves |
| `ev+0x4c` | `L+0x78` | `0x0118` | `LensPowerExclusionFactorSQ` | preserves |
| `ev+0x58` | `L+0x76` | `0x1617` | `is_attached_supported_lens` | preserves |
| `ev+0x5c` | `focal_min` | `0x163d` | `zoom_focal_length_min` | preserves |
| `ev+0x60` | `focal_max` | `0x163e` | `zoom_focal_length_max` | preserves |
| `ev+0x64` | `L+0x7b` | `0x013a` | `lens_pre_af_support` | preserves |
| `ev+0x68` | `L+0x75` | `0x0153` | `lens_zoom_support` | preserves |
| `ev+0x6c` | `L+0x8b (r4[0x1e] = 2)` | `0x1638` | `select_distortion_support` | preserves (basic distortion preserved; 19-pt ext blocked separately) |
| `ev+0x70` | `L+0x8c (r4[0x1f] = 0xa91d3c)` | `0x1639` | `lens_iris_drive_high_speed_mode_support` | WIPED_BY_Z1 (P[0x15c/15f] bit 7 zeroed + 13-lens Sony whitelist) |
| `ev+0x74` | `L+0x77 (r4[0x0a] = P[0x4d]>>4)` | `0x163a` | `lens_iris_drive_silent_mode_support` | preserves (P[0x4d] untouched by 0xa99082) |
| `ev+0x78` | `L+0x79` | `0x0167` | `focal_plane_phase_detection_area_support` | preserves |
| `ev+0x7c` | `L+0x89` | `0x17e0` | `strage_support` | preserves |
| `ev+0x80` | `L+0x8e` | `0x19ff` | `lens_iris_end_pos_type` | preserves |
| `ev+0x84` | `L+0x9e (r4[0x22] = P[0x52] bit 2)` | `0x22c1` | `select_shading_auto_low_support` | preserves (0xa99082 mask 0x7d keeps bit 2) |
| `ev+0x88` | `L+0x8d (r4[0x20] = 0xa91da8)` | `0x2779` | `lens_as_support` | BRAND_BLOCKED (0xa91da8 requires 0x8000 <= ID < 0xC000) |

## 5. 关键硬编码白名单与二进制查找表摘要

- **LIF `z_mask` (`0x404e68`, raw `0x2fce68`)**: `ffffffffffffffff000c000000` — 屏蔽 **32** 条扩展命令：`0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4a, 0x4e, 0x4f, 0x50, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x5b, 0x5c, 0x5d, 0x5e, 0x5f, 0x60, 0x61, 0x62, 0x63`（`>0x40` 仅保留 `0x4b, 0x4c`）。
- **`DividedInfo` Z-Mask (`0x407a60`, raw `0x2ffa60`)**: `0100000000000000000000000000000000000000000000000000000000000000` — 仅放行 `type_id = 0x00`，封禁其余 255 种扩展分片数据。
- **高速光圈驱动白名单 (`0xa91d3c`)**: 13 支索尼原厂镜头 `0x8024, 0x8050, 0x8052, 0x8053, 0x8054, 0x805a, 0x805b, 0x8137, 0x8138, 0x8139, 0x813a, 0x813b, 0x813c`。
- **19 点高精度畸变校正兜底白名单 (`0xab7898`)**: 8 支索尼原厂镜头 `0x8021, 0x8025, 0x8031, 0x8035, 0x803f, 0x8055, 0x805c, 0x8062`。
- **高速 `PosCycle=1` 白名单 (`0xa5f664`)**: 6 支索尼原厂镜头 `0x8034, 0x803e, 0x8130, 0x8131, 0x8132, 0x8133`。
- **镜头扩展拨杆白名单 (`0x40ca42`)**: 4 支索尼原厂镜头 `0x8022, 0x8031, 0x8034, 0x8057`。
- **内置 Camcurve 兜底表 (`0x3e61c0`)**: 10 支索尼原厂镜头 `0x801c, 0x8021, 0x8024, 0x8031, 0x8033, 0x8035, 0x8036, 0x8037, 0x803f, 0x805c`。
- **CP ZPD 原厂 VX 查找表 (`0x5164d8`)**: 3 张表共 **90** 项（`0xe8e464` 18 项 + `0xe8e970` 31 项 + `0xe8f1ac` 41 项），对应 `lensfile.bin` **57** 个 VX 档案。
- **`OldAmtCL.bin` 经典 A 卡口校正表**: **32** 支 Minolta/Sony A 卡口镜头（IDs: `0x003f, 0x0037, 0x0038, 0x0032, 0x0031, 0x002e, 0x0033, 0x003c, 0x003e, 0x0039 ...`）。
- **原厂旧镜硬件怪癖表（非第三方封锁）**: `0xef2bac` (14 支原厂旧镜：`0x8052, 0x8015, 0x8016, 0x8017, 0x801a, 0x801c, 0x801d, 0x801e, 0x801f, 0x8028, 0x802d, 0x802e, 0x8030, 0x803f`)、`0x404e88` (3 支：`0x8036, 0x8037, 0x8038`)。
