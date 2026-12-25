"""iKuai OpenAPI 异步客户端."""
from __future__ import annotations

import asyncio
import json
import random
import time
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from aiohttp import ClientConnectorError, ClientError, ClientSession, ClientTimeout, ServerDisconnectedError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import LOGGER

# 定义缓存时长（秒）
CACHE_TTL = {
    # 主设备核心监控类
    "/api/v4.0/monitoring/system": 0,               # 系统负载：实时
    "/api/v4.0/monitoring/clients-online?limit=500": 15,       # 终端列表：15秒（拉全在线终端，避免分页丢设备）
    "/api/v4.0/monitoring/wireless-statistics": 30,  # 无线统计：30秒
    "/api/v4.0/monitoring/interfaces-traffic-v6": 15, # IPv6流量：15秒
    "/api/v4.0/monitoring/wireless-score": 60,       # 无线评分：1分钟
    # 接口管理类
    "/api/v4.0/monitoring/interfaces-status": 30,     # 线路状态：30秒
    "/api/v4.0/monitoring/interfaces-config": 3600,  # 线路配置：1小时
    # 日志与事件类
    "/api/v4.0/log/message-center?limit=10&order=desc&order_by=id": 60,      # 消息中心：1分钟（按 id 降序；增量由 coordinator 按内容签名去重）
    "/api/v4.0/log/terminal-presence?limit=10&order=desc&order_by=id": 0,   # 上下线日志：实时
    "/api/v4.0/log/ddns?limit=10&order=desc&order_by=id": 60,   # DDNS日志：1分钟
    "/api/v4.0/log/wireless?limit=10&order=desc&order_by=id": 0,   # 无线日志：实时
    "/api/v4.0/log/system?limit=10&order=desc&order_by=id": 60,     # 系统日志：1分钟（条目含 id，增量由 coordinator 以 id 游标处理）
    # 安全管理类
    "/api/v4.0/security/mac-mode": 60,               # MAC模式：1分钟
    "/api/v4.0/security/mac-rules?limit=100": 60,    # MAC规则：1分钟
    # 升级与备份类
    "/api/v4.0/system/backup": 3600,                  # 备份列表：1小时
    "/api/v4.0/system/upgrade": 3600,                # 固件信息：1小时
    "/api/v4.0/system/upgrade:status": 0,            # 升级进度：实时
    # 存储磁盘类
    "/api/v4.0/system/disks": 3600,                  # 磁盘信息：1小时
}

# 请求内核参数
_MAX_RETRIES = 2                                   # 瞬时错误最多重试 2 次（共 3 次尝试）
_RETRY_BACKOFF = (0.2, 0.4)                        # 指数退避基数（秒）
_REQUEST_BUDGET = 10.0                             # 单次请求总超时预算 < DEFAULT_SCAN_INTERVAL(15)
_HTTP_TIMEOUT = ClientTimeout(total=8.0, sock_connect=5.0, sock_read=8.0)
_NEGATIVE_CACHE_TTL = 600.0                        # 404 负面缓存时长（秒）
_AUTH_HTTP_STATUS = frozenset({401, 403})          # 认证/权限失效 HTTP 状态
_AUTH_ERROR_CODE = 3007                            # 实机实证：token 无效/缺失的业务码

# 一轮全量采集的端点映射（key -> 业务方法名），system_info 置首以优先取槽
_DATA_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("system_info", "async_get_system_info"),
    ("lan_devices", "async_get_lan_devices"),
    ("wifi_stats", "async_get_wifi_stats"),
    ("wifi_score", "async_get_wifi_score"),
    ("v6_traffic", "async_get_v6_traffic"),
    ("iface_status", "async_get_iface_status"),
    ("message_center", "async_get_message_center"),
    ("presence_logs", "async_get_presence_logs"),
    ("ddns_logs", "async_get_ddns_logs"),
    ("wireless_logs", "async_get_wireless_logs"),
    ("system_logs", "async_get_system_logs"),
    ("mac_mode", "async_get_mac_mode"),
    ("mac_rules", "async_get_mac_rules"),
    ("backup_list", "async_get_backup_list"),
    ("upgrade_info", "async_get_upgrade_info"),
    ("upgrade_status", "async_get_upgrade_status"),
    ("disks", "async_get_disks"),
)


