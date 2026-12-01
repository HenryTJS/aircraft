# 在线会话 API

日期：2026-11-30。当前只开放 `L1-13`。

## 定位

`/api/asof` 是“按 cycle 查一行快照”。`/api/sessions/*` 是“帧进来，会话连续维护当前状态”。

热路径不调用 LLM，不读全寿命 `n_f`，不返回 `t85`、`t50` 或剩余寿命。数值只来自已喂入的帧。

## 接口

```text
POST /api/sessions                 建会话
POST /api/sessions/{id}/frames     批量喂帧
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

## 状态

```json
{
  "session": "...",
  "gid": "L1-13",
  "asof": {"cycle": 1000.0, "cum_hits": 79, "n_frames": 1},
  "state": {
    "last_hits": 79,
    "hit_rate_h": 284400,
    "recent_median_rate_h": 284400,
    "last_energy": 123.4,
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

`pzt_age_cycles` 是当前 cycle 减去最近 PZT 状态 cycle，不插值。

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

回答只包含当前 cycle、累计 hits、本帧 hits、速率、最近 PZT 状态和 age。

如果问题直接问 `t85`、`t50`、剩余寿命、何时失效，回答仍给当前状态，同时明确“在线会话不能给出这些值”。这不是把问题全部拒掉，而是只回答会话里有证据的部分。

## 约束

- 只支持 `L1-13`；其他 gid 返回 400。
- 会话在内存中，不持久化；进程重启丢失。
- 单进程；多 worker 不共享会话。
- 没有鉴权；只用于本机。
- `pause` 后 `/frames` 返回 409；`resume` 后可继续。
- `reset` 清空状态、事件和暂停标记。
- 这不是完整的流式接入：客户端仍需自己把原始数据切成帧并批量发送；服务端不做 `DTA` 解析。

## 测试

`web.tests.test_session` 6/6：

- 建会话、批量 ingest、累计量正确
- 乱序批次 409，且状态不被半批污染
- pause/resume/reset
- PZT age 和回答
- 问 t85 时不编造值
- 未知 session/gid

全量测试计入 `web.tests.test_session`。

## 与离线接口的边界

| 接口 | 用途 | 是否给 t85 |
|---|---|---|
| `/api/ask` | 离线复评、claim/evidence | 可以，受时间门 |
| `/api/asof` | 单点快照 | 不给 |
| `/api/sessions/*` | 连续在线状态 | 不给 |

三者共用同一套数据文件，但不是同一个问题。不能把会话状态当成离线 `t85`，也不能把离线 `t85` 当成在线预测。
