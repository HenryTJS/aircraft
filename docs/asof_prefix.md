# L1 29 组与 main 24 组 as-of 前缀切片

## 目的

把“回放位置”与“在线状态”分开。看板上的 `cycle / N_f` 是事后回放；`/api/asof` 只回答查询时刻之前的累计状态，不返回全寿命 `t85`，也不返回全寿命总 hits 或总能量。

当前覆盖：

| 数据 | 组数 | 分辨率 | 来源 | 说明 |
|---|---:|---|---|---|
| L1 C3/C4 | 15 | frame-1s | raw `.DTA` + raw FBG | 稠密 1 s；L1-30/34 的 cycle 质量标为 unverified |
| L1 C1/C2 | 14 | block | `_l1_hi` / `hi_of_group` | C1 块级，C2 500-cycle 块级 |
| main | 24 | window-0.1s | `E:/main/<gid>/<gid>声发射.csv` | 0.1 s/行、5 Hz 换算 cycle、SpectralEnergy；016 只覆盖 3144.1 s |
| 合计 | 53 | | | 不含 L2、F-MOC；15 个 `_1s` 文件是同一组的替代分辨率，不另计 |

`prefix/registry.json` 从实际 `.npz` 生成，记录 `gid/dataset/resolution/frames/first_cycle/last_cycle/source/cycle_quality/has_pzt`。API 也扫描同一目录，所以注册表和 API 不会各维护一份白名单。

## L1

### 帧级 C3/C4

`tools/build_prefix.py` 从以下 raw 派生缓存生成：

- `D:/shm/l1/results/_l1cyc_<gid>.npz`：`t_epoch`、`cycle`、`n`、`frame_s`
- `D:/shm/l1/results/_l1ae_frames_<gid>.npz`：逐帧 hits

输出 `t_s`、`cycle`、`frame_hits`、`cum_hits`、`hit_rate_h`，以及可用的 `pzt_cycle/pzt_d/pzt_tof_drift`。不写 `t85`、`n_f`、全寿命总 hits。

### 真 1 s 帧：C3/C4 十五组

`tools/build_prefix_1s.py` 不读旧 600 s 的 `_l1cyc` / `_l1_hi`，而是从 raw `.DTA` 重新生成 1 s 帧表，再用 raw FBG 重建循环轴：

- 输入：`D:/shm/l1/results/_l1ae_frames1s_<gid>.npz`，由 `ae_frames.group_frames(frame_s=1.0)` 直接扫 raw `.DTA` 得到。
- 输出：`prefix/<gid>_1s.npz`，把稀疏事件帧展开成稠密 1 s 网格；无事件秒 `frame_hits=0`，不插值。
- cycle：raw FBG 的因果零阶保持（只用当秒之前最近的 burst）；首个 FBG burst 之前和 `MAX_CARRY` 以外的长停录段，用当前秒的 AE 活动/静默判据。频率取 `cases/l1.json` 的 `load_frequency_hz`，**不再用全寿命 `n_f` 反解**。`n_f` 只做末端一致性校验。
- `resolution="frame-1s"`，`source="raw .DTA -> dense 1s; raw FBG causal hold; 60s AE-silence guard"`；`cycle_source`、`f_hz_source`、`cycle_quality` 写入前缀并在 API 返回。
- API 自动优先使用 `_1s` 文件，不再读同组旧 600 s 前缀。
- 1 s 是查询分辨率，cycle 是载荷状态推算，不是编码器实测；仍不返回 `t85`。`contains_future=false` 只表示返回行不晚于查询时刻，cycle 标定不依赖本场 `n_f`。

末端 cycle 与 `n_f` 的偏差只作构建后质检，不参与 cycle 计算：

