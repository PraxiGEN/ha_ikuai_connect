# <img src="custom_components/ikuai_connect/brand/icon.png" width="64"> iKuai Connect for Home Assistant

[![Release](https://img.shields.io/github/v/release/PraxiGEN/ha_ikuai_connect)](https://github.com/PraxiGEN/ha_ikuai_connect/releases)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/PraxiGEN/ha_ikuai_connect/blob/main/LICENSE)
[![Marketplace](https://img.shields.io/badge/Marketplace-Available-blue.svg)](https://www.hacs.xyz/docs/marketplace/)

## iKuai Connect 是专为 Home Assistant 打造的爱快（iKuai）路由器深度集成插件。不同于传统的网页模拟登录，本项目完全基于 **iKuai OpenAPI 3.1 (v4.0接口)** 构建，提供极速、稳定且安全的网络监控与自动化体验。

## 重点：只支持 ikuai 4.0.222+ 以上版本。

## ✨ 核心特性

- 🚀 **超高性能**: 基于 Python 异步架构与 `aiohttp`，并引入 API 缓存与并发限流机制。
- 🏗️ **子设备架构**: 自动将主路由、网络接口、存储设备、维护管理拆分为独立子设备，保持实体列表井然有序。
- 📊 **深度监控**:
  - **系统负载**: CPU (多核)、内存详情、连接数 (IPv4/IPv6)、系统温度、运行时间。
  - **无线管理**: 在线 AP 统计、无线评分、丢包率、延迟及信号覆盖度。
  - **网络接口**: 自动识别物理网口 (WAN/LAN)，提供实时速率、累计流量统计及 IP 自动补全。
  - **存储管理**: 动态识别物理磁盘型号，监控各分区空间占用。
- 🛡️ **安全控制**: 
  - 支持 **MAC 访问控制** 全局模式切换（黑/白名单）。
  - 动态生成已有 MAC 规则开关，实现一键禁网。
- 🔔 **实时事件**: 对接爱快消息中心与终端上下线日志，支持 HA 事件总线自动化。
- 📍 **精准追踪**: 仅追踪你关心的终端设备，杜绝实体爆炸。
- 🔐 **工业级安全**: 采用爱快官方 **个人 API 令牌 (Bearer Token)**，无需暴露管理员密码。
  
## 📦 安装

### 通过自定义存储库添加（推荐）

> 自 Home Assistant **2026.11** 起，HACS 已内置为系统自带的 **市场（Marketplace）**，位于 **设置 > 市场**；2026.9 / 2026.10 请先独立安装 [HACS](https://www.hacs.xyz/)。

**操作步骤：**

1. 打开 Home Assistant，进入 **设置 > 市场**，点击右上角 **⋮ 菜单 > 自定义存储库**
2. 仓库地址填入：
```yaml
https://github.com/PraxiGEN/ha_ikuai_connect
```
3. 类别选择 **集成（Integration）**，点击 **添加**
4. 回到市场搜索 **“iKuai Connect”**，进入详情页点击 **安装**
5. 安装完成后进入配置向导，填写路由器 **接入地址**（须为 HTTPS，如 `https://10.10.10.1`）、**个人 API 令牌（Token）** 与 **连接名称**（用于区分多台路由器）

> 安装或更新后仅在 Home Assistant 提示时重启。

### 手动安装（离线/无市场环境）

1. 下载最新的 Release：
```yaml
https://github.com/PraxiGEN/ha_ikuai_connect/releases
```
2. 解压并将 `custom_components/ikuai_connect` 文件夹放入 Home Assistant 的 `custom_components` 目录
3. 重启 Home Assistant
4. 前往 **设置 > 设备与服务 > 添加集成**，搜索 **iKuai Connect** 完成配置

## 📖 文档导航
- [🚀 详细配置与使用教程 (DOCS.md)](md/DOCS.md)
- [📜 版本更新历史 (CHANGELOG.md)](md/CHANGELOG.md)


## 📜 声明

- 本项目与 ikaui(爱快) 官方无直接隶属关系。
- 请遵守 ikuai(爱快) 的 API 使用协议。

## 🤝 贡献

欢迎贡献代码、报告问题或提出功能建议！

1. 提交Issues：报告问题或功能请求
2. 提交Pull Requests：贡献代码改进
3. 项目讨论：分享使用经验或建议

## 📄 许可证

本项目基于MIT许可证开源。详情请查看LICENSE文件。

## ❤️ 支持

如果这个项目对您有帮助，请给项目点个Star ⭐！

---
**兼容版本**:

- **Home Assistant 2026.9+**    
  
  本集成最低兼容 HA 2026.9 及以上版本。

- **ikuai 4.0.222+**

  最低兼容 ikuai 4.0.222 及以上版本。