"""带 Home Assistant 桩的导入与发现行为测试(本机无 HA, 只能用桩)。

覆盖两件只有"真 import"才能发现的问题:
  1. 模块导入 / 多继承 MRO / 描述对象构造(SensorEntityDescription 等);
  2. `setup_port_discovery` 的门禁行为: 只建来源信号存在的实体、晚到信号补建、不重复建。
"""

from __future__ import annotations

import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "leapmotor_cn"
PKG_NAME = "custom_components.leapmotor_cn"


# ── Home Assistant 桩 ─────────────────────────────────────────────
class _Description:
    """EntityDescription 的最小替身: 只保存传进来的字段。"""

    # EntityDescription 是 dataclass, 没传的字段也有默认值(None); 桩同样要有,
    # 否则 `description.device_class` 这类正常读取会 AttributeError。
    key = None
    name = None
    device_class = None
    native_unit_of_measurement = None
    state_class = None
    entity_category = None

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def __repr__(self):
        return f"<Description {getattr(self, 'key', '?')}>"


class _Entity:
    _attr_has_entity_name = False

    def __init__(self, *args, **kwargs):
        pass

    def __class_getitem__(cls, item):      # 支持 CoordinatorEntity[T] 这类泛型标注
        return cls


class _CoordinatorEntity(_Entity):
    def __init__(self, coordinator):
        super().__init__()
        self.coordinator = coordinator


def _install_stubs() -> None:
    ha = types.ModuleType("homeassistant")
    components = types.ModuleType("homeassistant.components")
    helpers = types.ModuleType("homeassistant.helpers")
    const = types.ModuleType("homeassistant.const")
    core = types.ModuleType("homeassistant.core")
    config_entries = types.ModuleType("homeassistant.config_entries")

    sensor = types.ModuleType("homeassistant.components.sensor")
    sensor.SensorEntity = _Entity
    sensor.SensorEntityDescription = _Description

    class _SensorDeviceClass:
        BATTERY = "battery"
        DISTANCE = "distance"
        TEMPERATURE = "temperature"
        SPEED = "speed"
        VOLTAGE = "voltage"
        CURRENT = "current"
        DURATION = "duration"
        PRESSURE = "pressure"
        TIMESTAMP = "timestamp"
        ENUM = "enum"

    class _SensorStateClass:
        MEASUREMENT = "measurement"
        TOTAL_INCREASING = "total_increasing"

    sensor.SensorDeviceClass = _SensorDeviceClass
    sensor.SensorStateClass = _SensorStateClass

    binary_sensor = types.ModuleType("homeassistant.components.binary_sensor")
    binary_sensor.BinarySensorEntity = _Entity
    binary_sensor.BinarySensorEntityDescription = _Description

    class _BinarySensorDeviceClass:
        PLUG = "plug"
        DOOR = "door"

    binary_sensor.BinarySensorDeviceClass = _BinarySensorDeviceClass

    for name, value in {
        "PERCENTAGE": "%",
        "EntityCategory": type("EntityCategory", (), {"DIAGNOSTIC": "diagnostic"}),
        "UnitOfElectricCurrent": type("U", (), {"AMPERE": "A"}),
        "UnitOfElectricPotential": type("U", (), {"VOLT": "V"}),
        "UnitOfLength": type("U", (), {"KILOMETERS": "km"}),
        "UnitOfPressure": type("U", (), {"KPA": "kPa", "BAR": "bar"}),
        "UnitOfTemperature": type("U", (), {"CELSIUS": "°C"}),
        "UnitOfTime": type("U", (), {"MINUTES": "min"}),
    }.items():
        setattr(const, name, value)

    core.HomeAssistant = type("HomeAssistant", (), {})
    core.callback = lambda func: func
    config_entries.ConfigEntry = type("ConfigEntry", (), {})
    config_entries.ConfigFlow = type("ConfigFlow", (), {})

    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object
    device_registry = types.ModuleType("homeassistant.helpers.device_registry")
    device_registry.DeviceInfo = _Description
    update_coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")
    update_coordinator.CoordinatorEntity = _CoordinatorEntity
    event = types.ModuleType("homeassistant.helpers.event")

    cancelled: list[str] = []

    def async_call_later(hass, delay, action):
        handle = f"timer-{len(cancelled)}"
        cancelled.append(handle)

        def _cancel() -> None:
            return None

        return _cancel

    event.async_call_later = async_call_later

    ha.components = components
    ha.helpers = helpers
    ha.const = const
    ha.core = core
    ha.config_entries = config_entries
    components.sensor = sensor
    components.binary_sensor = binary_sensor
    helpers.entity_platform = entity_platform
    helpers.device_registry = device_registry
    helpers.update_coordinator = update_coordinator
    helpers.event = event

    for name, module in {
        "homeassistant": ha,
        "homeassistant.components": components,
        "homeassistant.components.sensor": sensor,
        "homeassistant.components.binary_sensor": binary_sensor,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.entity_platform": entity_platform,
        "homeassistant.helpers.device_registry": device_registry,
        "homeassistant.helpers.update_coordinator": update_coordinator,
        "homeassistant.helpers.event": event,
        "homeassistant.const": const,
        "homeassistant.core": core,
        "homeassistant.config_entries": config_entries,
    }.items():
        sys.modules[name] = module