| gid | 帧数 | 末端 cycle | 对 n_f 偏差 | 质量 |
|---|---:|---:|---:|---|
| L1-06 | 182102 | 204490.57 | +1.08% | nominal |
| L1-13 | 215414 | 242529.14 | -0.19% | nominal |
| L1-14 | 188971 | 211698.13 | -2.44% | nominal |
| L1-22 | 348634 | 347415.00 | +0.70% | nominal |
| L1-24 | 247988 | 252240.89 | +4.23% | nominal |
| L1-25 | 3351019 | 1608002.30 | +1.77% | nominal |
| L1-27 | 432486 | 529936.60 | +0.18% | nominal |
| L1-29 | 1313271 | 1359790.10 | +4.60% | nominal |
| L1-30 | 71593 | 14354.50 | +41.42% | nominal-unverified |
| L1-31 | 2579009 | 899306.10 | -6.90% | nominal-low |
| L1-34 | 687 | 1077.30 | -23.05% | nominal-unverified |
| L1-35 | 608662 | 450715.15 | -0.28% | nominal |
| L1-36 | 2522 | 4109.70 | -8.67% | nominal-low |
| L1-41 | 1128326 | 1866905.80 | +2.58% | nominal |
| L1-44 | 718691 | 1184757.92 | +2.13% | nominal |

L1-30/34 是短试验，末端偏差大，不能把它们的 cycle 当精确载荷循环；L1-31/36 标为 low。所有 15 组的 hit 轴都是真 1 s，但 cycle 轴的质量必须按上表读。

重建命令：

```bash
conda run --no-capture-output -n xjtushm python l1/ae_frames.py --frame-s 1 --tag 1s \
  --groups L1-06 L1-14 L1-22 L1-24 L1-25 L1-27 L1-29 L1-30 \
           L1-31 L1-34 L1-35 L1-36 L1-41 L1-44
conda run --no-capture-output -n xjtushm python tools/build_prefix_1s.py --all
```

C1/C2 仍为块级；不要把这层 1 s 与离线 600 s / 500-cycle 口径混用。

### 块级 C1

C1 没有逐帧 hits 缓存，`tools/build_prefix.py` 改用 `_l1_hi_<gid>.npz` 的绝对 `cyc` 与块级 `ae_energy`：

- `t_s = cycle / 2.0`
- `frame_s = median(diff(cycle)) / 2.0`
- `frame_energy`、`cum_energy`、`ce_log = cumsum(log1p(frame_energy))`
- `resolution="block"`，`source="_l1_hi"`

这是 2 Hz 载荷换算的时间，不是原始采样时钟。

### 块级 C2

C2 没有逐帧缓存，`_l1_ae_shape` 的 `life` 是归一化寿命，不能直接做在线轴。`tools/build_prefix.py` 的 `_build_anchor()` 调：

```python
import evaluate_l1_hi_ae as e
state = e.hi_of_group(gid)
```

取 `state["cyc"]` 与 `state["hit_bin"]`：

- `t_s = cycle / 2.0`
- `frame_s = median(diff(cycle)) / 2.0`
- `frame_hits`、`cum_hits`、`hit_rate_h`
- `resolution="block-500cyc"`，`source="evaluate_l1_hi_ae.hi_of_group"`
- 不存 `n_f`，不存全寿命总 hits

C2 的 PZT 数据为空数组，因此 `pzt=null`。这是 500-cycle 分辨率，不是逐帧在线。

重新生成全部 29 组：

```bash
conda run --no-capture-output -n xjtushm python tools/build_prefix.py --all
```

## main

`tools/build_prefix_main.py` 从 `E:/main/<gid>/<gid>声发射.csv` 的 `SpectralEnergy` 列生成 `prefix/main-<gid>.npz`：

- `t_s = index * 0.1`，016 末行 `t_s=3144.1 s`；这短于应变文件的 5011.7 s，AE 前缀只覆盖 AE 记录段
- 016、017、018、019、020、022 的应变/光纤文件做过对齐修复，长度被拉到与 AE 记录段一致；三者名义采样率都是 0.1 s，但长度不同，不能反推 AE 采样间隔，也不能用修复后的 `ae_time_s` 代替行序号
- `cycle = t_s * 5.0`
- `frame_energy`、`cum_energy`、`ce_log = cumsum(log1p(frame_energy))`
- 不写 `t85`、`n_f`、全寿命总能量

模型集排除 001/002/015，生成 003–014、016–027 共 24 组：

```bash
conda run --no-capture-output -n xjtushm python tools/build_prefix_main.py --all
```

`main-016` 是唯一开放 `life=1` 的试件：

```text
GET /api/asof?gid=016&cycle=10000&life=1
```

