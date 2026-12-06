# Sony α7C II 2.01 × Sigma E 卡口镜头限制复核

研究范围是 ILCE-7CM2 2.01 与原生 E 卡口 Sigma 镜头。机身固件、CP `cpapp-b.bin`、AP `appFw.so` 的 SHA-256 均与原报告记录一致。本轮用原始指令、原版固件的局部仿真及厂商资料交叉验证。工作区目前缺少能对应到具体 Sigma 型号与镜头固件版本的真实握手、对焦总线记录和实拍数据。 [既有 AF-C 报告](REPORT.md#1-六大核心研究问题结论摘要) · [Sony 台湾 2.01 下载页](https://www.sony.com.tw/zh/electronics/support/e-mount-body-ilce-7-series/ilce-7cm2/downloads)

## 1. 限制方式与关联函数

| 功能 | 2.01 中的关联路径 | 可确认的影响 |
|---|---|---|
| 镜头分类 | 初始化取得 `LensModelID` → `0xa98fe8` → `0xa9902a` 读取分类结果。零售分支把 `0xC000`–`0xFFFE` 且低 12 位不为 `0xFFF` 的 ID 分到报告所称的 `Z=1`。 | 固件按 ID 范围处理一类镜头。仿真里的 `0xC001` 属于预设测试值，现有证据无法将它绑定到一款真镜。 |
| 连续追焦 | `0x404de0` 把镜头 `cmd 0x01` 的声明与机身命令掩码求交集。`0xa98ace`、`0xa98b02` 消费结果。派发点 `0xa5d830`、`0xa5bd24` 可由异步命令 `0x43`、`0x49` 退回同步 `0x1d`、`0x3c`。`0xa9951c` 还改变部分位置和状态回报。 | 基础 AF-C 仍有同步路径。降级点在拍摄控制的输入、驱动和反馈链路。既有扫描在 `predictFcPos` 中未见另设第三方运动预测分支。 |
| 位置量程及驱动频率 | `0xa99352` 清除 `cmd 0x3d` 的扩展能力。`0xa4adee`、`0xa4ae1a` 按位置格式标志在 `0x7FFF` 与 `0xFFFF` 之间选上限。频率链另经 `0xa8dd8e` 与 `0x404a6c`，同时依赖 `cmd 0x5f` 的可用性。 | 上限是协议位置值，实镜行程还取决于镜头标定和反馈。频率有能力值与可用命令两道条件。 |
| 连拍与光圈协同 | `0xa98b6c`、`0xa98ba4` 读取 `cmd 0x4a` 一类的同步能力。`0xa91d3c` 生产高速光圈属性 `0x1639`，另有 `DividedInfo` 光圈驱动资料。 | 能解释为何相同帧率下，每帧追焦及收光圈行为仍可能不同。α7C II 的机身规格是 Hi+ 约 10 fps、Hi 约 8 fps。 |
| 机身与镜头协同防抖 | `0xa91da8` 单独检查 ID 范围和镜头参数，经 CP→AP `0x2044` 设置 `0x2779`（`lens_as_support`）。协同控制还依赖 `DividedInfo` 数据和镜头位移同步。 | 这是机身与镜头的协同防抖能力。机身 SteadyShot、镜头自身 OS 的实际行为要按组合验证。 |
| 视频呼吸补偿 | `0x407a14` 控制能否读取 Camcurve `0x09/0x10` 和呼吸标定 `0x0d`。`0x1389e0` 附近检查两类有效数据，`0x8d9a36` 发布状态，AP `0x3521660` 转换通知状态，呼吸补偿属性为 `0x1c74`。运行时还有 `0xa98e84` 的能力检查。 | 强行显示选项无法补足标定。曲线缺失或失配可能造成拉焦时画幅抖动、缩放或边缘跳变。 |

本轮直接反汇编了两条路径。`0xa91de2` 比较 ID 高字节与 `0xC0`，后续另检查 ID 和镜头参数。`0x1389ec`／`0x1389f8` 先检查 Camcurve 路径，`0x138a06` 再检查呼吸标定，两个分支分别在 `0x138a0a` 和 `0x138a26` 写入状态 `1` 和 `2`。AP 的 `0x353366c` 和 `0x354965c` 调用呼吸补偿通知转换函数。`0x2bb9250` 使用呼吸补偿属性 `0x1c74`，`0x2dd24e4` 使用协同防抖属性 `0x2779`。Phase 6 中把 `0xa91da8` 或 `0x2779` 当作呼吸补偿证据的条目应按上表解读。 [Phase 5 的 F-06 至 F-08](../third-party-lens-research/REPORT.md) · [Sony α7C II 连拍规格](https://electronics.sony.com/imaging/interchangeable-lens-cameras/all-interchangeable-lens-cameras/p/ilce7cm2s) · [Sony 协同防抖列表](https://support.d-imaging.sony.co.jp/www/cscs/function/compatibility.php?area=gb&fnc=1002&id=hg&lang=en) · [Sony 呼吸补偿列表](https://support.d-imaging.sony.co.jp/www/cscs/function/compatibility.php?area=ap&fnc=1001&lang=en)

## 2. 复测与现有仿真的证据边界

既有的本地固件校验与镜头限制测试通过 45 项。本轮跳过 1 项上游 QEMU 集成测试。另用原版 CP 和五组合成输入复测，未修改机身或镜头。可在工作区用以下命令复核本地测试结果。

```sh
PYTHONDONTWRITEBYTECODE=1 python3.12 -m pytest -q -p no:cacheprovider third-party-lens-research/tests/test_lens_restrictions.py -k 'not upstream'
```

| 输入 | 位置／速度指令 | 虚拟镜头结果 |
|---|---|---|
| Sony 类全能力模型 | 异步 `0x43`／`0x49` | 仿真位置 `0x5000`，合成状态 `CMP` |
| 第三方类全能力模型 | 同步 `0x1d`／`0x3c` | 仿真位置 `0x5000`，合成状态 `CMP` |
| 第三方类基础能力模型 | 同步 `0x1d`／`0x3c` | 仿真位置 `0x5000`，合成状态 `CMP` |
| 第三方类全能力模型，注入 NACK | 同步 `0x1d`／`0x3c` 均报 NACK | 仿真位置仍从 `0x4000` 移到 `0x5000`，合成状态 `ALERT` |
| 第三方类全能力模型，注入超时 | 同步 `0x1d`／`0x3c` 均超时 | 仿真位置 `0x4000`，合成状态 `ALERT` |

- **错误路径有两个替身。** `VirtualLens.receive_command` 先改变马达状态，再返回注入的 NACK。`run_afc_closed_loop` 则把速度指令的 ACK 状态直接写成成功，用错误列表合成 AP 的 `ALERT`。现有用例可定位分支及错误上报，尚未覆盖拒绝后停转、重新握手、重试后恢复或真机 AP 消费行为。拔插用例在 `attach()` 后结束，尚未验证新镜头重建能力和清理旧状态。 [虚拟镜头错误处理](emulator/virtual_lens.py#L381) · [AF-C 状态机与 AP 事件](emulator/afc_harness.py#L636) · [拔插测试实现](emulator/afc_harness.py#L697)
- **两个结果由模型预设。** `2`／`32` 个虚拟节拍来自每条指令预设加 `1`／`16`，只能辅助区分传输路径。`cmd 0x5f` 测试把 `P[0x176..0x177]` 的原始值直接写给派发器，跳过了 `0xa8dd8e`。本轮反汇编确认后者还读排程参数并经过乘法、移位和条件分支。现有表中的 `480` 是测试字段值，不能当作镜头实际协商或运行频率。 [虚拟时间实现](emulator/virtual_lens.py#L419) · [频率和属性测试实现](emulator/afc_harness.py#L437)
- **呼吸补偿事件同样由模型合成。** 现有 `0x20a4` 测试把真实的协同防抖属性与 `0x0d` 准入相乘，缺少真实的 Camcurve／呼吸标定有效性检查、CP 发布函数和 AP 消费链。前一报告用这项结果验证呼吸补偿的论据应以第 1 节的静态路径为准。 [模型中的 `0x20a4`](emulator/afc_harness.py#L448) · [呼吸补偿证据明细](../third-party-lens-research/REPORT.md#f-07-呼吸效应补偿breathing-compensation三重软件封禁)

## 3. 绕开限制的可行路径与风险控制

| 路径 | 能实现什么 | 风险控制 |
|---|---|---|
| 原厂设置与镜头固件 | 保留 Sigma 原生通讯。先比较 AF-C 下 Hi 和 Hi+ 的实际合焦张数。高频快门声或照片数量只代表拍摄节奏。Sigma 的 28–45mm F1.8 DG DN Art E 卡口 Ver.03 有改善变焦追焦的公开例子。 | 固定快门、光线、ISO、光圈、存储介质和文件类型。用压缩 RAW 或 JPEG 建立基线，记录机身和镜头版本。AF 优先、均衡与快门优先分开测。升级只采用对应型号的厂商文件，先保存设置及测试基线。 [Sony 连拍手册](https://helpguide.sony.net/ilc/2360/v1/en/contents/0407C_drivemode_continuous.html) · [Sony AF-C 优先设定](https://helpguide.sony.net/ilc/2360/v1/en/contents/0405H_AF-C_priority_setup.html) · [Sigma 更新公告](https://www.sigma-global.com/en/news/2025/09/11/011137/) |
| 绕开对机内校正的依赖 | 呼吸效应用镜头本身较低的呼吸量，或固定焦段拍摄、留裁切边界并在后期按画面尺度补偿。协同防抖不可用时，可根据拍摄条件使用机身 SteadyShot、镜头自身 OS 或外部支撑。 | 先用三脚架、固定构图和近远标记测试拉焦造成的尺度变化。按焦段复测。焦距信息无法正确传输时，可按手册手动填入实际焦距。 [Sigma 28–45mm 光学设计说明](https://www.sigma-global.com/en/lenses/a024_28_45_18/) · [Sony SteadyShot 调整](https://helpguide.sony.net/ilc/2360/v1/en/contents/0414F_steadyshot_setting.html) |
| 厂商层面按实镜能力开放 | 保留真实型号身份，对经认证的单项协议能力开放，并让旧同步路径继续承接未知组合。呼吸、防抖及其他光学校正各用对应镜头的验证数据。 | 以真实型号、固件、支持声明、响应时序和机械范围为准。先验证无响应、拒绝、休眠唤醒、重挂后状态清理及回退。能力位只表明声明，无法证明马达、光圈、标定和完整协议语义相容。 |
| 现有离线反事实与真机风险 | 原报告的反事实支持分别评估命令准入和能力字段，现有实镜证据不足以证明全局改分类或变更整套能力在实机可用。 | 改变分类可能同时改变马达、光圈、防抖与校正数据。改动字节少只说明文件层面易比较。真机能否正常开机、恢复、进入维护流程及在休眠／拔插后回退需要独立证据。当前将这些假设保留在离线验证阶段，日常机使用原厂更新与已知组合。 [既有实验限制](EXPERIMENT_RESULTS.md#22-逐项补丁隔离效应e1--e6--e34) · [Sony 官方更新说明](https://www.sony.com/electronics/support/software/00301105) |

既有离线实验中，P2a 分离了命令准入这一变量，P2b 分离了位置格式及扩展能力字段。P2a 单独触发了异步派发，位置上限仍保持 `0x7FFF`。P2b 单独恢复了测试模型的高位位置值，派发仍走同步路径。两组结果说明两个条件可以独立研究。若真镜仅声明部分命令，或返回的确认、位置尺度、有效范围与模型不同，两者合并的收益与回退都需重测。 [既有 18 组离线结果](EXPERIMENT_RESULTS.md)

**售后风险。** Sony 台湾在 ILCE-7CM2 下载页列出未授权软件警告，说明修改 Sony 相机规格的软件存在运作与保固风险。若原本可用的组合在官方机身更新后失效，Sony 的相容性指南建议向镜头厂商查询镜头固件更新。 [Sony 台湾 ILCE-7CM2 下载与重要资讯](https://www.sony.com.tw/zh/electronics/support/e-mount-body-ilce-7-series/ilce-7cm2/downloads) · [Sony 台湾软件公告](https://www.sony.com.tw/zh/electronics/support/e-mount-body-ilce-6000-series/ilce-6300/articles/00181683) · [Sony 第三方镜头故障排查](https://www.sony.com/electronics/support/cameras-camcorders-digital-cameras/articles/00019297)

**15 fps 的适用范围。** α7C II 的机身上限为 10 fps。Sony 的 α9 III 官方表将 AF-C 按镜头分档，15 fps 档也包括 Sony 的 SEL28F20 与 SEL90M28G。Sigma 给部分镜头增加 α9 III 约 120 fps 的更新仅列 AF-S／DMF／MF。Sony 把 Sigma 列为 E 卡口授权伙伴，公开说明提供互通所需的基础规格，且所有功能的兼容性不在保证范围内。Sigma 的相机兼容表也以一般运作为验证范围。公开资料无法确定私有命令实际开放范围及其商业动机。 [Sony α7C II 规格](https://electronics.sony.com/imaging/interchangeable-lens-cameras/all-interchangeable-lens-cameras/p/ilce7cm2s) · [Sony α9 III 镜头与连拍表](https://support.d-imaging.sony.co.jp/support/ilc/products/ilce9m3/continuousshooting/en/index.php) · [Sigma α9 III 更新说明](https://www.sigma-global.com/en/news/2024/06/20/010444/) · [Sony E 卡口授权伙伴](https://support.d-imaging.sony.co.jp/www/e_mount/ja/licensee.html) · [Sigma 兼容表](https://www.sigma-global.com/en/support/camera-compatibility/)

## 4. 真机最小验证矩阵

1. 选一支 Sigma 原生 E 卡口镜头与相近焦段的 Sony 镜头，记录精确型号及机身／镜头固件版本。让同一高对比目标沿固定路线向相机靠近。两支镜头交替拍摄，分别在 AF-C Hi 与 Hi+、较大光圈与 f/8 各做至少 10 组短连拍。先跑光线充足的基线，再单独改变照明。若要估计机身／缓存上限，另用固定距离与 MF 重复同一拍摄设置。
2. 用视频时间码、外部可见计时或其他足够解析单帧间隔的方法计算 fps，同时盲评目标锐度，报告合焦率、每秒合焦张数、首次合焦以及持续失焦后的重获时间。单看 EXIF 整秒时间或相机锁定图标无法回答这些问题。静态固定构图下另做呼吸补偿与防抖测试，避免两种裁切变化混在一起。
3. 如果具备经过电气验证的台架，再用原厂机身和镜头进行被动观测。优先确认精确型号 ID、镜头原始 `cmd 0x01`、`cmd 0x3d` 声明及机身实际发出的对焦指令。只看得到机身没有发异步指令，无法独立判定镜头是否支持。只要出现通讯错、异常驱动或抓包装置改变基线，应停止并改回原厂直连。未验证电气负载和连接方式时，先完成纯光学对照。 [既有真机验证方案](HARDWARE_VALIDATION.md)
