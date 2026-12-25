# 使用指南 (Documentation)

适用于 iKuai Connect **1.4.0** 及以上版本；最低 Home Assistant 版本 **2026.9.0**，路由器需 **iKuai 4.0.222+**。

## 📑 目录

<details>
<summary>展开查看目录</summary>

- [配置](#配置)
- [事件与自动化](#事件与自动化)
- [服务](#服务)
- [数据与诊断](#数据与诊断)
- [常见问题](#常见问题-faq)

</details>

## ⚙️ 配置

### 1. 获取爱快个人 API 令牌

1. 登录爱快 4.0+ 管理后台。
2. 前往 **设备设置 → 登录管理 → 个人 API 令牌**。
3. 点击 **添加**，生成一个新令牌，并勾选所需权限：负载监控、终端监控、接口监控、系统升级、系统备份、安全管理（使用 [`call_api_service`](#自定义-api-调用) 调其他接口时需另勾对应权限）。
4. 复制生成的 **Token**。

### 2. 添加集成

1. 进入 **设置 → 设备与服务 → 添加集成**，搜索并选择 **iKuai Connect**。
2. 填写表单：

| 字段 | 说明 |
| :--- | :--- |
| **连接名称** | 自定义名称，用于区分多台路由器（默认 `iKuai Connect`，不可与已有条目重名）。 |
| **主机地址** | 必须为 **HTTPS**，如 `https://10.10.10.1`；末尾的 `/` 会自动去除。 |
| **个人 API 令牌** | 上一步获取的 Token（密码框输入）。 |

3. 提交时集成会请求 `/api/v4.0/monitoring/system` 校验地址与令牌，失败会提示「无法连接到 iKuai」。
4. 同一主机地址不可重复添加（提示「该 iKuai 路由器已配置过」）。条目标题为去掉协议的主机，如 `10.10.10.1`。

> 路由器自签 HTTPS 证书可直接使用，无需向 HA 导入证书。

### 3. 重新配置

条目页 → **重新配置**，可修改主机地址与 Token（连接名称不变）；校验通过后自动重载条目。令牌失效（HTTP 401 / 业务码 3007）时会由「重新认证」卡片自动提示，重填新令牌即恢复，无需删除条目。

### 4. 选项

条目页 → **配置**，保存后自动重载集成（选项流基于 `OptionsFlowWithReload`）。

| 选项 | 范围 | 默认 | 说明 |
| :--- | :--- | :--- | :--- |
| **数据更新间隔（秒）** | 5–300 | 15 | 协调器轮询周期；部分接口另有缓存，见[数据与诊断](#数据与诊断)。 |
| **全局离线判定缓冲时间（分钟）** | 1–60 | 1 | 终端追踪的默认离线缓冲，单个终端的设置会覆盖此值。 |
| **终端追踪管理** | 无 / 添加新的追踪终端 / 移除现有的追踪终端 | 无 | 选「无」时仅保存上面两项。 |

#### 添加追踪终端

1. 选择「添加新的追踪终端」并提交。集成扫描**在线终端**（最多 500 条）与**近期离线终端**（最近 200 条），列出尚未追踪的设备，格式为 `MAC | IP (名称)`；名称优先级：终端名 > 设备型号 > 备注括号内文字。
2. 在列表中**多选**要追踪的终端。
3. 逐个配置选中终端：
   - **显示名称**：默认取上一步括号内的名称，无名称时为 `Client` + MAC 末 4 位。
   - **离线判定延迟时间（分钟）**：1–60，默认 10；手机等设备建议设为 10 分钟。
4. 全部配置完成后保存，集成重载并生成 `device_tracker` 实体。

#### 移除追踪终端

选择「移除现有的追踪终端」并勾选设备，保存后会从选项与实体注册表中移除对应的追踪实体。当前没有已追踪设备时流程直接中止。

## ⚡ 事件与自动化

「系统维护」子设备下有 5 个事件实体，可在路由器产生新日志时触发自动化：

| 事件实体 | `event_type`（事件类型） | 属性 |
| :--- | :--- | :--- |
| 系统消息通知 | 消息标题 `title` | `detail`、`status`（`read` / `unread`）、`id` |
| 终端上下线记录 | 终端名（终端名 > 型号 > MAC） | `mac`、`ip`、`action`（`online` / `offline`）、`online_time`、`today_total`、`os`、`vendor`、`model`、`id`、`timestamp` |
| 动态域名变更记录 | 域名 | `domain`、`status`、`message`、`ip`、`mac`、`id`、`time` |
| 无线终端变更记录 | 终端名或 MAC | `mac`、`ssid`、`signal`（`xx dBm`）、`ap_mac`、`ap_name`、`action`（`login` / `logout`）、`reason`、`id` |
| 系统日志记录 | 日志内容 | `content`、`level`、`module`、`process`、`id`、`timestamp` |

- 事件按日志 ID 游标增量触发（消息中心按内容签名去重），同一 ID 只触发一次；事件类型池初始包含 `message`、`online`、`offline`、`ddns`、`wifi`，其余实际类型值会自动加入。
- 在自动化中使用 HA 的「事件已接收」（`event.received`）触发器监听指定事件类型：

```yaml
triggers:
  - trigger: event.received
    target:
      entity_id: event.ikuai_terminal_presence_log   # 替换为实际事件实体 ID
    options:
      event_type:
        - offline
actions:
  - action: notify.send_message
    target:
      entity_id: notify.my_device
    data:
      message: "有终端离线"
```

> 自动化编辑器会按事件实体列出可用事件类型，可直接下拉选择。

## 🧰 服务

所有服务可在 **开发者工具 → 动作** 中调用，也可在自动化 / 脚本中使用。每个服务均接受可选的 `device_id`：

- 仅配置 1 台路由器时可省略，自动使用该条目；
- 配置多台路由器时必须通过 `device_id` 指定目标（主设备或其任一子设备均可），否则报错提示。

| 服务 | 响应 | 说明 |
| :--- | :--- | :--- |
| `ikuai_connect.get_traffic_ranking` | 仅响应 | 当日终端流量排行（MB）。 |
| `ikuai_connect.get_protocol_stats` | 仅响应 | 指定终端的协议分类流量统计。 |
| `ikuai_connect.get_offline_history` | 仅响应 | 最近 20 条终端下线记录。 |
| `ikuai_connect.add_mac_rule` | 无 | 新增 MAC 访问控制规则，刷新后生成对应开关。 |
| `ikuai_connect.delete_mac_rule` | 无 | 删除指定 MAC 规则，刷新后对应开关转为不可用。 |
| `ikuai_connect.call_api_service` | 可选 | 通用 OpenAPI 调用（用于未原生接入的接口）。 |

### 获取当日流量排行

```yaml
action: ikuai_connect.get_traffic_ranking
response_variable: ranking
```

返回 `total_flow_mb`（全部终端总流量）与 `devices` 列表：`name`（备注 > 终端名 > MAC）、`ip`、`mac`、`total_mb`、`up_mb`、`down_mb`。

### 获取设备协议分布

```yaml
action: ikuai_connect.get_protocol_stats
data:
  mac: "10:b7:13:91:21:9b"
  ip: "10.10.10.158"   # 可选；不填时从当前在线终端中匹配
response_variable: proto
```

返回 `mac`、`ip`、`protocols`（按流量降序的 `name`、`total_mb`，仅含流量 > 0 的协议）。MAC 支持横杠、点分隔与大小写；匹配不到 IP 时返回 `{"error": "..."}` 而不抛错。

### 获取离线终端历史

```yaml
action: ikuai_connect.get_offline_history
response_variable: history
```

返回 `history` 列表（按下线时间倒序，最多 20 条）：`name`、`mac`、`ip`、`offline_at`（本地时间，缺失时为 `Unknown`）、`total_usage_mb`（上行 + 下行）、`client_type`、`vendor`。

### 添加 / 删除 MAC 规则

```yaml
action: ikuai_connect.add_mac_rule
data:
  mac: "08:9b:4b:00:10:2e"
  tagname: "孩子平板限网"     # 可选，默认 HA_<MAC 末 5 位>
  expires: 0                  # 可选，Unix 时间戳；0 为永不过期
```

```yaml
action: ikuai_connect.delete_mac_rule
data:
  rule_id: 12                 # 可从开关实体的 rule_id 属性获取
```

新建规则默认启用、生效时间为全天（`00:00–23:59`），备注为 `Added by HA`（YAML 中可额外传 `comment` 覆盖）。创建 / 删除后会主动刷新协调器。

### 自定义 API 调用

```yaml
action: ikuai_connect.call_api_service
data:
  path: /api/v4.0/monitoring/clients-online
  method: GET
  params: '{"limit": 500}'
  timeout: 15
  return_raw: false
response_variable: api_result
```

| 字段 | 说明 |
| :--- | :--- |
| `path`（必填） | 必须以 `/api/` 开头，否则直接返回失败。 |
| `method` | `GET` / `POST` / `PUT` / `PATCH` / `DELETE`，默认 `GET`。 |
| `params` | JSON 字符串（也支持对象 / 数组）。`GET` 时对象拼接到查询串；其余方法作为 JSON 请求体。 |
| `timeout` | 1–120 秒，默认 15。 |
| `return_raw` | `false`（默认）时 `data` 为响应中的 `results`（无则整个响应体）；`true` 时返回完整响应体。 |

返回结构：`success`（HTTP 2xx）、`status`（HTTP 状态码）、`code`、`message`、`data`。请求异常不会中断服务，而是返回 `success: false` 并将错误信息放入 `message`。该服务不经过缓存，也不会刷新协调器数据。

## 💾 数据与诊断

- **数据来源**：全部数据实时取自路由器 OpenAPI（HTTPS，Bearer 令牌），集成不在本地持久化业务数据；配置项与选项存于配置条目。
- **请求策略**：每轮刷新分 3 批并发请求，同时最多 3 个请求在途；单请求超时 15 秒；5xx 自动重试一次；404 的接口进入 10 分钟负缓存。
- **接口缓存**：系统负载、上下线 / 无线日志等实时接口不缓存；终端列表与 IPv6 流量 15 秒；线路状态与无线统计 30 秒；无线评分、消息中心 / DDNS / 系统日志、MAC 模式与规则 60 秒；备份列表、固件信息与磁盘信息 1 小时。单个接口失败时优先回退到该接口上次缓存，否则该模块降级为空数据，不拖垮整轮刷新。
- **诊断信息**：在条目页或设备页「下载诊断信息」可导出协调器数据。导出时配置项与选项中的 `token`、`password`、`secret` 会替换为 `**redacted**`。设备级诊断只导出与该设备相关的数据切片（主设备：系统 / 终端 / 负载均衡；接口监控：接口 / 负载均衡；安全中心：安全数据；系统维护：维护 / 备份；存储：对应磁盘）。

## 💡 常见问题 (FAQ)

#### Q: 提示「无法连接到 iKuai」怎么办？
#### A: 依次检查：① 地址为 `https://` 开头且从 HA 可访问（自签证书可用）；② 路由器版本 ≥ 4.0.222；③ Token 有效，且创建时勾选了足够的接口权限；④ Token 与地址属于同一台路由器。集成在保存前会调用系统监控接口验证，任何一步失败都会统一提示无法连接。

#### Q: 终端已经断网，为什么状态还是 `home`？
#### A: 离线判定有缓冲：单个终端的「离线判定延迟时间」（添加时默认 10 分钟）优先，未单独设置时使用全局「全局离线判定缓冲时间」（默认 1 分钟）。缓冲期内沿用最后一次在线缓存数据，超过缓冲时间才变为 `not_home`。

#### Q: 多台路由器如何调用服务 / 区分实体？
#### A: 添加时为每台路由器填写不同「连接名称」，设备与实体会按名称区分。服务支持 `device_id`，多条配置时必填；只配 1 台时可省略。选择主设备或任一子设备均可定位到对应条目。

#### Q: 导出的诊断信息会包含 Token 吗？
#### A: 不会。配置项与选项中的 `token`、`password`、`secret` 字段导出时会替换成 `**redacted**`。
