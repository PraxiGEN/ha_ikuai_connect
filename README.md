# <img src="custom_components/ikuai_connect/brand/icon.png" width="64"> iKuai Connect for Home Assistant

[![Release](https://img.shields.io/github/v/release/PraxiGEN/ha_ikuai_connect)](https://github.com/PraxiGEN/ha_ikuai_connect/releases)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/PraxiGEN/ha_ikuai_connect/blob/main/LICENSE)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://www.hacs.xyz/docs/faq/custom_repositories/)
[![Home Assistant 2026.9.0 or newer](https://img.shields.io/badge/Home%20Assistant-2026.9.0%2B-41bdf5.svg)](https://www.home-assistant.io/)

**iKuai Connect** 是专为 Home Assistant 打造的爱快（iKuai）路由器深度集成。不同于传统的网页模拟登录，本项目完全基于 **iKuai OpenAPI 3.1（v4.0 接口）** 构建，使用官方个人 API 令牌鉴权，提供快速、稳定且安全的网络监控与自动化体验。

## ✨ 核心特性

- 🚀 **高性能异步架构**：基于 `aiohttp` 与 `DataUpdateCoordinator`，请求分批并发（限流 3 并发），按接口分级缓存并支持失败降级；默认 15 秒轮询（选项可调 5–300 秒）。
- 🏗️ **子设备架构**：除主路由外自动拆分「接口监控」「安全中心」「系统维护」，并按物理磁盘动态生成存储子设备，实体层级清晰。
- 📊 **系统与无线监控**：CPU、内存详情、在线终端、连接数（IPv4/IPv6）、系统温度、运行时间；AP 在线数、信号覆盖率、延迟、丢包率与信道健康度评分。
- 🌐 **网络接口监控**：自动识别 WAN/LAN 与拨号线路，提供实时速率、累计流量、WAN 状态与 IPv4/IPv6 明细；默认仅启用首个 WAN/LAN 的关键流量实体，避免实体爆炸。
- 💾 **存储监控**：按物理磁盘动态生成总容量、综合使用率与分区使用详情。
- 🛡️ **MAC 访问控制**：支持全局黑/白名单模式切换；按爱快规则动态生成开关实体，规则增删自动跟随（删除后实体转为不可用）。
- 🔔 **事件与日志**：系统消息、终端上下线、动态域名、无线终端与系统日志 5 个事件实体，可供自动化直接订阅。
- 📍 **终端追踪**：在选项流中按需添加 / 移除追踪终端，支持全局与单设备离线缓冲，避免手机等设备因短暂断连频繁离开。
- 🔄 **固件与维护**：HA 原生固件更新实体（版本检测、更新说明、安装进度与一键升级），以及检查更新、系统备份与重启按钮。
- 🔐 **令牌鉴权**：采用爱快官方个人 API 令牌（Bearer Token），无需暴露管理员密码；支持多台路由器按连接名称区分。

## 📦 安装

需要 **Home Assistant 2026.9.0** 或更高版本，以及 **iKuai 4.0.222+**。

### 通过 HACS / 市场安装（推荐）

> 自 Home Assistant **2026.11** 起，HACS 已内置为系统自带的 **市场（Marketplace）**，位于 **设置 > 市场**；更早版本请先独立安装 [HACS](https://www.hacs.xyz/)。

本集成尚未进入市场默认列表，需先添加自定义仓库：

1. 进入 **设置 > 市场**（更早版本为 HACS 面板）。
2. 点击右上角 **⋮ → 添加自定义仓库**。
3. 填入 `https://github.com/PraxiGEN/ha_ikuai_connect`，类型选 **Integration（集成）**。
4. 搜索 **iKuai Connect**，进入详情页点击安装，按提示重启 Home Assistant。

安装完成后进入配置向导，填写 **连接名称**（用于区分多台路由器）、**接入地址**（须为 HTTPS，如 `https://10.10.10.1`）与 **个人 API 令牌（Token）**。

> 安装或更新后仅在 Home Assistant 提示时重启。

### 手动安装（离线 / 无市场环境）

1. 从 [Releases](https://github.com/PraxiGEN/ha_ikuai_connect/releases) 下载最新的 `ikuai_connect.zip`，解压后将 `ikuai_connect` 文件夹放入 Home Assistant 的 `custom_components` 目录。
2. 重启 Home Assistant。
3. 前往 **设置 > 设备与服务 > 添加集成**，搜索 **iKuai Connect** 并完成配置向导。

## 🔗 更多

- **文档：** [配置与使用指南](md/DOCS.md) | [更新历史](md/CHANGELOG.md)
- **贡献：** 欢迎提交 Issues 或 Pull Requests，参与前请阅读 [CONTRIBUTING.md](https://github.com/PraxiGEN/.github/blob/main/CONTRIBUTING.md)。
- **AI 协作：** 在 AI 编码助手协助下完成开发。
- **声明：** 本项目与爱快（iKuai）官方无隶属关系，请遵守爱快的 API 使用协议。
- **许可：** [MIT](LICENSE)。

## ⭐ 支持

如果它帮到了您，欢迎点个 Star，也欢迎分享给需要的朋友。