def _install_package() -> types.ModuleType:
    """把 custom_components/leapmotor_cn 挂成包, 并替换重量级的 coordinator。"""
    for name in list(sys.modules):
        if name == PKG_NAME or name.startswith(PKG_NAME + "."):
            del sys.modules[name]
    parent = types.ModuleType("custom_components")
    parent.__path__ = [str(PKG_DIR.parent)]
    sys.modules["custom_components"] = parent
    package = types.ModuleType(PKG_NAME)
    package.__path__ = [str(PKG_DIR)]
    sys.modules[PKG_NAME] = package

    coordinator = types.ModuleType(PKG_NAME + ".coordinator")
    coordinator.LeapmotorCoordinator = type("LeapmotorCoordinator", (), {})
    coordinator.token_expiry = lambda token: 0
    sys.modules[PKG_NAME + ".coordinator"] = coordinator
    return package


@pytest.fixture()
def port_modules():
    _install_stubs()
    _install_package()
    import importlib

    entity = importlib.import_module(PKG_NAME + ".entity")
    sensor = importlib.import_module(PKG_NAME + ".sensor")
    binary = importlib.import_module(PKG_NAME + ".binary_sensor")
    yield types.SimpleNamespace(entity=entity, sensor=sensor, binary=binary)
    for name in list(sys.modules):
        if name == PKG_NAME or name.startswith(PKG_NAME + ".") or name.startswith("homeassistant"):
            sys.modules.pop(name, None)
    sys.modules.pop("custom_components", None)


class _Entry:
    entry_id = "entry1"

    def __init__(self):
        self.unload_callbacks = []

    def async_on_unload(self, callback):
        self.unload_callbacks.append(callback)


class _Vehicle:
    car_type = "C10"


class _Coordinator:
    vin = "VIN123"

    def __init__(self, view):
        self.entry = _Entry()
        self.vehicle = _Vehicle()
        self.data = {"cn_port": view}
        self.listeners = []

    def async_add_listener(self, callback):
        self.listeners.append(callback)

        def _remove() -> None:
            return None

        return _remove

    def push(self, view):
        self.data = {"cn_port": view}
        for listener in list(self.listeners):
            listener()


def _view(names, **status):
    return {"cn_raw_signal_names": list(names), "status": status, "charging": {}, "vehicle": {}}


