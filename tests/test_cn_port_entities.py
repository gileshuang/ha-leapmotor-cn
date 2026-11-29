"""实体清单守卫: 确保 kerniger CN 0.8.0b4 移植的 25 个实体一个不多一个不少。

只做 AST 解析(不 import Home Assistant), 对照基准是参照实现的:
  cn/sensor.py        DESCRIPTIONS(16) + TEXT_DESCRIPTIONS(1)
  cn/binary_sensor.py SENTRY_DESCRIPTION(1) + CHARGING_DESCRIPTIONS(3)
                      + DOOR_DESCRIPTIONS(4)
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "leapmotor_cn"

EXPECTED_SENSORS = {
    "battery_percent": ("Battery", "%"),
    "remaining_range_km": ("Remaining range", "km"),
    "odometer_km": ("Odometer", "km"),
    "interior_temp_c": ("Interior temperature", "°C"),
    "precise_battery_percent": ("Precise battery", "%"),
    "standard_range_km": ("Standard range", "km"),
    "speed_kmh": ("Speed", "km/h"),
    "battery_voltage_v": ("Battery voltage", "V"),
    "battery_current_a": ("Battery current", "A"),
    "minimum_battery_temp_c": ("Minimum battery temperature", "°C"),
    "remaining_charge_time_min": ("Remaining charge time", "min"),
    "climate_set_temp_left_c": ("Climate set temperature", "°C"),
    "left_front_tire_pressure_kpa": ("Left front tire pressure", "kPa"),
    "right_front_tire_pressure_kpa": ("Right front tire pressure", "kPa"),
    "left_rear_tire_pressure_kpa": ("Left rear tire pressure", "kPa"),
    "right_rear_tire_pressure_kpa": ("Right rear tire pressure", "kPa"),
}
EXPECTED_TEXT = {"charge_state": "Charge state"}
EXPECTED_BINARY = {
    "sentry_enabled": "Sentry mode",
    "ac_input": "AC charging input",
    "dc_input": "DC charging input",
    "charge_completed": "Charge completed",
    "driver_door_open": "Driver door",
    "passenger_door_open": "Passenger door",
    "left_rear_door_open": "Left rear door",
    "right_rear_door_open": "Right rear door",
}


def _module_assignments(path: pathlib.Path) -> dict[str, ast.expr]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found[node.target.id] = node.value
    return found


def _descriptions(node: ast.expr | None) -> list[ast.Call]:
    if node is None:
        return []
    if isinstance(node, (ast.Tuple, ast.List)):
        return [element for element in node.elts if isinstance(element, ast.Call)]
    return [node] if isinstance(node, ast.Call) else []


def _keyword(call: ast.Call, name: str):
    for keyword in call.keywords:
        if keyword.arg == name:
            try:
                return ast.literal_eval(keyword.value)
            except (ValueError, SyntaxError):
                return None
    return None


UNIT_ALIASES = {
    "PERCENTAGE": "%",
    "UnitOfLength.KILOMETERS": "km",
    "UnitOfTemperature.CELSIUS": "°C",
    "UnitOfElectricPotential.VOLT": "V",
    "UnitOfElectricCurrent.AMPERE": "A",
    "UnitOfTime.MINUTES": "min",
    "UnitOfPressure.KPA": "kPa",
}


def _unit(call: ast.Call) -> str | None:
    """单位在源码里是 HA 常量(如 UnitOfLength.KILOMETERS) 或字面量("km/h")。"""
    for keyword in call.keywords:
        if keyword.arg != "native_unit_of_measurement":
            continue
        try:
            return ast.literal_eval(keyword.value)
        except (ValueError, SyntaxError):
            return UNIT_ALIASES.get(ast.unparse(keyword.value))
    return None


def _collect(assignments: dict[str, ast.expr], names: tuple[str, ...]) -> dict[str, tuple[str, str | None]]:
    result: dict[str, tuple[str, str | None]] = {}
    for name in names:
        for call in _descriptions(assignments.get(name)):
            key = _keyword(call, "key")
            if isinstance(key, str):
                result[key] = (_keyword(call, "name"), _unit(call))
    return result


def test_sensor_inventory_matches_reference():
    assignments = _module_assignments(PKG / "sensor.py")
    sensors = _collect(assignments, ("PORT_SENSOR_DESCRIPTIONS",))
    assert set(sensors) == set(EXPECTED_SENSORS), "数值传感器清单与 0.8.0b4 不一致"
    for key, (name, unit) in EXPECTED_SENSORS.items():
        assert sensors[key][0] == name, f"{key} 的英文名被改动"
        assert sensors[key][1] == unit, f"{key} 的单位被改动"

    text = _collect(assignments, ("PORT_TEXT_DESCRIPTION",))
    assert text == {key: (name, None) for key, name in EXPECTED_TEXT.items()}


def test_binary_sensor_inventory_matches_reference():
    assignments = _module_assignments(PKG / "binary_sensor.py")
    binaries = _collect(
        assignments,
        ("PORT_SENTRY", "PORT_CHARGING_DESCRIPTIONS", "PORT_DOOR_DESCRIPTIONS"),
    )
    assert set(binaries) == set(EXPECTED_BINARY), "二进制传感器清单与 0.8.0b4 不一致"
    for key, name in EXPECTED_BINARY.items():
        assert binaries[key][0] == name, f"{key} 的英文名被改动"


def test_every_ported_entity_declares_a_source_signal():
    """门禁表必须覆盖每个实体, 否则该实体会因为"找不到来源"而永不创建。"""
    sensor_assignments = _module_assignments(PKG / "sensor.py")
    binary_assignments = _module_assignments(PKG / "binary_sensor.py")
    sensor_sources = _literal_dict(sensor_assignments.get("PORT_SOURCE_SIGNALS"))
    binary_sources = _literal_dict(binary_assignments.get("PORT_SOURCE_SIGNALS"))

    assert set(sensor_sources) == set(EXPECTED_SENSORS) | set(EXPECTED_TEXT)
    # 哨兵不走门禁表: 参照实现按 "sentryMode 出现在响应里 或 车型为 B05" 特判。
    assert set(binary_sources) == set(EXPECTED_BINARY) - {"sentry_enabled"}
    assert '"sentryMode"' in (PKG / "binary_sensor.py").read_text(encoding="utf-8")
    # 同一实体在两边不得指向不同信号
    assert not (set(sensor_sources) & set(binary_sources))


def _literal_dict(node: ast.expr | None) -> dict[str, str]:
    assert isinstance(node, ast.Dict), "门禁表应为字面量 dict"
    result: dict[str, str] = {}
    for key, value in zip(node.keys, node.values):
        result[ast.literal_eval(key)] = ast.literal_eval(value)
    return result


def test_unique_id_structure_is_stable():
    """unique_id 必须是 leapmotor_cn_{entry}_{vin}_{key}, 与原有实体不冲突。"""
    source = (PKG / "entity.py").read_text(encoding="utf-8")
    assert 'f"{DOMAIN}_{coordinator.entry.entry_id}_{coordinator.vin}_{description.key}"' in source
    assert "_attr_translation_key = None" in source
