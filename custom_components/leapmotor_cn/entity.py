"""实体基类。"""

from __future__ import annotations

from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LeapmotorCoordinator


class LeapmotorEntity(CoordinatorEntity[LeapmotorCoordinator]):
    """所有实体共用的设备信息与命名。

    ⚠️ 只挂**一个**设备(整车) —— 曾经按官方 App 的分区把"空调与舒适"拆成子设备,
    那会让设备页凭空多出一个条目, 已改回。实体之间的顺序见 const.PLATFORMS 与
    各平台的 add() 顺序(设备页按注册顺序显示)。
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: LeapmotorCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.vin}_{key}"
        # `translation_key` = 这个实体的**机器可读名字**(就是各平台传进来的 key, 全局唯一)。
        # 前端卡片不该靠 entity_id 拼字符串认实体(中文名/语言一变就失效) —— 用
        # "platform=leapmotor + 同一设备 + translation_key" 才是稳的, 我们的卡片就是这么找的。
        # 注意: 这里**不影响**实体显示名 —— 显式 `_attr_name` 优先于翻译, 中文名照旧。
        self._attr_translation_key = key

    @property
    def device_info(self) -> DeviceInfo:
        v = self.coordinator.vehicle
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.vin)},
            manufacturer="Leapmotor",
            name=f"零跑 {v.car_type if v else ''} {self.coordinator.vin[-6:]}".strip(),
            model=(v.car_type if v else None),
            serial_number=self.coordinator.vin,
            configuration_url="https://github.com/MiRaToo/ha-leapmotor-cn",
        )


def setup_port_discovery(
    entry: ConfigEntry,
    coordinator: LeapmotorCoordinator,
    add_entities: Callable[[list[Any]], None],
    supported: Callable[[dict[str, Any], LeapmotorCoordinator], tuple[Any, ...]],
    factory: Callable[[Any], Any],
) -> None:
    """按 kerniger CN 0.8.0b4 的 fail-closed 门禁注册移植实体。

    参照 `cn/entity_discovery.py`: 只有"本轮确实返回了来源信号"的实体才创建;
    首帧之后晚到的信号会补建, 已建过的 key 不重复注册(重启后仍在实体注册表里,
    不会因为某个信号暂时缺席而变成孤儿实体)。

    :param supported: `(cn_port 视图, coordinator) -> 描述元组`, 由各平台实现。
    :param factory:   `描述 -> 实体实例`。
    """
    seen: set[str] = set()

    @callback
    def _discover() -> None:
        view = (coordinator.data or {}).get("cn_port") or {}
        created: list[Any] = []
        for description in supported(view, coordinator):
            key = str(description.key)
            if key in seen:
                continue
            seen.add(key)
            created.append(factory(description))
        if created:
            add_entities(created)

    unsubscribe = coordinator.async_add_listener(_discover)

    @callback
    def _stop_discovery() -> None:
        """解除监听。必须是返回 None 的显式函数(issue #8: HA 会把非 None 返回值当协程)。"""
        unsubscribe()

    entry.async_on_unload(_stop_discovery)
    _discover()


class LeapmotorPortEntity(LeapmotorEntity):
    """kerniger CN 0.8.0b4 移植实体的共用部分。

    与参照实现的差异只有一处: 设备信息沿用本集成的(同一台车、同一个设备标识),
    这样移植实体和原有中文实体出现在**同一台车辆设备**下, 不会多出第二个设备。
    其余(英文名 / unique_id 结构 / translation_key 不参与翻译)与 0.8.0b4 一致。
    """

    def __init__(self, coordinator: LeapmotorCoordinator, description: Any) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._attr_name = description.name
        # 参照实现没有这些 key 的翻译条目; 置空避免 HA 查不到翻译时回落到 key 文本。
        self._attr_translation_key = None
        # 与 0.8.0b4 的 f"{DOMAIN_CN}_{entry_id}_{vin}_{key}" 完全同构(本集成 DOMAIN 即 leapmotor_cn),
        # 同时与本集成原有的 f"{vin}_{key}" 不冲突。
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.entry.entry_id}_{coordinator.vin}_{description.key}"
        )

    @property
    def _view(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("cn_port") or {}

    @property
    def _status(self) -> dict[str, Any]:
        return self._view.get("status") or {}

    @property
    def available(self) -> bool:
        return super().available and bool(self._status)
