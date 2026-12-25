"""ikuai connect 存量条目 unique_id 与设备标识迁移（host → gwid）."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN, LOGGER


def migrate_entry_to_gwid(
    hass: HomeAssistant, entry: ConfigEntry, gwid: str | None
) -> None:
    """迁移存量条目：条目 unique_id 与主/子设备标识从 host 改为 gwid."""
    if not gwid:
        return

    # 1) 条目 unique_id：host.lower() → gwid（entry_id 不变，实体 uid 不重建）
    if entry.unique_id != gwid:
        occupied = hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, gwid
        )
        if occupied is not None:
            LOGGER.warning(
                "gwid %s 已被其他条目占用，跳过迁移（entry_id=%s）",
                gwid,
                entry.entry_id,
            )
            return
        old_uid = entry.unique_id
        hass.config_entries.async_update_entry(entry, unique_id=gwid)
        LOGGER.info("条目 unique_id 已迁移: %s → %s", old_uid, gwid)

    # 2) 主/子设备标识原地改 gwid：device_id / parent 引用不变，保留自定义名与区域
    _migrate_device_identifiers(hass, entry, gwid)


def _migrate_device_identifiers(
    hass: HomeAssistant, entry: ConfigEntry, gwid: str
) -> None:
    """原地改写主设备与子设备的 host 前缀标识."""
    dev_reg = dr.async_get(hass)
    old_host = entry.data[CONF_HOST]

    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        new_identifiers = _replace_host_prefix(old_host, gwid, set(dev.identifiers))
        if new_identifiers != set(dev.identifiers):
            dev_reg.async_update_device(dev.id, new_identifiers=new_identifiers)
            LOGGER.info("设备标识已迁移: %s → %s", dev.identifiers, new_identifiers)

    for child in dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id):
        new_identifiers = _replace_host_prefix(old_host, gwid, set(child.identifiers))
        if new_identifiers != set(child.identifiers):
            dev_reg.async_update_child_device(child.id, new_identifiers=new_identifiers)
            LOGGER.info("子设备标识已迁移: %s → %s", child.identifiers, new_identifiers)


def _replace_host_prefix(
    old_host: str, gwid: str, identifiers: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    """把 ikuai 设备标识的 host 前缀替换为 gwid，其他域原样保留."""
    return {
        (DOMAIN, gwid + ident[len(old_host):])
        if domain == DOMAIN and ident.startswith(old_host)
        else (domain, ident)
        for domain, ident in identifiers
    }
