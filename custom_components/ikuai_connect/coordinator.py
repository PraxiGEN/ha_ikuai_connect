"""iKuai Connect 数据协调器."""
from __future__ import annotations

from datetime import timedelta
import time
from typing import Any

from homeassistant.const import CONF_NAME
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from .api import IkuaiAuthError
from .helpers import extract_name_from_label, normalize_mac
from .const import (
    DOMAIN,
    LOGGER,
    CONF_TRACKER_CONFIG,
    CONF_OFFLINE_GRACE_PERIOD,
    DEFAULT_OFFLINE_GRACE_PERIOD,
)


def _kb_to_mb(value: Any) -> float | None:
    """(单位 KB) 转换为 MB (保留 1 位小数)."""
    if value is None:
        return None
    try:
        return round(float(value) / 1024, 2)
    except (TypeError, ValueError):
        return None


def _bytes_to_gb(value: Any) -> float | None:
    """(Bytes) 转换为 GB (十进制, 1 GB = 10^9 字节, 保留 2 位小数)."""
    if value is None:
        return None
    try:
        return round(float(value) / 1_000_000_000, 2)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any, default: int = 0) -> int:
    """宽松转 int：None/空串/非法值返回默认值，避免单字段拖垮整轮刷新."""
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _to_float(value: Any, default: float = 0.0) -> float:
    """宽松转 float：自动去除百分号，非法值返回默认值."""
    if isinstance(value, str):
        value = value.replace("%", "")
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class IkuaiCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """处理 OpenAPI 数据清洗."""

    def __init__(self, hass, api, host, interval):
        super().__init__(
            hass, LOGGER, name=f"{DOMAIN}_{host}",
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        self.host = host
        self.parent_device_id: str | None = None  # 父设备注册表 id，setup 中赋值
        self.gwid = None  # 主网关 ID
        self.last_presence_id = None
        self.last_ddns_id = None
        self.last_wifi_id = None
        self.last_system_log_id = None
        self._hostname = "iKuai"
        self._last_seen: dict[str, float] = {}
        self._seen_msg_sigs: dict[str, None] = {}  # 消息签名（dict 保序，裁剪留最近）

    async def _async_update_data(self) -> dict[str, Any]:
        """抓取并清洗数据."""
        try:
            # 异步并发抓取所有端点的数据（按 key 返回，无顺序耦合）
            raw_results = await self.api.async_get_all_data()

            # 认证失效必须在 _safe() 之前截获，否则会被降级为空数据、永远无法触发 reauth
            for result in raw_results.values():
                if isinstance(result, IkuaiAuthError):
                    raise ConfigEntryAuthFailed(str(result)) from result

            # ---安全解包：将异常/非字典结果降级为空字典，避免 AttributeError 拖垮整体更新---
            def _safe(result):
                if isinstance(result, Exception):
                    LOGGER.warning("API 请求失败，降级为空数据: %s", result)
                    return {}
                return result if isinstance(result, dict) else {}

            results = {key: _safe(value) for key, value in raw_results.items()}

            # --- 按 key 取值（与 api.py 的 _DATA_ENDPOINTS 对应） ---
            sys_res = results["system_info"]
            clients_res = results["lan_devices"]
            wifi_stats_res = results["wifi_stats"]
            wifi_score_res = results["wifi_score"]
            v6_res = results["v6_traffic"]
            iface_status_res = results["iface_status"]
            msg_center_res = results["message_center"]
            presence_log_res = results["presence_logs"]
            ddns_log_res = results["ddns_logs"]
            wireless_log_res = results["wireless_logs"]
            system_log_res = results["system_logs"]
            mac_mode_res = results["mac_mode"]
            mac_rules_res = results["mac_rules"]
            backup_res = results["backup_list"]
            up_info_res = results["upgrade_info"]
            up_status_res = results["upgrade_status"]
            disks_res = results["disks"]

            # ---基础元数据提取 --- 包括主机名、系统版本、硬件版本等 (供设备信息使用)
            sysinfo = sys_res.get("sysinfo", {}) if isinstance(sys_res, dict) else {}
            verinfo = sysinfo.get("verinfo", {})
            self._hostname = sysinfo.get("hostname", "iKuai")
            self._sw_version = verinfo.get("version", "Unknown")
            self._hw_version = verinfo.get("arch", "Unknown")
            ver_string = verinfo.get("verstring", "Unknown")

            mem = sysinfo.get("memory", {})
            users = sysinfo.get("online_user", {})
            stream = sysinfo.get("stream", {})

            # gwid 是 uid 唯一来源，entry_id 回退会随其变更触发实体重建
            if not self.gwid:
                gwid = sysinfo.get("gwid")
                if not gwid:
                    raise UpdateFailed("未获取到 gwid，拒绝以 entry_id 作为 uid 前缀，避免实体重建")
                self.gwid = gwid

            # ---WAN IPv4 提取（汇总所有在线 WAN 拨号线路的 IP，适配多拨/多 WAN）---
            iface_check_list = (
                (iface_status_res.get("iface_check") or []) if isinstance(iface_status_res, dict) else []
            )
            wan_v4_list = []
            for check in iface_check_list:
                ip = check.get("ip_addr")
                if ip and ip != "--" and str(check.get("result", "")).lower() in ("success", "ok", "1"):
                    wan_v4_list.append(ip)
            wan_v4_ip = ", ".join(wan_v4_list) if wan_v4_list else "Disconnected"

            # ---IPv6 流量与连接数汇总 ---
            v6_data_list = (v6_res.get("data") or []) if isinstance(v6_res, dict) else []
            # 分口 IPv6 映射，供接口设备生成 WAN IPv6 传感器
            v6_by_iface = {item.get("interface"): item for item in v6_data_list if isinstance(item, dict)}
            v6_total = {"up": 0, "down": 0, "t_up": 0, "t_down": 0, "conn": 0}
            for v6_item in v6_data_list:
                if not isinstance(v6_item, dict):
                    continue
                v6_total["up"] += _to_int(v6_item.get("upload", 0))
                v6_total["down"] += _to_int(v6_item.get("download", 0))
                v6_total["t_up"] += _to_int(v6_item.get("total_upload", 0))
                v6_total["t_down"] += _to_int(v6_item.get("total_download", 0))
                v6_total["conn"] += _to_int(v6_item.get("conn", 0))

            # ---构建 processed_sys (主设备) ---
            processed_sys = {
                "cpu_load": _to_float((sysinfo.get("cpu") or ["0%"])[0]),
                "memory_usage": _to_float(mem.get("used", "0%")),
                # 内存字段 API 返回单位为 KB，统一转换为 MB
                "memory_detail": {
                    k: _kb_to_mb(mem.get(k))
                    for k in ("total", "available", "free", "cached", "buffers")
                },
                "uptime": _to_int(sysinfo.get("uptime", 0)),
                "temperature": _to_float((sysinfo.get("cputemp") or [0])[0]),
                "ver_string": ver_string,
                "verinfo": verinfo,
                "wan_ip_v4": wan_v4_ip,
                "online_users": _to_int(users.get("count", 0)),
                "online_user_detail": {
                    # 爱快实际字段为 count_wired/count_2g/count_5g/count_wireless
                    "count_wired": users.get("count_wired"),
                    "count_2g": users.get("count_2g"),
                    "count_5g": users.get("count_5g"),
                    "count_wireless": users.get("count_wireless"),
                },
                "connection_count": _to_int(stream.get("connect_num", 0)),
                "connect_detail": {
                    "tcp": stream.get("tcp_connect_num"), "udp": stream.get("udp_connect_num"),
                    "icmp": stream.get("icmp_connect_num"), "ipv6": v6_total["conn"]
                },
                "upload": _to_int(stream.get("upload", 0)), "download": _to_int(stream.get("download", 0)),
                "total_up": _to_int(stream.get("total_up", 0)), "total_down": _to_int(stream.get("total_down", 0)),
                "v6_stats": {
                    # 实时速率接口 (interfaces-traffic-v6) 返回单位为 B/s，须经 B→KB→MB 两次 ÷1024 换算为 MB/s（复用 _kb_to_mb）
                    "upload_speed_v6": _kb_to_mb(_kb_to_mb(v6_total["up"])),
                    "download_speed_v6": _kb_to_mb(_kb_to_mb(v6_total["down"])),
                    # 累计流量接口返回单位为 Bytes，统一换算为 GB
                    "total_upload_v6": _bytes_to_gb(v6_total["t_up"]),
                    "total_download_v6": _bytes_to_gb(v6_total["t_down"]),
                }
            }

            # ---处理无线监控 (AP) ---
            wifi_data = wifi_stats_res if isinstance(wifi_stats_res, dict) else {}
            ap_status = wifi_data.get("ap_status", {})
            clt_status = wifi_data.get("clt_status", {})
            wifi_score_data = wifi_score_res if isinstance(wifi_score_res, dict) else {}
            net_score = wifi_score_data.get("total_count_net_status", {})
            processed_sys.update({
                "ap_online": _to_int(ap_status.get("ap_online", 0)),
                "wireless_detail": {
                    # AP 状态详情
                    "total_ap": ap_status.get("ap_count"),
                    "offline_ap": ap_status.get("ap_offline"),
                    "roaming_supported": ap_status.get("ap_roaming"),
                    "prefer_5g_aps": ap_status.get("ap_perfer_5g"),
                    # 无线终端分布
                    "clients_2g": clt_status.get("clt_count_2g"),
                    "clients_5g": clt_status.get("clt_count_5g"),
                    "active_clients": clt_status.get("clt_active"),
                    # 无线质量评分属性
                    "signal_coverage": f"{net_score.get('coverage', 0)}%",
                    "network_delay": f"{net_score.get('delay', 0)}ms",
                    "packet_loss": f"{net_score.get('dropptk', 0)}%",
                    "airtime_health_score": net_score.get("score_chutil_load"),
                }
            })

            # --- 终端映射 (Clients) ---
            now = time.time()
            tracker_config = self.config_entry.options.get(CONF_TRACKER_CONFIG, {})
            # 全局离线判定缓冲时间（分钟），比较时统一转秒
            grace_minutes = self.config_entry.options.get(CONF_OFFLINE_GRACE_PERIOD, DEFAULT_OFFLINE_GRACE_PERIOD)
            # 拿到 API 当前实时在线的列表
            api_online_map = {}
            if isinstance(clients_res, dict):
                for c in clients_res.get("data") or []:
                    if not isinstance(c, dict) or "mac" not in c:
                        continue

                    mac_l = normalize_mac(c["mac"])

                    fallback_name = (
                        c.get("termname")
                        or c.get("client_model")
                        or extract_name_from_label(c.get("comment"))
                        or f"Client {mac_l.replace(':', '')[-4:]}"
                    )
                    c["display_name"] = fallback_name
                    api_online_map[mac_l] = c

            previous_clients = self.data.get("clients", {}) if self.data and isinstance(self.data, dict) else {}
            final_clients_map = {}

            for mac_lower, device_conf in tracker_config.items():
                if mac_lower in api_online_map:
                    self._last_seen[mac_lower] = now
                    final_clients_map[mac_lower] = api_online_map[mac_lower]
                else:
                    last_seen_ts = self._last_seen.get(mac_lower, 0)
                    elapsed = now - last_seen_ts
                    # per-device buffer 覆盖全局值；两者均以分钟为单位，×60 转秒
                    dev_grace = device_conf.get("buffer", grace_minutes) * 60

                    if elapsed < dev_grace:
                        # 沿用缓存数据，如果没有则创建一个带基本名称的字典
                        final_clients_map[mac_lower] = previous_clients.get(
                            mac_lower,
                            {"mac": mac_lower, "ip_addr": "unknown", "offline_buffering": True}
                        )
                    else:
                        # 【真正离线】：不加入 final_clients_map
                        LOGGER.debug("设备 %s 离线超时，设置为离开", mac_lower)

            # ---接口监控管理子设备---
            # ---处理接口监控 (Interfaces) ---
            processed_ifaces = {}
            iface_stream_list = (
                (iface_status_res.get("iface_stream") or []) if isinstance(iface_status_res, dict) else []
            )
            iface_check_list = (
                (iface_status_res.get("iface_check") or []) if isinstance(iface_status_res, dict) else []
            )
            check_by_iface = {
                i.get("interface"): i for i in iface_check_list if isinstance(i, dict)
            }
            # 父口 → 子线路映射，用于聚合父口（如 wan1）的在线状态推导
            parent_to_children = {}
            for c in iface_check_list:
                if isinstance(c, dict):
                    parent_to_children.setdefault(c.get("parent_interface"), []).append(c)

            for s in iface_stream_list:
                if not isinstance(s, dict):
                    continue
                logic_name = s.get("interface") or ""
                chk = check_by_iface.get(logic_name)
                v6 = v6_by_iface.get(logic_name)
                if chk is not None:
                    # 真实拨号线路（adsl / vwan / pppoe 等）：用 result 判连断
                    connected = str(chk.get("result", "")).lower() in ("success", "ok", "1")
                    is_wan_line = True
                elif logic_name.startswith("wan"):
                    # 聚合父口（如 wan1）：在线 = 任一子线路在线
                    children = parent_to_children.get(logic_name, [])
                    connected = any(str(c.get("result", "")).lower() in ("success", "ok", "1") for c in children)
                    is_wan_line = True
                else:
                    connected = False
                    is_wan_line = False
                processed_ifaces[logic_name] = {
                    "ip": s.get("ip_addr") if s.get("ip_addr") not in ("--", None) else "",
                    "upload_speed": _to_int(s.get("upload", 0)),
                    "download_speed": _to_int(s.get("download", 0)),
                    "total_up": _to_int(s.get("total_up", 0)),
                    "total_down": _to_int(s.get("total_down", 0)),
                    # WAN 拨号状态：internet 字段为拨号协议类型（PPPOE/DHCP），非公网可达
                    "connected": connected,
                    "protocol": chk.get("internet") if chk else None,
                    "gateway": chk.get("gateway") if chk else None,
                    "auto_switch": chk.get("auto_switch") if chk else None,
                    "errmsg": chk.get("errmsg") if chk else None,
                    "parent_interface": chk.get("parent_interface") if chk else None,
                    "is_wan_line": is_wan_line,
                    # has_v6：该接口是否在 interfaces-traffic-v6 中真实返回了数据行，
                    # 即「本线路开启了 IPv6」（未开启则接口完全不出现于该接口响应）。
                    # 用于传感器平台按真实配置动态排除 IPv6 实体，兼容不同用户的网口拓扑。
                    "has_v6": isinstance(v6, dict),
                    # 分口 IPv6 流量（total 字段为字符串，需 int 化；无则返回 0）
                    "v6_upload_speed": _to_int(v6.get("upload", 0)) if isinstance(v6, dict) else 0,
                    "v6_download_speed": _to_int(v6.get("download", 0)) if isinstance(v6, dict) else 0,
                    "v6_total_up": _to_int(v6.get("total_upload") or 0) if isinstance(v6, dict) else 0,
                    "v6_total_down": _to_int(v6.get("total_download") or 0) if isinstance(v6, dict) else 0,
                    "v6_conn": _to_int(v6.get("conn", 0)) if isinstance(v6, dict) else 0,
                }

            # ---系统维护管理子设备---
            # ---日志---
            def get_new_events(res_data, last_id_attr):
                if not isinstance(res_data, dict):
                    return [], getattr(self, last_id_attr)

                # ---兼容嵌套结构 ---
                data_list = res_data.get("data")
                if data_list is None:
                    data_list = res_data.get("results", {}).get("data", [])

                if not data_list:
                    return [], getattr(self, last_id_attr)

                curr_max_id = data_list[0].get("id", 0)
                last_id = getattr(self, last_id_attr)

                # 冷启动：激活最新一条
                if last_id is None:
                    setattr(self, last_id_attr, curr_max_id - 1)
                    last_id = curr_max_id - 1

                new_items = []
                if curr_max_id > last_id:
                    # 只取比上次记录 ID 更大的新数据
                    new_items = sorted(
                        [item for item in data_list if item.get("id", 0) > last_id],
                        key=lambda x: x.get("id", 0)
                    )
                    setattr(self, last_id_attr, curr_max_id)
                return new_items, getattr(self, last_id_attr)

            # 提取三类新事件
            new_presence, _ = get_new_events(presence_log_res, "last_presence_id")
            new_ddns, _ = get_new_events(ddns_log_res, "last_ddns_id")
            new_wifi, _ = get_new_events(wireless_log_res, "last_wifi_id")
            new_system, _ = get_new_events(system_log_res, "last_system_log_id")

            # ---处理消息中心增量---
            # 实测 message-center 条目不含 id / timestamp，仅含 status/type/detail/title，
            # 故无法用 id 游标；改用「内容签名」去重（type|title|detail）。
            # 请求按 order_by=id 降序返回，新增条目出现在队首，签名未出现过的即为新消息。
            new_messages = []
            msg_raw = msg_center_res if isinstance(msg_center_res, dict) else {}
            msg_res_data = msg_raw.get("data")
            if msg_res_data is None:
                msg_res_data = msg_raw.get("results", {}).get("data", [])
            if msg_res_data:
                for m in msg_res_data:
                    sig = "|".join(str(m.get(k)) for k in ("type", "title", "detail"))
                    if sig not in self._seen_msg_sigs:
                        self._seen_msg_sigs[sig] = None
                        new_messages.append(m)
                # 控制内存：仅保留最近 200 条签名
                if len(self._seen_msg_sigs) > 200:
                    recent = list(self._seen_msg_sigs)[-100:]
                    self._seen_msg_sigs = dict.fromkeys(recent)

            # ---安全管理子设备---
            # ---处理安全管理 (Security) ---
            processed_security = {
                "mac_mode_code": mac_mode_res.get("acl_mac", 0) if isinstance(mac_mode_res, dict) else 0,
                "mac_rules": {str(r["id"]): r for r in (mac_rules_res.get("data") or [] if isinstance(mac_rules_res, dict) else []) if "id" in r}
            }

            # ---处理升级与备份 (Backup/Upgrade) ---
            # 备份列表中找最新的一个，提取文件名、大小、版本等信息
            latest_backup = {}
            if isinstance(backup_res, dict):
                b_info = backup_res.get("backup_info") or []
                if b_info:
                    top = sorted(b_info, key=lambda x: x.get("timestamp", 0), reverse=True)[0]
                    latest_backup = {"latest_filename": top.get("filename"), "detail": {"backtype": top.get("backtype"), "filesize": top.get("filesize"), "version": top.get("version")}}

            # 升级信息中提取当前版本、最新版本、升级日志等，并根据状态码判断是否正在升级或可升级
            up_data = (up_info_res.get("data") or {}) if isinstance(up_info_res, dict) else {}
            up_stat_info = (up_status_res.get("auto_upgrade") or {}) if isinstance(up_status_res, dict) else {}
            curr_ver = up_data.get("system_ver")
            new_ver = up_data.get("new_system_ver")
            # 新固件给升级状态字段加 auto_upgrade_ 前缀，旧字段仍需兼容。
            status_code = up_stat_info.get(
                "auto_upgrade_status", up_stat_info.get("status", 0)
            )
            status_msg = up_stat_info.get(
                "auto_upgrade_status_msg", up_stat_info.get("status_msg", "")
            )

            processed_maint = {
                "upgrade_status": status_code,
                "upgrade_status_msg": status_msg,
                "upgrade_detail": {
                    "current_version": curr_ver,
                    "latest_version": new_ver,
                    "version_type": up_data.get("version_type"),
                    "build_date": up_data.get("build_date"),
                    "update_content": up_data.get("update_content", "无更新说明"),
                    "last_check": time.strftime('%Y-%m-%d %H:%M:%S')
                }
            }

            # ---存储磁盘子设备---
            # ---处理磁盘存储 (Storage) ---
            PURPOSE_MAP = {"0": "普通储存", "1": "有余繁星", "2": "视频缓存", "3": "行为记录", "4": "钉钉闪传"}
            processed_disks = {}
            disk_raw = (disks_res.get("data") or []) if isinstance(disks_res, dict) else []

            for d in disk_raw:
                if not isinstance(d, dict):
                    continue
                disk_id = d.get("disk")
                total_bytes = 0
                used_bytes = 0
                partitions = []

                for p in d.get("partition") or []:
                    m = p.get("mounted") or {}
                    mt_total = int(m.get("mt_total") or 0)
                    mt_used = int(m.get("mt_used") or 0)

                    # 累加磁盘总量与使用量
                    if mt_total > 0:
                        total_bytes += mt_total
                        used_bytes += mt_used

                    # 处理 usage 字段，避免重复百分号
                    mt_uses = m.get("mt_uses")
                    if isinstance(mt_uses, str) and mt_uses.endswith("%"):
                        usage = mt_uses
                    else:
                        usage = f"{mt_uses}%" if mt_uses is not None else "未知"

                    # purpose 映射，统一转字符串
                    purpose_key = str(m.get("mt_purpose"))
                    purpose = PURPOSE_MAP.get(purpose_key, "未知")
                    partitions.append({
                        "name": p.get("name"),
                        "usage": usage,
                        "mount": m.get("mt_name"),
                        "purpose": purpose
                    })

                # 计算磁盘使用率
                usage_pct = round(used_bytes / total_bytes * 100, 1) if total_bytes > 0 else 0
                processed_disks[disk_id] = {
                    "base_info": {
                        "model": d.get("model"),
                        "disk": disk_id,
                        "system": d.get("system"),
                        "type": d.get("type"),
                        "block_size": d.get("block_size")
                    },
                    "state": {
                        "disk_physical_size": d.get("size"),
                        "disk_usage_rate": usage_pct,
                        "disk_used_capacity": used_bytes
                    },
                    "partitions": partitions
                }

            # ---多 WAN 负载均衡快照（只读派生，基于各 WAN 线路实时速率占比）---
            wan_line_names = [n for n, v in processed_ifaces.items() if v.get("is_wan_line")]
            total_wan_down = sum(processed_ifaces[n]["download_speed"] for n in wan_line_names) or 1
            balance_lines = {}
            for n in wan_line_names:
                v = processed_ifaces[n]
                d = v["download_speed"]
                balance_lines[n] = {
                    "protocol": v.get("protocol"),
                    "ipv4": v.get("ip"),
                    "connected": v.get("connected"),
                    "upload_speed": v["upload_speed"],
                    "download_speed": d,
                    "download_share": round(d / total_wan_down * 100, 1),
                    "v6_download_speed": v.get("v6_download_speed", 0),
                }
            active_wan = [n for n in wan_line_names if processed_ifaces[n]["connected"]]
            wan_balance = {
                "_state": f"{len(active_wan)}/{len(wan_line_names)} 在线" if active_wan else "全部离线",
                "lines": balance_lines,
            }

            # --- 整合所有模块 ---
            return {
                "system": processed_sys,
                "clients": final_clients_map,
                "interfaces": processed_ifaces,
                "wan_balance": wan_balance,
                "backup": latest_backup,
                "maintenance": processed_maint,
                "disks": processed_disks,
                "security": processed_security,
                "events": {
                    "presence": new_presence,
                    "ddns": new_ddns,
                    "wifi": new_wifi,
                    "system": new_system,
                    "messages": new_messages
                }
            }
        except ConfigEntryAuthFailed:
            # 认证失效：直接上抛触发 HA reauth，不得被二次包装为 UpdateFailed
            raise
        except Exception as err:
            LOGGER.exception("iKuai Coordinator 数据清洗关键错误")
            raise UpdateFailed(f"API 错误: {err}") from err

    # 主设备
    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.gwid)},
            name=self.config_entry.data.get(CONF_NAME),
            manufacturer="iKuai",
            model="iKuai Router",
            sw_version=self._sw_version,
            hw_version=self._hw_version,
            configuration_url=self.host,
        )

    # 接口管理子设备
    @property
    def iface_mgmt_device_info(self) -> ChildDeviceInfo:
        return ChildDeviceInfo(
            identifiers={(DOMAIN, f"{self.gwid}_iface_mgmt")},
            name="接口监控",
            parent_device_id=self.parent_device_id,
        )

    # 定义安全管理子设备
    @property
    def security_device_info(self) -> ChildDeviceInfo:
        return ChildDeviceInfo(
            identifiers={(DOMAIN, f"{self.gwid}_security")},
            name="安全中心",
            parent_device_id=self.parent_device_id,
        )

    # 升级与备份管理子设备
    @property
    def maintenance_device_info(self) -> ChildDeviceInfo:
        return ChildDeviceInfo(
            identifiers={(DOMAIN, f"{self.gwid}_maintenance")},
            name="系统维护",
            parent_device_id=self.parent_device_id,
        )
