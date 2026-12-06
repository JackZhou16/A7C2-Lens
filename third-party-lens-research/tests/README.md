# 自动化验证测试集说明

本测试集直接读取未修改的 Sony ILCE-7CM2 官方 2.01 ALLLANG 固件二进制与 [`lens_restriction_db.json`](../lens_restriction_db.json)，执行只读校验与反事实门控仿真，不生成刷写包、不修改原厂安全机制。

## 运行方式

需自行在本地准备 Sony 官方 2.01 固件解包目录（参考 [`chocotan/a7c2-qemu`](https://github.com/chocotan/a7c2-qemu)）并通过环境变量指定路径（若未提供专有固件二进制，测试集会自动跳过依赖原生二进制的校验用例，仍可执行结构与协议级测试）：

```bash
export A7C2_SONY_DIR=/path/to/sony-firmware-dir
export A7C2_QEMU_DIR=/path/to/a7c2-qemu
python3 -m pytest -v third-party-lens-research/tests/test_lens_restrictions.py
```

## 覆盖范围

1. **固件与二进制 SHA256 完整性校验**：校验 `BODYDATA.DAT`、`appFw.so`、`cpapp-b.bin`、`libObj.so`、`libInfraLensCommunicator.so`、`OldAmtCL.bin`、`lensfile.bin` 的字节数与 SHA256。
2. **数据库结构与 Phase 5 12 字段校验**：验证 F-01 ~ F-17 全部 17 项发现覆盖 Phase 4 全部 6 类限制，且全部 40+ 代码/数据窗口字节与 SHA256 与原厂未修改固件逐字节一致。
3. **原始机器指令与二进制查找表校验**：直接解码 Thumb-2 `BL` 调用点（`0xa9902a` 12 处、`0x407a14` 10 处、`0xa9835e` 37 处）、AArch64 `MOVZ` 属性 ID、6 个 `DividedInfo` RTTI 虚表、90 项 CP ZPD 表、57 项 `lensfile.bin` VX 档案、32 项 `OldAmtCL.bin` 目录与 10/13/8/14 支原厂白名单/兜底表。
4. **反事实位级门控仿真**：对比原厂非白名单 ID (`0xBFFE`) 与第三方全能力 ID (`0xC000..0xFFFE`) 在完全相同的能力声明下的门控输出差异。
5. **上游 `a7c2-qemu` 回归核验**：运行 `report/lens-init-contract/verify_product_enum.py` 确认 53/53 断言通过。
