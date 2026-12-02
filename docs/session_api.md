# 在线会话 API

日期：2026-12-01。当前对 `prefix/registry.json` 中 53 个有前缀的试件开放：L1 29 组和 main 24 组；没有前缀的 F-MOC 仍返回 400。

## 定位

`/api/asof` 是“按 cycle 查一行快照”。`/api/sessions/*` 是“帧进来，会话连续维护当前状态”。`/advance` 是服务端从已构建前缀补帧，供看板播放使用。

热路径不调用 LLM，不读全寿命 `n_f`，不返回 `t85`、`t50` 或剩余寿命。数值只来自已喂入的帧。

## 接口

```text
POST /api/sessions                 建会话
POST /api/sessions/{id}/frames     批量喂帧
POST /api/sessions/{id}/advance    按 cycle 从已建前缀补帧
GET  /api/sessions/{id}            当前快照
GET  /api/sessions/{id}/events     SSE 事件
POST /api/sessions/{id}/ask        就当前时刻提问
POST /api/sessions/{id}/pause      暂停
POST /api/sessions/{id}/resume     恢复
POST /api/sessions/{id}/reset      清空
```

建会话：

```json
{"gid": "L1-13"}
```

帧格式：

```json
{
  "frames": [
    {"cycle": 1000.0, "hits": 79, "energy": 123.4,
     "pzt": {"cycle": 998.0, "D": 0.036, "tof_drift_us": 2.75}}
  ]
}
```

`frames` 每批 1–5000 条。`cycle` 必须严格递增；整批先校验，再写入，坏帧不会留下半批状态。

`/advance` 用于主看板播放：

```json
{"cycle": 12345.6}
```

服务端只把 `prefix` 中 `(last_cycle, cycle]` 的行追加进会话，不读请求之后的帧。主样本的 `hits` 为 0，能量和 CElog 走 `energy/ce_log` 字段。

## 状态

```json
{
  "session": "...",
  "gid": "L1-13",
  "dataset": "L1",
  "resolution": "frame-1s",
  "kind": "hits",
  "asof": {"cycle": 1000.0, "cum_hits": 79, "cum_energy": 0.0, "n_frames": 1},
  "state": {
    "last_hits": 79,
    "hit_rate_h": 284400,
    "recent_median_rate_h": 284400,
    "last_energy": 123.4,
    "last_ce_log": null,
    "pzt": {"cycle": 998.0, "D": 0.036, "tof_drift_us": 2.75},
    "pzt_age_cycles": 2.0
  },
  "boundary": {
    "axis": "cycle",
    "t85_available": false,
    "contains_future": false,
    "reason": "append-only prefix; no final n_f and no full-life t_x"
  }
}
```

`resolution` 来自前缀注册表，现在是 `frame-1s` 或 `window-0.1s`。`kind="hits"` 时看 `cum_hits/last_hits`；`kind="energy"` 时看 `cum_energy/last_energy/last_ce_log`，此时 `cum_hits` 为 0。`pzt_age_cycles` 是当前 cycle 减去最近 PZT 状态 cycle，不插值。C1/C2 的 `frame-1s` 是 hit 轴；cycle 仍是 campaign anchor 映射，不是逐秒载荷。

## 事件

SSE 首帧是 `state`，之后按需推：

```text
state
data_gap
pzt_update
rate_spike
```

`data_gap` 的当前判据是相邻帧 cycle 差大于 2。`rate_spike` 是当前 hits 大于最近 30 帧中位数的 4 倍，至少 10 帧后才启用。它们是提示事件，不是损伤结论。

不推 `threshold_crossed`。在线没有全寿命总 hits，不能计算 `HI=cumsum(hits)/sum(hits)`。

## 提问

`POST /api/sessions/{id}/ask`：

```json
{"question": "现在状态怎么样"}
```

回答只包含当前 cycle、累计 hits/能量、本帧 hits/能量、速率、最近 PZT 状态和 age。main 组走能量口径，不把 `cum_hits=0` 当成没有数据。

如果问题直接问 `t85`、`t50`、剩余寿命、何时失效，回答仍给当前状态，同时明确“在线会话不能给出这些值”。这不是把问题全部拒掉，而是只回答会话里有证据的部分。

## 约束

- 只支持 `prefix/registry.json` 中 53 个有前缀的试件；F-MOC 返回 400。
- 会话在内存中，不持久化；进程重启丢失。
- 单进程；多 worker 不共享会话。
- 没有鉴权；只用于本机。
- `pause` 后 `/frames` 返回 409；`resume` 后可继续。
- `reset` 清空状态、事件和暂停标记。
- `/frames` 仍需客户端自己切帧；`/advance` 只从已建前缀补帧，不在线解析 `.DTA`。

## 测试

`web.tests.test_session` 10/10：

- 建会话、批量 ingest、累计量正确
- 乱序批次 409，且状态不被半批污染
- pause/resume/reset
- PZT age 和回答
- 问 t85 时不编造值
- 未知 session/gid
- main-016 以能量轴接入，`kind=energy`
- L1-06 从 1 s 前缀 advance
- 重复 cycle=0 的行合并为一帧，累计 hits 不丢

全量测试计入 `web.tests.test_session`。

## 与离线接口的边界

| 接口 | 用途 | 是否给 t85 |
|---|---|---|
| `/api/ask` | 离线复评、claim/evidence | 可以，受时间门 |
| `/api/asof` | 单点快照 | 不给 |
| `/api/sessions/*` | 连续在线状态 | 不给 |

三者共用同一套数据文件，但不是同一个问题。不能把会话状态当成离线 `t85`，也不能把离线 `t85` 当成在线预测。