def test_modules_import_and_classes_build(port_modules):
    sensor = port_modules.sensor
    binary = port_modules.binary

    assert len(sensor.PORT_SENSOR_DESCRIPTIONS) == 16
    assert sensor.PORT_TEXT_DESCRIPTION.key == "charge_state"
    assert len(binary.PORT_CHARGING_DESCRIPTIONS) == 3
    assert len(binary.PORT_DOOR_DESCRIPTIONS) == 4
    assert binary.PORT_SENTRY.key == "sentry_enabled"

    # 多继承 MRO 必须在 import 时就成立(真机环境才会暴露的问题)
    coordinator = _Coordinator(_view([]))
    door = binary.LeapmotorPortDoor(coordinator, binary.PORT_DOOR_DESCRIPTIONS[0])
    assert door.entity_description.key == "driver_door_open"
    assert door._attr_name == "Driver door"
    assert door._attr_unique_id == "leapmotor_cn_entry1_VIN123_driver_door_open"
    assert door._attr_translation_key is None


def test_discovery_only_creates_entities_with_returned_signals(port_modules):
    entity, sensor = port_modules.entity, port_modules.sensor
    coordinator = _Coordinator(_view(["soc", "totalMileage"], battery_percent=80, odometer_km=1000))
    created = []
    entity.setup_port_discovery(
        coordinator.entry, coordinator, created.extend,
        sensor._port_supported_sensors, sensor._port_factory(coordinator),
    )
    assert [item.entity_description.key for item in created] == ["battery_percent", "odometer_km"]
    assert coordinator.entry.unload_callbacks, "必须注册卸载回调"
    assert created[0].native_value == 80
    assert created[1].native_value == 1000


def test_late_signals_add_entities_without_duplicates(port_modules):
    entity, sensor = port_modules.entity, port_modules.sensor
    coordinator = _Coordinator(_view(["soc"], battery_percent=80))
    created = []
    entity.setup_port_discovery(
        coordinator.entry, coordinator, created.extend,
        sensor._port_supported_sensors, sensor._port_factory(coordinator),
    )
    assert len(created) == 1

    # 第二轮多了车速与本轮已存在的电量 → 只补车速, 电量不重复
    coordinator.push(_view(["soc", "speed"], battery_percent=81, speed_kmh=42))
    assert [item.entity_description.key for item in created] == ["battery_percent", "speed_kmh"]
    assert created[1].native_value == 42

    # 第三轮信号消失 → 不再新建, 已有实体保留(不孤儿化)
    coordinator.push(_view([], ))
    assert len(created) == 2


def test_out_of_range_value_is_unknown_not_a_bad_state(port_modules):
    entity, sensor = port_modules.entity, port_modules.sensor
    coordinator = _Coordinator(_view(["soc"], battery_percent=101))
    created = []
    entity.setup_port_discovery(
        coordinator.entry, coordinator, created.extend,
        sensor._port_supported_sensors, sensor._port_factory(coordinator),
    )
    assert created[0].native_value is None


def test_binary_discovery_gating(port_modules):
    entity, binary = port_modules.entity, port_modules.binary
    coordinator = _Coordinator({
        "cn_raw_signal_names": ["chargeState", "lbcmDriverDoorStatus"],
        "status": {"last_vehicle_timestamp": None},
        "charging": {"charge_completed": True},
        "vehicle": {"car_type": "C10"},
    })
    created = []
    entity.setup_port_discovery(
        coordinator.entry, coordinator, created.extend,
        binary._port_supported, binary._port_factory(coordinator),
    )
    keys = {item.entity_description.key for item in created}
    assert keys == {"charge_completed", "driver_door_open"}
    completed = next(i for i in created if i.entity_description.key == "charge_completed")
    assert completed.is_on is True
    # 时间戳缺失 → 车门不确定(不能因为"没数据"就报关着)
    door = next(i for i in created if i.entity_description.key == "driver_door_open")
    assert door.is_on is None


def test_t03_range_source_is_expected_mileage(port_modules):
    entity, sensor = port_modules.entity, port_modules.sensor
    coordinator = _Coordinator({
        "cn_raw_signal_names": ["expectedMileage"],
        "status": {"remaining_range_km": 222},
        "charging": {},
        "vehicle": {"car_type": "T03"},
    })
    created = []
    entity.setup_port_discovery(
        coordinator.entry, coordinator, created.extend,
        sensor._port_supported_sensors, sensor._port_factory(coordinator),
    )
    assert [item.entity_description.key for item in created] == ["remaining_range_km"]
    assert created[0].native_value == 222
