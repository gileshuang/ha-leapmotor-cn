"""kerniger CN 0.8.0b4 移植: 二进制传感器(4 门 / 交直流枪 / 充电完成 / 哨兵)。

来源: kerniger/leapmotor-ha @ origin/feat/eu-cn-0.8.0b1 的 cn/binary_sensor.py。
与参照实现一致的三点:
  * 名称保持英文原文(不翻译);
  * 门禁 fail-closed —— 来源信号本轮没返回就不建实体(B05 车型例外);
  * 车门状态超过 15 分钟(见 cn_port.MAX_STATUS_AGE)即 unknown, 避免用陈旧帧报"车门关着"。
"""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .cn_port import MAX_STATUS_AGE, is_fresh, timestamp_seconds
from .const import DOMAIN
from .coordinator import LeapmotorCoordinator
from .entity import LeapmotorPortEntity, setup_port_discovery

PORT_SENTRY = BinarySensorEntityDescription(key="sentry_enabled", name="Sentry mode")

PORT_CHARGING_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(
        key="ac_input", name="AC charging input", device_class=BinarySensorDeviceClass.PLUG
    ),
    BinarySensorEntityDescription(
        key="dc_input", name="DC charging input", device_class=BinarySensorDeviceClass.PLUG
    ),
    # 完成态只认 chargeState == 2; 3736 的名字不能证明语义(参照实现的结论, 照搬)。
    BinarySensorEntityDescription(key="charge_completed", name="Charge completed"),
)

PORT_DOOR_DESCRIPTIONS: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(
        key="driver_door_open", name="Driver door", device_class=BinarySensorDeviceClass.DOOR),
    BinarySensorEntityDescription(
        key="passenger_door_open", name="Passenger door", device_class=BinarySensorDeviceClass.DOOR),
    BinarySensorEntityDescription(
        key="left_rear_door_open", name="Left rear door", device_class=BinarySensorDeviceClass.DOOR),
    BinarySensorEntityDescription(
        key="right_rear_door_open", name="Right rear door", device_class=BinarySensorDeviceClass.DOOR),
)

# key → 来源具名信号(门禁用; 与 cn_port.SIGNAL_NAMES 的取值名对应)。
PORT_SOURCE_SIGNALS: dict[str, str] = {
    "ac_input": "acInputSlowCharge",
    "dc_input": "dcInputFastCharge",
    "charge_completed": "chargeState",
    "driver_door_open": "lbcmDriverDoorStatus",
    "passenger_door_open": "rbcmDriverDoorStatus",
    "left_rear_door_open": "lbcmLeftRearDoorStatus",
    "right_rear_door_open": "rbcmRightRearDoorStatus",
}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            add: AddEntitiesCallback) -> None:
    coordinator: LeapmotorCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_port_discovery(entry, coordinator, add, _port_supported, _port_factory(coordinator))


def _port_supported(view: dict[str, Any],
                    coordinator: LeapmotorCoordinator
                    ) -> tuple[BinarySensorEntityDescription, ...]:
    """参照实现 supported_descriptions(): 只返回来源信号存在的实体。"""
    names = view.get("cn_raw_signal_names") or ()
    available = {name for name in names if isinstance(name, str)}
    model = str((view.get("vehicle") or {}).get("car_type") or "").upper()
    descriptions: list[BinarySensorEntityDescription] = []
    # B05 是参照实现里唯一"全量 profile"的车型: 休眠车首帧不全会把实体判成不支持。
    if model == "B05" or "sentryMode" in available:
        descriptions.append(PORT_SENTRY)
    for description in (*PORT_CHARGING_DESCRIPTIONS, *PORT_DOOR_DESCRIPTIONS):
        if PORT_SOURCE_SIGNALS.get(description.key) in available:
            descriptions.append(description)
    return tuple(descriptions)


def _port_factory(coordinator: LeapmotorCoordinator):
    def _make(description: BinarySensorEntityDescription) -> BinarySensorEntity:
        if description.key == PORT_SENTRY.key:
            return LeapmotorPortBinary(coordinator, description)
        if description.key in {d.key for d in PORT_DOOR_DESCRIPTIONS}:
            return LeapmotorPortDoor(coordinator, description)
        return LeapmotorPortCharging(coordinator, description)

    return _make


class LeapmotorPortBinary(LeapmotorPortEntity, BinarySensorEntity):
    """哨兵模式等直接读 status 段的开关量。"""

    def __init__(self, coordinator: LeapmotorCoordinator,
                 description: BinarySensorEntityDescription) -> None:
        super().__init__(coordinator, description)
        self._attr_device_class = description.device_class

    @property
    def is_on(self) -> bool | None:
        value = self._status.get(self.entity_description.key)
        return value if isinstance(value, bool) else None


class LeapmotorPortCharging(LeapmotorPortBinary):
    """AC/DC 充电输入与"充电完成": 读 cn_port 的 charging 段。

    注意这不是"正在充电": AC/DC 输入只是连接标志; 完成态只认 chargeState == 2。
    """

    @property
    def is_on(self) -> bool | None:
        value = (self._view.get("charging") or {}).get(self.entity_description.key)
        return value if isinstance(value, bool) else None


class LeapmotorPortDoor(LeapmotorPortBinary):
    """车门状态: 云时间戳过期即 unknown(参照实现 CNDoorSensor 的 15 分钟过期)。"""

    _cancel_expiry = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._clear_expiry)
        self._schedule_expiry()

    @callback
    def _clear_expiry(self) -> None:
        if self._cancel_expiry is not None:
            self._cancel_expiry()
            self._cancel_expiry = None

    @callback
    def _schedule_expiry(self) -> None:
        self._clear_expiry()
        timestamp = timestamp_seconds(self._status.get("last_vehicle_timestamp"))
        if timestamp is not None and is_fresh(timestamp):
            self._cancel_expiry = async_call_later(
                self.hass,
                max(0, timestamp + MAX_STATUS_AGE - time.time()) + 0.01,
                self._expire,
            )

    @callback
    def _expire(self, _now: Any) -> None:
        self._cancel_expiry = None
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._schedule_expiry()
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool | None:
        status = self._status
        if not is_fresh(status.get("last_vehicle_timestamp")):
            return None
        value = status.get(self.entity_description.key)
        return value if isinstance(value, bool) else None
