# Sony α7C II 2.01 × Sigma 风险复核

现有仿真可以验证机身选择的对焦路径。它还无法给出马达停转、换镜状态清理或真机可恢复的保证。本轮核对原版 CP 指令，以合成 Sony 类和 Sigma 类输入复测。结论限于 ILCE-7CM2 2.01 和当前测试框架。尚缺具体 Sigma 型号及镜头固件的实测记录。 [前次限制复核](SIGMA_FOLLOWUP_2026-12-03.md)

## 1. 对焦指令失败后的状态与运动

原版 `0xa5bda6` 在 `0xa5be66` 检查确认状态，未确认时走静止计数路径。`0xa5be9a` 比较计数与 `0x0d`，满足条件后汇入 `0xa5be9e`，返回 `state=3`。达到近端或远端边界也可进入同一分支。应把 `state=3` 作为状态机结束信号，另外记录结束原因、编码位置、实际运动与光学合焦。 [相关控制链](AF_CONTROL_FLOW.md) · [仿真调用位置](emulator/afc_harness.py#L636)

用原版固件配合当前仿真替身，单独改变本地确认标志和回报码匹配条件。记录第一次返回 `3` 的轮次，最多轮询 15 次。轮询次数是测试调用次数，不能换算为毫秒。

| 测试条件 | Sony 类异步测试配置 | Sigma 类同步测试配置 |
|---|---|---|
| 有确认，序号匹配 | 第 1 次返回 `3` | 第 1 次返回 `3` |
| 有确认，序号不匹配 | 第 1 次返回 `3` | 15 次内仍返回 `2` |
| 无确认，序号匹配或不匹配 | 第 14 次返回 `3` | 第 14 次返回 `3` |

另外复测两类模型各四种场景。ACK、NACK、超时、校验失败在每类模型上都得到相同的状态机轮次，因为原有驱动框架写入了确认成功，并预设队列为空和旧命令已发送。独立的 `ALERT` 源于虚拟镜头错误列表。NACK 场景仍从 `0x4000` 移到 `0x5000`，超时和校验失败则停在 `0x4000`。这些数字说明模型如何运行。真正的恢复验证需要独立覆盖**镜头拒绝且未执行**、**镜头已执行但确认丢失**两种情况。后一种情况下，盲目重发可能重复驱动。两种情况的实际行为仍待实镜验证。 [队列替身](emulator/afc_harness.py#L212) · [确认、轮询与合焦事件](emulator/afc_harness.py#L636) · [虚拟镜头应答顺序](emulator/virtual_lens.py#L419)

## 2. 挂载状态和机械边界

| 风险 | 本轮可复现证据 | 下次验证的通过条件 |
|---|---|---|
| 旧回报配置在重挂后生效 | Sony 类模型调用 `detach()` 再 `attach()`，原位置周期、频率字段和请求位图仍在。未重新握手时，下一次虚拟步进仍把高频回报累计值从 16 加到 20。 | 新一轮挂载前清除旧周期、请求队列及回报缓存，重新握手前禁止派发和使用位置回报。正常关机换镜、休眠唤醒分别验证。热拆只在软件模型里模拟。 |
| 新镜头继承上一支镜头的准入信息 | 替换成全新的第三方虚拟镜头对象后，同一份 CP 仿真 RAM 暂时仍保留 `0x43`／`0x49` 支持标志 `1/1`。显式运行新握手后变为 `0/0`。 | 测试应覆盖新对象挂载到新握手完成之前，并验证迟到回复不会更新新镜头状态。这是本测试框架的生命周期缺口，真机是否同样残留仍未知。 |
| 朝近端运动、超调与限位保护 | 对两类模型分别以两个方向值调用原版速度派发。帧中的方向值随输入改变，虚拟马达每次却都向同一方向增加 `0x400`，因为速度更新只走单向加法。 | 先修正模型，再分别验证近端和远端、反向、停止、确认丢失与下一次命令。实际行程和速度上限须按具体镜头测量。 |

真机装拆按 Sony 手册先关机。仅做原厂组合的光学对照时，记录机身、镜头固件和换镜前后状态。测试框架变更应优先区分命令接收、执行、反馈及最后的光学成像，再补充故障场景。 [仿真装拆代码](emulator/virtual_lens.py#L198) · [虚拟马达更新](emulator/virtual_lens.py#L468) · [现有换镜用例](emulator/afc_harness.py#L697) · [Sony 镜头装拆说明](https://helpguide.sony.net/ilc/2360/v1/en/contents/0003D_attatch_lens.html)

## 3. 抓包、恢复和数据保存

| 风险 | 证据与处置 |
|---|---|
| 夹具同时影响电气与光学结果 | 即使只接收，探头的输入电容和接地路径也可能改变信号。Logic Pro 16 的厂商指标是 2 MΩ 并联 10 pF，通道共地。额定电阻与高采样率无法保证镜头卡口安全。夹具厚度和接触状态也可能改变光学结果。先做关机装拆、原厂直连的光学基线。通道电平、接地、机械公差及无探头／有探头对照未验证时，抓包留在台架评估阶段。 [Tektronix 探头加载说明](https://www.tek.com/en/documents/application-note/how-oscilloscope-probes-affect-your-measurement) · [Logic Pro 16 数据表](https://downloads.saleae.com/specs/logic_pro_16_data_sheet.pdf#page=3) · [Saleae 接地安全](https://www.saleae.com/support/specifications-hardware/product-comparison-and-selection/safety-and-warranty) |
| 刷写中断或无法启动 | Sony 2.01 公布的是官方更新及特定复制错误的重试，正常更新从机身菜单启动，已是 2.01 无须再更新。设置导出仅覆盖部分参数，相同机型跨固件版本也可能导入失败。当前证据未建立降版、任意同版重刷或无法开机后的通用恢复路径。正在执行官方更新时，按厂商说明观察灯号，保留电池与 SD。 [Sony 台湾 2.01 更新及灯号](https://www.sony.com.tw/zh/electronics/support/software/00301104) · [Sony 设置保存与加载](https://helpguide.sony.net/ilc/2360/v1/en/contents/0601_save_load_settings.html) |
| 归因错误和实际丢拍 | Sony α7C II 支持 UHS-I／UHS-II SD。不同卡速、RAW 格式和缓存深度可影响长连拍。用同一张卡，分开统计缓存满前和满后，置信区间按独立连拍组计算。Sigma 曾修复部分 E 卡口 DC 镜头搭配 α7 V 偶发黑屏与冻结，这是版本组合风险的先例。相同症状出现在 α7C II 时，仍应先核对对应型号的官方说明。 [Sony 机身规格](https://helpguide.sony.net/ilc/2360/v1/en/contents/231h_specifications_ilc2360.html) · [Sony 连拍手册](https://helpguide.sony.net/ilc/2360/v1/en/contents/0407C_drivemode_continuous.html) · [Sigma α7 V 相关更新](https://www.sigma-global.com/en/news/2026/09/17/012329/) |

## 4. 当前可验证的边界

现在可以用原厂直连、关机装拆进行纯光学 A/B 对照。需要把异常追溯到总线层时，先证明观测夹具不会改变原厂基线。评估任何真机变更之前，仍须得到具体镜头的能力与位置反馈，并独立证明故障停止、挂载状态清理和恢复路径。既有报告中的「逐字节可逆」只对应文件差异。

本轮运行完整的 `third-party-lens-research/tests/test_lens_restrictions.py`，**46 项通过**，包含此前跳过的上游 `verify_product_enum.py` 静态校验。另运行了确认／序号、故障、重挂和方向四组只读仿真探查。当前观察均来自代码与合成模型，未接入机身和实镜。 [现有测试](../third-party-lens-research/tests/test_lens_restrictions.py) · [更新后的真机验证方案](HARDWARE_VALIDATION.md)

## 5. 部分能力会形成混合对焦路径

`0xa5bd24` 的速度派发分别检查异步 `0x49` 或旧版 `0x3c`。`0xa98b02` 则要求 `0x44` 至 `0x49` 全部通过，并检查机身状态。原版 `0x1365e6` 使用这个整组返回值决定是否调用 `0xa5bda6` 处理速度状态，`0x136620` 也按同一返回值选择后续状态分支。同一反馈处理片段此前还调用 `0xa90f00` 读取异步队列，因此整组检查失败表示处理分支变化，仍需观察有哪些回报被实际消费。 [关联 CP 控制流](AF_CONTROL_FLOW.md) · [仿真门控入口](emulator/afc_harness.py#L417)

以相同的原版 CP 运行两类合成镜头。每类遍历 `0x44` 至 `0x49` 六项正常能力声明的全部 64 种组合，保留 `0x3c` 和其他字段，读取整组返回值与速度派发。这个计数用于验证分支，不能估算市售镜头出现各情况的比例。

| 模拟分类 | `0x3c` 派发，整组关闭 | `0x49` 派发，整组关闭 | `0x49` 派发，整组开启 |
|---|---:|---:|---:|
| Sony 类 | 32 | 31 | 1 |
| Sigma 类，原厂分类与过滤保持原样 | 64 | 0 | 0 |

- **各项回退可以独立发生。** 逐项减少 Sony 类合成镜头能力时，缺少 `0x41` 或 `0x42` 会关闭高频位置回报，而 `0x43` 和 `0x49` 仍然派发。仅缺少 `0x43` 时，位置驱动回到 `0x1d`，速度驱动仍是 `0x49`，旧 `cmd 0x05` 的 `0x09`／`0x0a` 字段重新被请求。仅缺少 `0x5f` 时频率命令消失，位置和速度派发保持原路径。
- **速度驱动完全缺失也可能被现有测试报为合焦。** 在原版固件下，Sony 类合成镜头同时缺少 `0x49` 与 `0x3c`，或 Sigma 类合成镜头缺少 `0x3c`，都只发出了位置命令。两组仿真的速度状态均为 `2`，错误列表为空，并合成了 `AF_LOCKSTATE_CMP`。测试应把「没有可用驱动」「指令接受」「反馈更新」和「光学命中」分别记录。 [速度派发与界面状态合成](emulator/afc_harness.py#L621)
- **验证次序。** 优先覆盖逐项缺能力、整组不齐但速度命令仍可用、位置和速度回退到不同路径，以及完全缺少速度驱动。每类都需要看到派发、位置反馈时效、退出方式和光学结果。旧基础能力模型主要覆盖整组关闭的情况，不能概括上述组合。以上差异已在原厂代码及合成输入中定位，实际 Sigma 镜头声明与响应仍需逐型号确认。

## 6. AF-C 切换到 MF 的停止条件

既有名为模式切换的测试每组都新建会话。其冷启动 AF-S、AF-C、DMF 使用同一驱动路径，MF 只检查没有发新对焦指令。此次在同一会话保留尚在运动的镜头状态，再把测试模式由 AF-C 改为 MF。Sony 类与 Sigma 类结果相同：没有新增对焦指令，仿真界面状态为 `CLEAR`，虚拟马达仍处于运动状态。再推进一拍，位置从 `0x5000` 走到 `0x5400`。这证明测试框架遗漏了取消与停转过程，实机是否继续运动仍待验证。 [现有模式测试](tests/test_afc_restrictions.py#L448) · [MF 分支与合成上报](emulator/afc_harness.py#L602)

真机对照应采用原厂直连，并按入口记录切换。机身快捷键有按住和切换两种，带 AF/MF 拨杆的镜头以拨杆为优先。照片 DMF 是完成 AF 后转环微调。Full Time DMF 在 AF-C／AF-A 连拍中只在 Lo 档开放，且有镜头例外。视频 AF Assist 会在松开对焦环后继续对新目标自动对焦，视频 MF 也可在指定操作下临时触发 AF。量测单纯的 AF-C→MF 时，隔离半按快门、AF On、主体识别 AF 和转动对焦环等输入，再分别记录各入口的焦点轨迹和是否出现非预期重新驱动。 [Sony AF/MF 快捷键](https://helpguide.sony.net/ilc/2360/v1/en/contents/0405_af_mf_control.html) · [Sony DMF](https://helpguide.sony.net/ilc/2360/v1/en/contents/0405_dmf.html) · [Sony Full Time DMF](https://helpguide.sony.net/ilc/2360/v1/en/contents/211h_fulltime_dmf.html) · [Sony AF Assist](https://helpguide.sony.net/ilc/2360/v1/en/contents/202h_AF_assist.html) · [Sony 视频操作](https://helpguide.sony.net/ilc/2360/v1/en/contents/0301_shooting_movies.html)

应以具体型号与固件作为对照条件。Sigma 明列 50mm F1.4 DG DN Art 的 Sony E 版支持视频 AF Assist。第一代 24–70mm F2.8 DG DN Art 曾修复搭配 α7S III 使用 MF／DMF 时手动放大被取消的情况，该公告适用于 α7S III。两条厂商证据可用于界定预期行为及测试入口。 [Sigma 50mm 产品规格](https://www.sigma-global.com/en/lenses/a023_50_14/) · [Sigma 24–70mm 固件公告](https://www.sigma-global.com/en/news/2021/03/26/13592/)

## 7. 高速光圈的能力声明可以优先于型号名单

`0xa91d3c` 的原版指令表明，在 `cmd 0x3d` 可用且 `P[0x15c]` bit 7 为 `1` 时，直接采用 `P[0x15f]` bit 7 的值。其他情况下才按型号名单判断。因此，名单内镜头也可以明确报告不支持。旧 F-08 和 Python 镜像用 `两个位为真或命中名单` 计算，在明确拒绝时会高估支持。`0xa97bea` 附近再将原始 `0/1` 转成 AP 属性 `0x1639` 的枚举 `1/2`，比较时应保留各层的原始值与含义。 [原报告 F-08](../third-party-lens-research/REPORT.md) · [Python 镜像](../third-party-lens-research/tests/test_lens_restrictions.py#L179)

| 合成镜头声明，`cmd 0x3d` 可用 | 名单内测试 ID 的原始结果 | 名单外 Sony 类测试 ID 的原始结果 |
|---|---:|---:|
| 未声明，`P[0x15c]` bit 7 为 `0` | `1` | `0` |
| 明确拒绝，两个位为 `1/0` | `0` | `0` |
| 明确支持，两个位为 `1/1` | `1` | `1` |

**光圈执行数据还要单独核验。** 原版 `0xa8437e` 检查 `0x51` 至 `0x53` 等条件，`0xa8440a` 检查另一组扩展位，`0x407a14` 给出各类标定数据的准入。合成镜头的高速光圈原始判断仍为 `1`（AP 枚举为 `2`）时，单独缺少 `0x52` 就能让命令组检查返回 `0`。单独去掉 `0x0b`／`0x0e` 的数据声明时，命令组仍通过，数据准入为 `0/0`。这些测试只覆盖各自的门控，光圈响应与曝光一致性仍须实拍。可在恒定照明、固定快门和 ISO 下，对比各组连拍的逐帧曝光与合焦，光圈驱动的标准、对焦优先、静音优先分别记录。Sony 手册明确指出静音优先可能降低对焦速度。 [Sony AF 光圈驱动手册](https://helpguide.sony.net/ilc/2360/v1/en/contents/0405P_aperture_drive_af.html)

## 8. 防抖支持和实时位移同步分别判定

原版 `0xa91da8` 在检查型号范围之外，还读取 `cmd 0x08` 的参数。使用同一 Sony 类合成镜头时，部分 `P[0x5d]` 声明组合会让原始结果从 `1` 变为 `0`。旧的仅按 ID 预测 `0x2779` 的 Python 镜像漏掉这条条件。此处只确认位运算和结果，镜头厂商对这组位的完整定义仍未知。 [原报告 F-06](../third-party-lens-research/REPORT.md) · [现有镜像](../third-party-lens-research/tests/test_lens_restrictions.py#L169)

`0xa98c76` 另外检查数据对象状态、`DividedInfo 0x0a` 准入、`0x5b`／`0x5c` 命令支持与机身状态。在原版 CP 的合成对照中，Sony 类镜头的防抖属性返回 `1` 时，同步检查仍可为 `0`。只有数据对象处于对应就绪状态且其余条件满足时，同步检查才返回 `1`。同样的测试状态下，去掉 `0x0a` 数据声明或只去掉 `0x5c`，同步检查都会返回 `0`。这些结果支持分别验证机身属性、数据是否就绪、位置是否同步和最终抖动。Sigma 自带 OS 以及 Sony 视频菜单显示 Active，分别只能证明对应功能或菜单可用。 [Sony 协同防抖机身镜头兼容表](https://support.d-imaging.sony.co.jp/www/cscs/function/compatibility.php?area=gb&fnc=1002&id=hg&lang=en) · [Sigma 70–200mm OS 规格](https://www.sigma-global.com/en/lenses/s023_70_200_28/)

**拍摄对照须固定快门类型、驱动模式、镜头 OS 档和两端固件。** Sigma 曾为 E 卡口 100–400mm 修正不同快门类型和驱动模式下 OS 效果不一致，并说明 Ver.01 到 Ver.02 当时需要通过 Sigma 服务升级。150–600mm E 卡口的 Ver.03 公告同时列出 OS2 和 AF-C 改进，官方更新器按镜头序列号分流。若同时改变镜头固件与机身设置，无法把变化单独归因给机身。 [Sigma 100–400mm E 更新](https://www.sigma-global.com/en/news/2021/07/15/15573/) · [Sigma 150–600mm E 更新公告](https://www.sigma-global.com/en/news/2023/05/25/20753/) · [Sigma 150–600mm 官方更新器](https://www.sigma-global.com/en/support/firmware/s021_150_600_5_63/)

## 9. 畸变标定、裁切和后期补偿

- **固件依据独立的光学校正缓存。** `0xa9835e` 先检查挂载和卡口状态。高精度能力未声明时，`0xab7898` 使用光学校正模块的缓存 ID。原版 `0x41e292` 和 `0x41e79c` 分别有清零和写入该记录的指令。用同一名单内测试 ID，在合成镜头正常挂载的测试状态下，缓存未填充时返回 `0`，填充为同一镜头 ID 后返回 `1`。名单外对照两次都返回 `0`。已有模型只传一个 ID，无法确认换镜或唤醒时的更新顺序。实测应保留关机换镜、开机首张以及唤醒首张的 RAW+JPEG，并检查镜头信息和图像边缘。 [现有 19 点模型](../third-party-lens-research/tests/test_lens_restrictions.py#L192) · [原报告 F-09](../third-party-lens-research/REPORT.md)
- **记录格式与画面畸变分别测。** `0xb3b5a2` 附近的路径会把 `0x13`、`0x10` 或 `0x0b` 写入同一记录字段。字节值只能确认走了哪条格式路径，实际校正精度要以图像对照为准。固定三脚架、焦距和对焦距离，以网格或直线标靶比较几何变形、边缘裁切及 RAW 开发软件实际采用的校正。Sony 明确说明，视频 Active／Dynamic Active 会把畸变补偿锁在 Auto，且两档的裁切不同。对比两档时需要把视角变化与残余抖动分别量测。有些镜头单独也会锁定 Auto，Sigma 24–70mm DG DN II 手册则建议可用时设为 Auto。 [Sony 镜头补偿](https://helpguide.sony.net/ilc/2360/v1/en/contents/0414M_lens_comp.html) · [Sony 视频 SteadyShot](https://helpguide.sony.net/ilc/2360/v1/en/contents/0412B_movie_steadyshot.html) · [Sigma 24–70mm II 手册](https://www.sigma-global.com/en/support/download/24-70mm%20F2.8%20DG%20DN%20II%20A024.pdf#page=1)
- **后期救援先用样片验证。** Sony 的 α7C II Catalyst 元数据防抖覆盖 Off、Active、Dynamic Active 的适用录制条件，排除自动构图、构图稳定以及 S&Q 等模式。若项目依赖此方式，应先检查原始片段有防抖元数据标记，并用实际导出验证所需裁切余量。呼吸补偿按另一份机身和镜头兼容表核对。 [Sony Catalyst 防抖兼容表](https://support.d-imaging.sony.co.jp/www/cscs/function/catalyst.php?area=gb&fnc=1012&lang=en) · [Catalyst 元数据检查说明](https://helpguide.sony.net/di-app/cpv3/v1/en/contents/0401_stablization.html) · [Sony 后期呼吸补偿兼容表](https://support.d-imaging.sony.co.jp/www/cscs/function/catalyst.php?area=gb&fnc=1011&lang=en)

第 7 至 9 节均以原版 2.01 指令和合成声明复测。当前已确认独立门控、缓存读取与格式分支。具体 Sigma 镜头的标定原始内容、光圈曝光波动及防抖效果仍缺真机样片。