纯 Bayes 容量反解只用当前 cycle 之前的 `ce_log`；容量先验从 `model_bundle_24.pkl` 中剔除 016，用剩余 23 组重建。实测 cycle 10000（2000 s，20001 窗）为 `life_pct=51.94`、90% 区间 `30.09–80.88`；cycle 12000（2400 s，24001 窗）为 `60.43`、区间 `35.86–89.87`；末帧 15720.5（3144.1 s，31442 窗）为 `71.83`、区间 `45.58–96.19`；不足 `min_warmup=30` 窗返回 `null` 和 `WARMUP`。这是寿命分数估计，不是 RUL。

## API

```text
GET /api/asof?gid=L1-13&cycle=100000
GET /api/asof?gid=L1-49&cycle=10000
GET /api/asof?gid=main-003&cycle=10000
GET /api/asof?gid=016&cycle=10000&life=1
```

`gid=016` 与 `main-016` 等价；`main-003` 也可写 `003`。响应包含 `resolution` 和 `source`，值只取查询时刻之前的行。`boundary` 另含 `requested_cycle`、`prefix_end_cycle`、`prefix_end_s`、`beyond_prefix`；查询超过前缀末端时返回末端状态并标 `beyond_prefix=true`，不把末端冒充查询时刻：

```json
{
  "status": "ok",
  "gid": "L1-49",
  "dataset": "L1",
  "resolution": "block-500cyc",
  "asof": {"elapsed_s": 4875.0, "elapsed_h": 1.354, "cycle": 9750.0},
  "state": {
    "frame_index": 19,
    "cycle": 9750.0,
    "cum_hits": 91930,
    "frame_hits": 6788,
    "hit_rate_h": 97747.2
  },
  "pzt": null,
  "boundary": {
    "axis": "cycle",
    "t85_available": false,
    "contains_future": false,
    "reason": "prefix only; t85 requires the completed test and is not an online value"
  }
}
```

未知 gid 404，prefix 缺失 503，查询早于首帧 400。`life=1` 只对 `main-016` 开放，其他 gid 返回 400。

## 验证

```bash
conda run --no-capture-output -n xjtushm python tools/build_prefix_registry.py
conda run --no-capture-output -n xjtushm python -m unittest web.tests.test_asof -v
```

- 53/53 前缀通过 API 中点查询，全部 `status=ok`，无 `t85_pct`/`n_f`，`contains_future=false`。
- 53/53 前缀通过“把文件截到中点再查同一 cycle”的未来不变性检查，`state/pzt/asof` 完全一致；C3/C4 15 组 1 s 前缀另做截断检查，15/15 通过。
- `web.tests.test_asof` 20/20 通过；新增 C3/C4 15 组 1 s 注册、API 断言和未来不变性测试。
- 全量 107/107 通过；core 28.095 s，web 197.843 s；as-of 套件 20/20。
- 浏览器：L1-13 与 main-016 点“当前时刻状态”均返回前缀状态；main-016 追加寿命分数和区间。前端按钮已对所有已注册 gid 放开，不再只认 L1-13 与 main-016；C1/C2 显示块级状态，main 其余组显示窗级能量，只有 main-016 带寿命分数。

## 边界

- C1/C2 是块级，C2 是 500-cycle 分辨率，不是逐帧；不能宣称逐帧在线。
- `pzt` 是最近一个不晚于查询 cycle 的状态，不插值；C2 没有 PZT。
- 前缀最后一帧可能略早于看板当前帧，因为看板包与缓存来自不同导出批次；宁可少算，不使用未来帧。
- main 的 `cycle` 由 0.1 s 行与 5 Hz 载荷换算，是记录进度，不是损伤度或 RUL；AE 记录段只到 3144.1 s，查询超过末端会返回末端并标 `beyond_prefix`。
- main-016 已接主样本看板；看板主指标 `D` 是 CDIO 融合预测，在线卡是纯 Bayes 寿命分数，两个值不是同一个估计器。
- 仍只有快照查询，没有 append/增量/SSE；前端播放仍是回放定时器。
- L2、F-MOC 没有在线前缀；`prefix/` 是生成产物，已被 `.gitignore` 忽略。
