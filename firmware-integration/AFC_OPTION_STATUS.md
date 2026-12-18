# AF-C 候选补丁的固件集成进度（截至 2026-12-18）

本文记录 Phase 6 候选补丁进入 [`a7c2-tools`](https://github.com/JackZhou16/a7c2-tools) 固件构建器后的状态。实现代码与测试留在该仓库（PolyForm Noncommercial 许可），本仓库只收录结论与证据索引。**离线反汇编与仿真通过不等于实机安装或实拍验证。**

## 1. 当前状态

| 项目 | 状态 |
|---|---|
| 集成位置 | `a7c2-tools` 的 `dev` 分支，PR [QAQLeonard/a7c2-tools#122](https://github.com/QAQLeonard/a7c2-tools/pull/122)（OPEN，尚未合并） |
| 模块 | [`src/looks/looktool/thirdpartylens.py`](https://github.com/JackZhou16/a7c2-tools/blob/dev/src/looks/looktool/thirdpartylens.py) |
| 测试 | [`dev/desktop/test_third_party_lens.py`](https://github.com/JackZhou16/a7c2-tools/blob/dev/dev/desktop/test_third_party_lens.py) |
| 默认 | **关闭**；桌面端固件页与构建器中单独勾选 |
| 写入范围 | 仅 [`P2a_afc_zmask_data_only`](../afc-restriction-research/patches/P2a_afc_zmask_data_only.patch.json)：`cpapp-b.bin` 文件偏移 `0x2fce70`（VA `0x404e70`）4 字节 `00 0c 00 00 → ff 0f 00 40`，不改任何指令 |
| 恢复 | 窗口登记在 `factory-layout-2.01.json` 原厂恢复区；关闭选项逐字节写回原值 |
| 实机 | **未验证**。各品牌副厂镜头的 AF-C 实拍验收仍按 [`HARDWARE_VALIDATION.md`](../afc-restriction-research/HARDWARE_VALIDATION.md) 待执行 |

## 2. 时间线

| 日期 | 提交 | 变化 |
|---|---|---|
| 2026-12-11 | `b65adaf` | 首次集成：10 字节 = `P2a`（`z_mask[8..11]` 4 字节）+ `P2b`（`0xa9936a/6e/8a` 三条指令共 6 字节） |
| 2026-12-14 | `cb8bf25` | 复审后**撤回 `P2b`**，选项只保留 `P2a` 的 4 字节纯数据改动 |

## 3. 撤回 `P2b_cmd3d_afc_caps` 的原因

复审 `cmd 0x3d` 能力清洗函数 `0xa99352` 时发现，`P2b` 的三条指令改动除了保留文档所述的 AF-C 字节外，还：

- 保留了 `P[0x178]`；
- 保留了 `P[0x162]` 的**全部**位，而 bits 1..5 会进入非 AF-C 路径。

因此 `P2b` 实际解锁的范围大于 [`PATCH_CANDIDATES.md`](../afc-restriction-research/PATCH_CANDIDATES.md) 中“仅保留 AF-C 能力字节”的描述，不再作为推荐配套补丁。现在的处理是：

- 原厂清洗器 `0xa99352..0xa99392` 被当作**必需守卫**：字节与原厂不同时拒绝规划；
- `P2b` 写过的三处指令窗口（raw `0x99136a`、`0x99136e`、`0x99138a`，各 2 字节）作为 `RETIRED_FACTORY_WINDOWS` 继续留在原厂恢复区，已运行过早期版本的机身仍可被恢复；
- 不带 `P2b` 时，`cmd 0x3d` 中 `P[0x160]` 16-bit 行程标志仍被清零，目标对焦位置的 `0x7FFF` 限幅（`AFC-R03`）**仍然存在**。只放开异步命令通道（`AFC-R02`），不放开量程。

若以后要重新放开 `P[0x160]`/`P[0x176..0x177]`，需要按位重新设计，只保留经逐一核对消费点的位，并重新做 Group A–F 仿真。

## 4. 离线证据（`cb8bf25`）

- 4 字节写入范围与往返：启用/关闭只动 `z_mask[8..11]`，其余字节逐字节不变；
- 守卫：上下文、部分写入、冲突字节均拒绝；
- Thumb-2 仿真：`z_mask` 放开 `0x41..0x4a, 0x5f`；`cmd 0x3d` 清洗器在补丁后行为与原厂一致；
- 原厂恢复区覆盖新窗口与三处已撤回窗口，摘要匹配；
- 设置 `A7C2_FIRMWARE_ROOT` 时，在官方 2.01 `cpapp-b.bin` 上确认只有这 4 个数据字节变化。

## 5. 待办

1. PR #122 合并后在机身上做 `HARDWARE_VALIDATION.md` 的 LIF 被动抓包，确认副厂镜头确实开始使用 `0x41..0x4a, 0x5f`；
2. Sony 原厂镜头回归（预期零变化）与不声明高阶命令的旧副厂镜头（Group F）回退；
3. 量程限幅（`P[0x160]`）的按位方案，见 §3。
