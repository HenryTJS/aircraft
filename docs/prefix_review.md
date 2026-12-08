# 53 组 as-of 前缀三级审查

日期：2026-12-01。范围：L1 29 组 + main 24 组，不含 L2、F-MOC。

## 一、事实来源

| 项目 | 事实 | 来源/命令 |
|---|---|---|
| L1 组数 | 29 | `cases/l1.json` |
| L1 帧级 | 15 组 C3/C4 | raw `.DTA` 1 s 事件表 + raw FBG，`tools/build_prefix_1s.py --all` |
| L1 1 s C1 | 5 组 | raw `.pridb` 1 s 分箱 + FBG 块锚时间映射，`tools/build_prefix_1s.py --c1c2` |
| L1 1 s C2 | 9 组 | raw `.pridb` 1 s 分箱 + DFOS 段锚时间映射，`tools/build_prefix_1s.py --c1c2` |
| main 组数 | 24 | 003–014、016–027，排除 001/002/015 |
| main 来源 | 24 个 CSV | `SpectralEnergy`，0.1 s/行，5 Hz；AE 记录段只到 3144.1 s |
| 前缀总数 | 53 | `prefix/registry.json` |
| 前缀文件 | 53 个 `.npz` | `prefix/`，已 gitignore |

生成命令：

```bash
conda run --no-capture-output -n xjtushm python tools/build_prefix.py --all
# built=29 skipped=0

conda run --no-capture-output -n xjtushm python tools/build_prefix_main.py --all
# built=24 skipped=0

conda run --no-capture-output -n xjtushm python l1/ae_frames.py --frame-s 1 --tag 1s \
  --groups L1-06 L1-14 L1-22 L1-24 L1-25 L1-27 L1-29 L1-30 \
           L1-31 L1-34 L1-35 L1-36 L1-41 L1-44
conda run --no-capture-output -n xjtushm python tools/build_prefix_1s.py --all
# 15 C3/C4 dense 1 s prefixes
conda run --no-capture-output -n xjtushm python tools/build_prefix_1s.py --c1c2
# 14 C1/C2 dense 1 s prefixes, campaign anchor cycle

conda run --no-capture-output -n xjtushm python tools/build_prefix_registry.py
# total=53 L1=29 main=24
```

前缀文件不写 `t85`、`n_f`、全寿命总 hits、全寿命总能量。`web/asof.py` 在导入时扫描 `prefix/*.npz`，API 只按 `searchsorted(..., side="right") - 1` 取不晚于查询时刻的行。

## 二、逻辑检查

1. **未来不变性**：C3/C4 15/15、C1/C2 14/14、main-016 通过截断检查；其余 main 组走同一生成逻辑，未逐个截断。
2. **全量 API**：53/53 组在中点查询返回 `status=ok`，无 `t85_pct`、无 `n_f`，`contains_future=false`。
3. **别名**：`L1-xx`、`main-xxx`、纯数字 `xxx` 均归一；未知 `L1-99` 仍 404。
4. **寿命分数**：`life=1` 只对 `main-016` 开放；L1-13 返回 400；`main-003` 不返回 `life`。
5. **C2 轴**：C2 用 raw `.pridb` 1 s hits；cycle 用 DFOS 段锚 `_cycle_of` 映射，先 clip 到 `n_f` 再单调化；`resolution="frame-1s"`、`cycle_quality="anchor"`。
6. **C1 轴**：C1 用 raw `.pridb` 1 s hits；cycle 用 FBG 块锚 `_cycle_of` 映射；`resolution="frame-1s"`、`cycle_quality="anchor"`。
7. **main 轴**：main 包时间轴是秒，`cycle=t_s*5`；看板 `SHM_CURRENT()` 对 main 显式乘 5，避免把 5000 秒当 5000 cycle。
8. **C3/C4 15 组 1 s 频率**：`cases/l1.json` 的名义频率，`cycle` 不再用全寿命 `n_f` 反解；首个 FBG burst 之前及长停录段用当前秒 AE 活动/静默判据。末端 cycle 只作一致性校验；L1-30/34 标 `nominal-unverified`，L1-31/36 标 `nominal-low`。响应带 `cycle_source`、`f_hz_source`、`f_nominal_hz`、`cycle_quality`。
9. **测试**：`web.tests.test_asof` 21/21；全量 119/119，420.163 s。

## 三、未证实与边界

- L1-13 的 `1.126 Hz` 是分组 A 的名义频率，来自既有 `ae_cycle` 审查，不是该 run 的 `n_f` 反解；如果试验台实际频率偏离，cycle 会成比例偏。它仍不是编码器实测 cycle。
- C1/C2 的 hit 轴是真 1 s；cycle 不是逐秒载荷或编码器实测，而是 C1 FBG 块锚 / C2 DFOS 段锚的时间映射。不能写成“29 组 cycle 也逐秒在线”。
- C2 的 `_cycle_of` 是项目现有 anchor 产线，和 raw `.pridb` 的关系是“同一项目口径”，不是本轮独立物理复算。
- C1 的 FBG 块锚不按 `n_f` 归一；C2 的 DFOS 段锚用 `n_f` 做段归一化，并 clip 到 `n_f`。C2 的 cycle 不是严格因果轴；`cycle_quality="anchor"` 只表示末端对齐。查询超过末端时用 `beyond_prefix` 标注。
- main 的 `cycle` 来自 0.1 s 行与 5 Hz 假设，不是编码器实测；24 组只建了前缀，没有逐个看板验证。016 的 AE 记录段只到 3144.1 s，短于应变文件的 5011.7 s。016、017、018、019、020、022 的应变/光纤文件经过对齐修复，三者名义采样率都是 0.1 s，但长度不同，不能用修复后的时间列反推 AE 采样。
- main-016 的纯 Bayes 寿命分数在末帧仍明显偏低（71.83% 对 100%），只能读区间上沿和趋势，不能当 RUL 或精确寿命。
- 看板主指标 `D` 是 CDIO 融合预测，在线卡是纯 Bayes 寿命分数；两者不是同一个估计器。
- 当前只有按 cycle 的快照查询，没有 append/增量/SSE；前端播放仍是回放定时器，不是真实流式接入。
- L2、F-MOC 没有在线前缀；`prefix/` 是生成产物，不入库。
- `prefix/registry.json` 也是生成产物；审查记录保留在本文，不随前缀文件入库。

## 结论

53 组前缀的生成、注册、查询通过；未来截断检查覆盖 C3/C4 15 组、C1/C2 14 组和 main-016，其余 main 组未逐个截断。可以作为“离线复评 + 在线快照”的当前实现，但不能据此宣称已完成逐秒 cycle 的在线监测、RUL 预测或全量数据接入。