class IkuaiError(Exception):
    """iKuai API 异常基类."""

    def __init__(self, message: str, *, status: int | None = None, code: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class IkuaiAuthError(IkuaiError):
    """认证/权限失效（token 无效或缺失），不可重试、不可缓存."""


class IkuaiNotFoundError(IkuaiError):
    """端点不存在（404），负面缓存."""


class IkuaiTransientError(IkuaiError):
    """瞬时故障（5xx / 超时 / 连接中断），仅此类重试并允许 stale-on-error."""


class IkuaiClientError(IkuaiError):
    """其他客户端错误（4xx），不重试、不返旧缓存."""


class IkuaiAPI:
    """iKuai OpenAPI 异步客户端."""

    def __init__(self, hass: HomeAssistant, host: str, token: str) -> None:
        self.host = host.rstrip("/")
        self.token = token
        self._session: ClientSession = async_get_clientsession(hass)
        self._semaphore = asyncio.Semaphore(3)
        self._cache: dict[str, tuple[float, Any]] = {}
        self._failed_until: dict[str, float] = {}  # 负面缓存
        self._inflight: dict[str, asyncio.Task] = {}  # single-flight

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _async_fetch_once(
        self, method: str, url: str, json_data: dict | list | None
    ) -> tuple[dict[str, Any], int]:
        """执行一次原始 HTTP 请求并解析 JSON，返回 (payload, status)."""
        try:
            async with self._session.request(
                method, url, headers=self._headers(), json=json_data,
                ssl=False, timeout=_HTTP_TIMEOUT,
            ) as response:
                status = response.status
                raw_text = await response.text()
        except (asyncio.TimeoutError, ClientConnectorError, ServerDisconnectedError) as err:
            raise IkuaiTransientError(f"{method} {url}: {err}") from err
        except ClientError as err:
            raise IkuaiTransientError(f"{method} {url}: {err}") from err

        # 兼容 iKuai 偶发的 "data":timeout 非法 JSON
        raw_text = raw_text.replace('"data":timeout', '"data":[]')
        try:
            payload = json.loads(raw_text, strict=False)
        except json.JSONDecodeError:
            payload = {"_raw_text": raw_text}
        if not isinstance(payload, dict):
            payload = {"_raw": payload}
        return payload, status

    def _classify(self, endpoint: str, status: int, payload: dict[str, Any]) -> None:
        """按 HTTP 状态与业务码分级，认证失效优先于一切降级."""
        code = payload.get("code")
        if status in _AUTH_HTTP_STATUS or code == _AUTH_ERROR_CODE:
            raise IkuaiAuthError(
                f"iKuai 认证失效 (endpoint={endpoint}, status={status}, "
                f"code={code}, message={payload.get('message')})",
                status=status, code=code,
            )
        if status == 404:
            self._failed_until[endpoint] = time.time() + _NEGATIVE_CACHE_TTL
            raise IkuaiNotFoundError(f"{endpoint}: 404", status=status, code=code)
        if status >= 500 or status == 429:
            raise IkuaiTransientError(
                f"{endpoint}: HTTP {status}, code={code}, message={payload.get('message')}",
                status=status, code=code,
            )
        if status >= 400:
            raise IkuaiClientError(
                f"{endpoint}: HTTP {status}, code={code}, message={payload.get('message')}",
                status=status, code=code,
            )

    async def _async_execute(
        self,
        method: str,
        endpoint: str,
        json_data: dict | list | None,
        timeout: float,
        mode: Literal["results", "payload", "response"],
    ) -> Any:
        """带总超时预算与有界退避重试的实际执行体."""
        url = f"{self.host}{endpoint}"
        async with asyncio.timeout(timeout):
            for attempt in range(_MAX_RETRIES + 1):
                try:
                    async with self._semaphore:
                        payload, status = await self._async_fetch_once(method, url, json_data)
                    self._classify(endpoint, status, payload)

                    results = payload.get("results", {})
                    if method == "GET" and CACHE_TTL.get(endpoint, 0) > 0:
                        # 缓存按响应到达时刻写回，慢响应不侵蚀缓存寿命
                        self._cache[endpoint] = (time.time(), results)
                    if mode == "response":
                        return payload, status
                    return results if mode == "results" else payload
                except IkuaiAuthError:
                    # 认证失效：不重试、不缓存、不返旧缓存，直接上抛
                    raise
                except IkuaiTransientError:
                    if attempt >= _MAX_RETRIES:
                        if endpoint in self._cache:
                            LOGGER.debug("API 瞬时故障，返回旧缓存: %s", endpoint)
                            return self._cache[endpoint][1]
                        raise
                    # 退避在 semaphore 外执行，不占并发槽位
                    await asyncio.sleep(_RETRY_BACKOFF[attempt] + random.uniform(0, 0.05))

    async def async_request(
        self,
        method: str,
        endpoint: str,
        json_data: dict | list | None = None,
        *,
        timeout: float = _REQUEST_BUDGET,
        mode: Literal["results", "payload", "response"] = "results",
    ) -> Any:
        """统一请求内核：缓存 + 单飞 + 限流 + 分级错误 + 有界重试 + 总超时预算."""
        # 仅对 GET 的结果模式启用缓存与 single-flight；动作类与非 results 模式直连
        if method == "GET" and mode == "results":
            now = time.time()
            if self._failed_until.get(endpoint, 0) > now:
                return {}
            last_ts, cached = self._cache.get(endpoint, (0.0, None))
            if cached is not None and now - last_ts < CACHE_TTL.get(endpoint, 0):
                return cached

            inflight = self._inflight.get(endpoint)
            if inflight is not None:
                return await inflight

            task = asyncio.create_task(
                self._async_execute(method, endpoint, json_data, timeout, mode)
            )
            self._inflight[endpoint] = task
            try:
                return await task
            finally:
                self._inflight.pop(endpoint, None)

        return await self._async_execute(method, endpoint, json_data, timeout, mode)

    async def async_call_custom_api(
        self,
        method: str,
        path: str,
        params: dict | list | str | None = None,
        timeout: float = 15,
        raw: bool = False,
    ) -> dict[str, Any]:
        """通用 API 调用（探索性 / 未原生接入的接口）."""
        if not path.startswith("/api/"):
            raise ValueError("path 必须以 /api/ 开头")

        if isinstance(params, str):
            params = json.loads(params) if params.strip() else None

        endpoint = path
        json_body: dict | list | None = None
        if method.upper() == "GET":
            if isinstance(params, dict):
                qs = urlencode(params)
                sep = "&" if "?" in path else "?"
                endpoint = f"{path}{sep}{qs}"
        else:
            json_body = params if isinstance(params, (dict, list)) else None

        try:
            payload, status = await self.async_request(
                method.upper(), endpoint, json_body, timeout=timeout, mode="response"
            )
        except IkuaiError as err:
            return {
                "success": False,
                "status": err.status,
                "code": err.code,
                "message": str(err),
                "data": None,
            }

        data_field = payload if raw else payload.get("results", payload)
        return {
            "success": 200 <= status < 300,
            "status": status,
            "code": payload.get("code"),
            "message": payload.get("message"),
            "data": data_field,
        }

    # --- 基础监控类 (System Monitoring) ---
    async def async_get_system_info(self) -> dict[str, Any]:
        """获取系统实时状态 (/api/v4.0/monitoring/system)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/system")

    async def async_get_lan_devices(self) -> dict[str, Any]:
        """获取IPv4在线终端统计 (/api/v4.0/monitoring/clients-online)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/clients-online?limit=500")

    async def async_get_wifi_stats(self) -> dict[str, Any]:
        """获取无线AP统计 (/api/v4.0/monitoring/wireless-statistics)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/wireless-statistics")

    async def async_get_wifi_score(self) -> dict[str, Any]:
        """获取无线网络评分 (/api/v4.0/monitoring/wireless-score)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/wireless-score")

    async def async_get_v6_traffic(self) -> dict[str, Any]:
        """获取IPv6线路详情 (/api/v4.0/monitoring/interfaces-traffic-v6)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/interfaces-traffic-v6")

    # --- 接口与流量类 (Network Interfaces) ---
    async def async_get_iface_status(self) -> dict[str, Any]:
        """获取线路状态监控 (/api/v4.0/monitoring/interfaces-status)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/interfaces-status")

    # --- 日志与事件类 (Logs & Events) ---
    async def async_get_message_center(self) -> dict[str, Any]:
        """获取消息中心列表 (/api/v4.0/log/message-center)"""
        params = "limit=10&order=desc&order_by=id"
        return await self.async_request("GET", f"/api/v4.0/log/message-center?{params}")

    async def async_get_presence_logs(self) -> dict[str, Any]:
        """获取终端上下线日志 (/api/v4.0/log/terminal-presence)"""
        params = "limit=10&order=desc&order_by=id"
        return await self.async_request("GET", f"/api/v4.0/log/terminal-presence?{params}")

    async def async_get_ddns_logs(self) -> dict[str, Any]:
        """获取动态域名日志 (GET /api/v4.0/log/ddns)."""
        params = "limit=10&order=desc&order_by=id"
        return await self.async_request("GET", f"/api/v4.0/log/ddns?{params}")

    async def async_get_wireless_logs(self) -> dict[str, Any]:
        """获取无线终端上下线日志 (GET /api/v4.0/log/wireless)."""
        params = "limit=10&order=desc&order_by=id"
        return await self.async_request("GET", f"/api/v4.0/log/wireless?{params}")

    async def async_get_system_logs(self) -> dict[str, Any]:
        """获取系统运行日志 (GET /api/v4.0/log/system)."""
        params = "limit=10&order=desc&order_by=id"
        return await self.async_request("GET", f"/api/v4.0/log/system?{params}")

    # --- 安全管理类 (Security) ---
    async def async_get_mac_mode(self) -> dict[str, Any]:
        """获取全局MAC访问控制模式 (/api/v4.0/security/mac-mode)"""
        return await self.async_request("GET", "/api/v4.0/security/mac-mode")

    async def async_get_mac_rules(self) -> dict[str, Any]:
        """获取MAC黑白名单策略列表 (/api/v4.0/security/mac-rules)"""
        return await self.async_request("GET", "/api/v4.0/security/mac-rules?limit=100")

    # --- 升级与备份类 (Upgrade & Backup) ---
    async def async_get_backup_list(self) -> dict[str, Any]:
        """获取备份信息 (/api/v4.0/system/backup)"""
        return await self.async_request("GET", "/api/v4.0/system/backup")

    async def async_get_upgrade_info(self) -> dict[str, Any]:
        """获取系统版本及更新详情 (/api/v4.0/system/upgrade)"""
        return await self.async_request("GET", "/api/v4.0/system/upgrade")

    async def async_get_upgrade_status(self) -> dict[str, Any]:
        """获取固件升级进度状态 (/api/v4.0/system/upgrade:status)"""
        return await self.async_request("GET", "/api/v4.0/system/upgrade:status")

    # --- 存储与维护类 (Storage & Maintenance) ---
    async def async_get_disks(self) -> dict[str, Any]:
        """获取系统磁盘信息 (/api/v4.0/system/disks)"""
        return await self.async_request("GET", "/api/v4.0/system/disks")

    # --- 服务支持查询接口 (Service Response Support) ---
    async def async_get_client_traffic_summary(self) -> dict[str, Any]:
        """获取终端当日流量统计排行 (/api/v4.0/monitoring/clients-traffic-summary)"""
        return await self.async_request("GET", "/api/v4.0/monitoring/clients-traffic-summary?limit=100")

    async def async_get_client_protocol_stats(self, mac: str, ip: str) -> dict[str, Any]:
        """获取指定终端的协议分类流量统计 (/api/v4.0/monitoring/clients/protocols)"""
        endpoint = f"/api/v4.0/monitoring/clients/protocols?mac={mac}&ip={ip}"
        return await self.async_request("GET", endpoint)

    async def async_get_offline_history(self, limit: int = 20) -> dict[str, Any]:
        """获取终端离线统计历史 (/api/v4.0/monitoring/clients-offline)"""
        params = f"limit={limit}&order=desc&order_by=logout_time&page=1"
        endpoint = f"/api/v4.0/monitoring/clients-offline?{params}"
        return await self.async_request("GET", endpoint)

    # --- 执行动作 (Control Actions) ---
    async def async_trigger_backup(self) -> bool:
        """立即执行备份 (POST)"""
        await self.async_request("POST", "/api/v4.0/system/backup")
        self._cache.pop("/api/v4.0/system/backup", None)
        return True

    async def async_check_upgrade(self) -> bool:
        """发起版本检测 (POST)"""
        await self.async_request("POST", "/api/v4.0/system/upgrade:check")
        self._cache.pop("/api/v4.0/system/upgrade", None)
        return True

    async def async_start_upgrade(self) -> bool:
        """立即升级 (POST)"""
        await self.async_request("POST", "/api/v4.0/system/upgrade:start", json_data={"type": "system"})
        return True

    async def async_trigger_immediate_reboot(self) -> bool:
        """创建一次性计划实现1分钟内重启."""
        tz = ZoneInfo("Asia/Shanghai")
        now = datetime.now(tz)
        reboot_time = now + timedelta(minutes=1)
        payload = {
            "enabled": "yes", "event": "reboot", "strategy": "one",
            "cycle_time": reboot_time.strftime("%Y-%m-%d"),
            "time": reboot_time.strftime("%H:%M"),
            "tagname": "HA_Reboot", "comment": "Reboot"
        }
        await self.async_request("POST", "/api/v4.0/system/reboot-schedules", json_data=payload)
        return True

    async def async_set_mac_mode(self, mode_code: int) -> bool:
        """设置黑白名单模式 (PUT)"""
        await self.async_request("PUT", "/api/v4.0/security/mac-mode", json_data={"acl_mac": mode_code})
        self._cache.pop("/api/v4.0/security/mac-mode", None)
        return True

    async def async_toggle_mac_rule(self, rule_id: int, enabled: bool) -> bool:
        """开关指定MAC规则 (PATCH)"""
        payload = {"enabled": "yes" if enabled else "no"}
        await self.async_request("PATCH", f"/api/v4.0/security/mac-rules/{rule_id}", json_data=payload)
        self._cache.pop("/api/v4.0/security/mac-rules?limit=100", None)
        return True

    async def async_add_mac_rule(self, payload: dict[str, Any]) -> dict[str, Any]:
        """创建MAC规则 (POST)"""
        res = await self.async_request("POST", "/api/v4.0/security/mac-rules", json_data=payload)
        self._cache.pop("/api/v4.0/security/mac-rules?limit=100", None)
        return res

    async def async_delete_mac_rule(self, rule_id: int) -> bool:
        """彻底删除MAC规则 (DELETE)"""
        await self.async_request("DELETE", f"/api/v4.0/security/mac-rules/{rule_id}")
        self._cache.pop("/api/v4.0/security/mac-rules?limit=100", None)
        return True

    # --- 核心调度器：一次并发调度，按 key 返回 ---
    async def async_get_all_data(self) -> dict[str, Any]:
        """一次 gather 全端点，仍由 Semaphore(3) 限流；按 key 返回避免顺序耦合."""
        coros = [getattr(self, method_name)() for _, method_name in _DATA_ENDPOINTS]
        results = await asyncio.gather(*coros, return_exceptions=True)
        return {key: result for (key, _), result in zip(_DATA_ENDPOINTS, results)}
