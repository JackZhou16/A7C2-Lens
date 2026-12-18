# Phase 9：原厂镜头光学校正与第三方镜头颜色适配（2026-12-18）

研究问题：Sony 原厂镜头的暗角、色差、畸变和偏色校正数据从哪里来、怎样进入成像引擎；能否在机身里替 Sigma 等第三方镜头完成类似原厂 E 卡口的计算；能否用色卡和平场测量做深度标定。

全部是离线工作（静态反汇编，以及在 Unicorn 里运行原版 `cpapp-b.bin` 的函数）。没有构建或刷写固件，没有连接相机，也没有实拍。

## 文档

| 文件 | 内容 |
|---|---|
| [`2026-12-18-lens-correction.md`](2026-12-18-lens-correction.md) | 原厂镜头校正的数据来源、处理链和改写可行性；复核并修正 Phase 7 的部分结论 |
| [`2026-12-18-body-data-and-option2.md`](2026-12-18-body-data-and-option2.md) | 机内数据盘点、往机身加数据、色卡/平场标定方法、方案二（送引擎处挂钩）深度检查 |
| [`2026-12-18-alternatives-and-body-side-compute.md`](2026-12-18-alternatives-and-body-side-compute.md) | 全部备选方案对比；机身替 Sigma 计算原厂 E 卡口式光学曲线的可行性与算法 |

## 主要结论

- E 卡口镜头的校正曲线全部来自镜头 ROM，经 LIF 传给机身；机身不存任何 E 卡口镜头的颜色数据。
- 类型 `0x03` 曲线更像出瞳距离，而不是 Phase 7 所说的色彩暗角：引擎取 `0x4000/|v|` 后结合机身自己的传感器标定处理边缘偏色。
- `OldAmtCL.bin` 加载区 450,000 字节，文件只用了 161,766 字节；Sony 代码不检查文件大小，尾部约 288 KB 可放自定义数据（加载器行为未验证）。
- 静态照片送引擎处 `0x34d520` 的挂钩点已在 Unicorn 中验证：修正只落在出瞳和 R/B 色差字段，且不影响取景和 ARW 标签。
- 机身替 Sigma 计算光学曲线可行：A 卡口路径的焦距/距离/光圈换算、解码器和三线性插值都可复用；难点在测量和单位标定。

## 脚本（`scripts/`）

只读取研究者自己从官方升级包解出的 retail 2.01 文件，不附带任何固件字节：

```bash
pip install unicorn
python lens-correction-research/scripts/inspect_lens_correction.py --cp cpapp-b.bin --emulate
python lens-correction-research/scripts/decode_oldamtcl.py --cp cpapp-b.bin --oldamtcl OldAmtCL.bin --lens 0x3f
python lens-correction-research/scripts/emulate_ec_hook.py --cp cpapp-b.bin
```

`inspect_lens_correction.py` 不加 `--emulate` 时只用标准库。
