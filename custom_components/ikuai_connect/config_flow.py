"""iKuai Connect 配置流实现."""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import IkuaiAPI, IkuaiAuthError
from .const import (
    CONF_OFFLINE_GRACE_PERIOD,
    CONF_TRACKER_CONFIG,
    DEFAULT_OFFLINE_GRACE_PERIOD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LOGGER,
)
from .helpers import extract_name_from_label, normalize_mac


class IkuaiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """处理 iKuai Connect 的初次配置和重新配置."""

    VERSION = 1

    def _get_login_schema(
        self, defaults: dict[str, Any] | None = None, is_reconfigure: bool = False
    ) -> vol.Schema:
        """生成登录表单 Schema."""
        if defaults is None:
            defaults = {}

        schema = {}
        # 只有在初次安装时显示集成标题
        if not is_reconfigure:
            schema[
                vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "iKuai Connect"))
            ] = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))

        schema.update(
            {
                vol.Required(
                    CONF_HOST, default=defaults.get(CONF_HOST, "https://10.10.10.1")
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Required(CONF_TOKEN, default=defaults.get(CONF_TOKEN)): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return vol.Schema(schema)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理初次安装步骤."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].rstrip("/")
            token = user_input[CONF_TOKEN]
            name = user_input[CONF_NAME]

            # 校验名称唯一性，防止主设备名冲突导致 entity_id 出现 _2
            current_entries = self._async_current_entries()
            for entry in current_entries:
                if entry.data.get(CONF_NAME) == name:
                    errors[CONF_NAME] = "name_exists"
                    break

            if not errors:
                gwid: str | None = None
                try:
                    api = IkuaiAPI(self.hass, host, token)
                    sys_res = await api.async_get_system_info()
                    gwid = (
                        sys_res.get("sysinfo", {}).get("gwid")
                        if isinstance(sys_res, dict)
                        else None
                    )
                    if not gwid:
                        raise ValueError("未获取到 gwid，拒绝落库")
                except IkuaiAuthError:
                    errors["base"] = "invalid_auth"
                except Exception:  # pylint: disable=broad-except
                    errors["base"] = "cannot_connect"

                if not errors and gwid:
                    # 以硬件 gwid 作为条目唯一 ID；AbortFlow 须在 try 外冒泡，不得被 except Exception 吞掉
                    await self.async_set_unique_id(gwid)
                    self._abort_if_unique_id_configured()
                    # 过渡期兼容尚未迁移的存量 host 条目防重
                    self._async_abort_entries_match({CONF_HOST: host})
                    # 条目标题 = 主机地址（去协议前缀，保留端口以区分多实例）；名称落库供主设备名使用
                    return self.async_create_entry(
                        title=host.split("//")[-1],
                        data={
                            CONF_HOST: host,
                            CONF_TOKEN: token,
                            CONF_NAME: name,
                            CONF_TRACKER_CONFIG: {},
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=self._get_login_schema(user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """处理重新配置流程."""
        errors: dict[str, str] = {}
        reconfig_entry = self._get_reconfigure_entry()

        if user_input is not None:
            host = user_input[CONF_HOST].rstrip("/")
            token = user_input[CONF_TOKEN]

            try:
                api = IkuaiAPI(self.hass, host, token)
                await api.async_get_system_info()
                return self.async_update_reload_and_abort(
                    reconfig_entry,
                    data={
                        **reconfig_entry.data,
                        CONF_HOST: host,
                        CONF_TOKEN: token,
                    },
                )
            except IkuaiAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # pylint: disable=broad-except
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._get_login_schema(
                defaults={
                    CONF_HOST: reconfig_entry.data[CONF_HOST],
                    CONF_TOKEN: reconfig_entry.data[CONF_TOKEN],
                },
                is_reconfigure=True,
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """认证失效后的重新认证引导入口."""
        return await self.async_step_reauth_confirm(user_input)

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """仅更新 token；host 沿用原条目，不涉及条目 unique_id."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            token = user_input[CONF_TOKEN]
            try:
                api = IkuaiAPI(self.hass, entry.data[CONF_HOST], token)
                await api.async_get_system_info()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: token}
                )
            except IkuaiAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # pylint: disable=broad-except
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> IkuaiOptionsFlowHandler:
        """获取选项流处理器."""
        return IkuaiOptionsFlowHandler()


class IkuaiOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    """处理集成选项、终端追踪及高级参数."""

    def __init__(self) -> None:
        """Initialize."""
        self._selected_devices: list[str] = []
        self._discovered_map: dict[str, str] = {}
        self._temp_options: dict[str, Any] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """配置主菜单."""
        # 必须深拷贝：嵌套的 tracker_config 仍与 entry.options 共享引用，就地写会污染。
        if self._temp_options is None:
            self._temp_options = deepcopy(dict(self.config_entry.options))

        if user_input is not None:
            next_action = user_input.get("manage_action", "none")

            # 合并基础设置到缓存中
            self._temp_options.update(
                {
                    CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                    CONF_OFFLINE_GRACE_PERIOD: user_input[CONF_OFFLINE_GRACE_PERIOD],
                }
            )

            if next_action == "add":
                return await self.async_step_scan()
            if next_action == "remove":
                return await self.async_step_remove()

            return self.async_create_entry(title="", data=self._temp_options)

        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        current_period = self.config_entry.options.get(
            CONF_OFFLINE_GRACE_PERIOD, DEFAULT_OFFLINE_GRACE_PERIOD
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                        vol.Coerce(int), vol.Range(min=5, max=300)
                    ),
                    vol.Required(
                        CONF_OFFLINE_GRACE_PERIOD, default=current_period
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1, max=60, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                    vol.Required("manage_action", default="none"): SelectSelector(
                        SelectSelectorConfig(
                            options=["none", "add", "remove"],
                            translation_key="manage_action",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )

    async def async_step_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """从路由器扫描当前在线终端与近期离线终端."""
        errors: dict[str, str] = {}

        # IkuaiAPI（与 async_step_user、async_step_reconfigure 的取源方式一致）。
        coordinator = getattr(self.config_entry, "runtime_data", None)
        api: IkuaiAPI | None = getattr(coordinator, "api", None)
        if api is None:
            host = self.config_entry.data.get(CONF_HOST)
            token = self.config_entry.data.get(CONF_TOKEN)
            if host and token:
                api = IkuaiAPI(self.hass, host, token)

        if user_input is not None:
            self._selected_devices = user_input.get("devices", [])
            if not self._selected_devices:
                errors["base"] = "no_devices_selected"
            else:
                return await self.async_step_configure_devices()

        def _build_label(item: dict[str, Any]) -> str:
            mac = normalize_mac(item.get("mac", ""))
            ip = item.get("ip_addr", "")
            # 优先级逻辑：终端名 > 型号 > 备注
            termname = item.get("termname", "")
            model = item.get("client_model", "")
            comment = extract_name_from_label(item.get("comment", ""))
            name_priority = termname or model or comment
            return (
                f"{mac} | {ip} ({name_priority})" if name_priority else f"{mac} | {ip}"
            )

        try:
            if api is None:
                raise RuntimeError("集成尚未完成加载，且无法从配置条目读取凭据")
            # 1) 在线终端（必选源，失败直接报错）
            online_res = await api.async_get_lan_devices()
            online_list = online_res.get("data", [])

            # 2) 近期离线终端（补充源，失败不阻断扫描，仅回退到在线列表）
            offline_list: list[dict[str, Any]] = []
            try:
                offline_res = await api.async_get_offline_history(limit=200)
                offline_list = offline_res.get("offline_data", [])
            except Exception as err:  # pylint: disable=broad-except
                LOGGER.warning("离线终端扫描失败，仅使用在线列表: %s", err)

            # 历史脏 key 可能未归一化（大小写/冒号），须归一后比对，否则同设备重复写入。
            existing_trackers = {
                normalize_mac(mac)
                for mac in self._temp_options.get(CONF_TRACKER_CONFIG, {})
            }
            self._discovered_map = {}

            # 在线优先：先入在线终端（含实时 IP 与流量），近期离线终端作为补充追加在后。
            for item in online_list:
                mac = normalize_mac(item.get("mac", ""))
                if mac and mac not in existing_trackers:
                    self._discovered_map[mac] = _build_label(item)
            for item in offline_list:
                mac = normalize_mac(item.get("mac", ""))
                if mac and mac not in existing_trackers:
                    self._discovered_map.setdefault(mac, _build_label(item))

            if not self._discovered_map:
                errors["base"] = "no_new_devices_found"
        except Exception as err:  # pylint: disable=broad-except
            LOGGER.error("Scan error: %s", err)
            errors["base"] = "cannot_connect"

        device_options = [
            {"value": mac, "label": label}
            for mac, label in self._discovered_map.items()
        ]

        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema({
                vol.Optional("devices"): SelectSelector(
                    SelectSelectorConfig(
                        options=device_options,
                        multiple=True, # 允许多选
                        mode=SelectSelectorMode.LIST,
                    )
                )
            }),
            errors=errors,
        )

    async def async_step_configure_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """循环迭代配置每一个选中的设备."""
        if not self._selected_devices:
            # 所有设备配完，保存
            return self.async_create_entry(title="", data=self._temp_options)

        current_mac = self._selected_devices[0]

        if user_input is not None:
            tracker_config = self._temp_options.setdefault(CONF_TRACKER_CONFIG, {})
            tracker_config[normalize_mac(current_mac)] = {
                "name": user_input[CONF_NAME],
                "buffer": user_input[CONF_OFFLINE_GRACE_PERIOD],
            }
            self._temp_options[CONF_TRACKER_CONFIG] = tracker_config
            self._selected_devices.pop(0)
            # 递归调用处理下一个设备，重置 user_input
            return await self.async_step_configure_devices(user_input=None)

        label_info = self._discovered_map.get(current_mac, "")
        # 提取终端名称优先级逻辑 (匹配括号内容)
        name_match = re.search(r"\((.*?)\)", label_info)
        if name_match and name_match.group(1).strip():
            default_name = name_match.group(1).strip()
        else:
            default_name = f"Client {current_mac.replace(':', '')[-4:]}"

        return self.async_show_form(
            step_id="configure_devices",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=default_name): str,
                    vol.Required(
                        CONF_OFFLINE_GRACE_PERIOD, default=10
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1, max=60, unit_of_measurement="min", mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
            description_placeholders={
                "device": f"{default_name} ({current_mac})",
                "remaining": str(len(self._selected_devices)),
            },
        )

    async def async_step_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """移除现有的追踪终端."""
        tracker_config = dict(self._temp_options.get(CONF_TRACKER_CONFIG, {}))

        if user_input is not None:
            removed_macs = []
            for mac in user_input.get("devices_to_remove", []):
                if tracker_config.pop(mac, None) is not None:
                    removed_macs.append(mac)

            self._temp_options[CONF_TRACKER_CONFIG] = tracker_config
            # 事件驱动删除：实体唯一合法删除点，不依赖轮询 diff 推断（删光亦合法）。
            if removed_macs:
                self._async_remove_tracker_entities(removed_macs)
            return self.async_create_entry(title="", data=self._temp_options)

        if not tracker_config:
            # 空列表无法提交，无可删设备直接终止
            return self.async_abort(reason="no_tracked_devices")

        current_options = [
            {"value": mac, "label": f"{conf.get('name', mac)} ({mac})"}
            for mac, conf in tracker_config.items()
        ]

        return self.async_show_form(
            step_id="remove",
            data_schema=vol.Schema({
                vol.Optional("devices_to_remove"): SelectSelector(
                    SelectSelectorConfig(
                        options=current_options,
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                )
            }),
        )

    @callback
    def _async_remove_tracker_entities(self, removed_macs: list[str]) -> None:
        """删除被移除设备对应的追踪实体."""
        ent_reg = er.async_get(self.hass)
        removed_clean = {normalize_mac(mac).replace(":", "") for mac in removed_macs}
        for entity in er.async_entries_for_config_entry(
            ent_reg, self.config_entry.entry_id
        ):
            if entity.domain != "device_tracker" or "_track_" not in entity.unique_id:
                continue
            # uid 形如 {gwid}_track_{mac_clean}，末段即无冒号小写 MAC
            if entity.unique_id.rsplit("_track_", 1)[-1] in removed_clean:
                LOGGER.info("移除追踪实体: %s", entity.entity_id)
                ent_reg.async_remove(entity.entity_id)
