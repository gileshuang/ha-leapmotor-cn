"""kerniger CN 0.8.0b4 传感器移植 —— 纯逻辑层(不 import HA, 便于离线单测)。

参照实现(逐项对照, 勿凭记忆改):
    kerniger/leapmotor-ha @ origin/feat/eu-cn-0.8.0b1 (0.8.0b4)
      custom_components/leapmotor/cn/cn_api.py     SIGNAL_NAMES / CHARGE_STATES / 字段组装
      custom_components/leapmotor/cn/freshness.py  陈旧判定
      custom_components/leapmotor/cn/sensor.py     numeric_value 的区间表

移植约定(2026-11-30 与用户确认):
  * 只搬解析/门禁/钳制/码表, **不搬**登录与 HTTP; 认证复用本集成现有会话;
  * 实体名称沿用 kerniger 英文原文, 不翻译; 本集成原有实体零改动;
  * 与 0.8.0b4 逐项一致 —— **包括** 1149=5 解不出状态(实体 unknown)这一既有行为:
    CN 真车上 5 = 非连接, 但 0.8.0b4 的码表没有 5, 保真移植不去补。
"""

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

# ── 信号号 → 具名(照抄参照实现的 cn_api.SIGNAL_NAMES) ──────────────
# 只收 CN 侧确认过的 29 条; 未收录的原始信号在 cn_raw_signal_names 里保留数字串,
# 供门禁判断"这个信号本轮到底有没有回来"。
SIGNAL_NAMES: dict[str, str] = {
    "1204": "soc",
    "100003": "preciseSoc",
    "2188": "liveRemainingRange",
    "3257": "electricRangeStandard",
    "1318": "totalMileage",
    "1319": "speed",
    "1349": "interiorTemp",
    "1177": "batteryVoltage",
    "1178": "batteryCurrent",
    "1182": "minBatteryTemp",
    "1200": "chargeRemainTime",
    "1149": "chargeState",
    "1298": "driverDoorLockStatus",
    "3260": "expectedMileage",
    "1277": "lbcmDriverDoorStatus",
    "1278": "rbcmDriverDoorStatus",
    "1279": "lbcmLeftRearDoorStatus",
    "1280": "rbcmRightRearDoorStatus",
    "2183": "acSetting",
    "3636": "sentryMode",
    "1480": "parkingBrakeState",
    "47": "acInputSlowCharge",
    "1197": "dcInputFastCharge",
    "3736": "chargeCompleted",
    "48": "healthyChargeEnabled",
    "2646": "leftFrontTirePressure",
    "2653": "rightFrontTirePressure",
    "2660": "leftRearTirePressure",
    "2667": "rightRearTirePressure",
}

# ── chargeState 码表(照抄 cn_api.CHARGE_STATES) ────────────────────
# 刻意不含 5: 见模块说明"保真"条款。
CHARGE_STATES: dict[int, str] = {
    0: "unplugged",
    1: "charging",
    2: "completed",
    3: "fault",
    4: "scheduled_waiting",
    6: "paused",
}

# ── 陈旧判定(freshness.py) ─────────────────────────────────────────
MAX_STATUS_AGE = 15 * 60
MAX_FUTURE_SKEW = 60

# ── 数值区间(cn/sensor.py 的 numeric_value) ───────────────────────
NUMERIC_LIMITS: dict[str, tuple[float, float]] = {
    "battery_percent": (0, 100),
    "precise_battery_percent": (0, 100),
    "remaining_range_km": (0, 3000),
    "standard_range_km": (0, 3000),
    "odometer_km": (0, 10_000_000),
    "speed_kmh": (0, 500),
    "interior_temp_c": (-80, 100),
    "battery_voltage_v": (0, 1500),
    "battery_current_a": (-2000, 2000),
    "minimum_battery_temp_c": (-80, 150),
    "remaining_charge_time_min": (0, 10_080),
    "climate_set_temp_left_c": (10, 40),
    # B05 样本在 242~247 kPa; 低于 50 一律不发布(单位歧义)。
    "left_front_tire_pressure_kpa": (50, 1000),
    "right_front_tire_pressure_kpa": (50, 1000),
    "left_rear_tire_pressure_kpa": (50, 1000),
    "right_rear_tire_pressure_kpa": (50, 1000),
}


def timestamp_seconds(value: Any) -> float | None:
    """把毫秒/秒/ISO 时间统一成秒; 无法解释的值回 None(freshness.py 原样)。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                return None
            number = parsed.timestamp()
        except (ValueError, OverflowError, TypeError):
            return None
    if not math.isfinite(number) or number <= 0:
        return None
    return number / 1000 if number >= 1e12 else number


def is_fresh(value: Any, now: float | None = None) -> bool:
    """云时间戳是否仍在 MAX_STATUS_AGE 内(允许 MAX_FUTURE_SKEW 的未来偏差)。"""
    timestamp = timestamp_seconds(value)
    if timestamp is None:
        return False
    age = (time.time() if now is None else now) - timestamp
    return -MAX_FUTURE_SKEW <= age <= MAX_STATUS_AGE


def numeric_value(key: str, value: Any) -> float | None:
    """按 key 的区间钳制数值; bool / 非数 / 越界一律 None(照抄参照实现)。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    limits = NUMERIC_LIMITS.get(key)
    if limits is None:
        return number if math.isfinite(number) else None
    lower, upper = limits
    return number if math.isfinite(number) and lower <= number <= upper else None


def explicit_bool(value: Any) -> bool | None:
    """只认 bool / 0,1 / "0","1","true","false"; 其余 None(不做真值判断)。"""
    if isinstance(value, bool):
        return value
    if type(value) in (int, float):
        return {0: False, 1: True}.get(value)
    if isinstance(value, str):
        return {"0": False, "false": False, "1": True, "true": True}.get(value.strip().lower())
    return None


def charge_state(value: Any) -> str | None:
    """chargeState → 具名状态; 未收录的值(含 5)回 None(保真)。"""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    if isinstance(value, str):
        return {str(code): state for code, state in CHARGE_STATES.items()}.get(value.strip())
    return CHARGE_STATES.get(value)


def charge_completed(value: Any) -> bool | None:
    state = charge_state(value)
    return None if state is None else state == "completed"


def range_signal(car_type: Any) -> str:
    """续航天赋的具名信号: T03 用 expectedMileage, 其余用 liveRemainingRange。"""
    return "expectedMileage" if "T03" in str(car_type or "").upper() else "liveRemainingRange"


def build_cn_view(vehicle: dict[str, Any] | None,
                  raw: dict[str, Any] | None,
                  collect_time: Any = None) -> dict[str, Any]:
    """把一帧 CN 车况(raw signalMap)组装成参照实现的数据形状。

    返回结构与 0.8.0b4 `cn_api.CNReadOnlyApiClient.get_vehicle_status()` 对齐:
    `{vehicle, status, charging, diagnostics, location, cn_raw_signal_names, ...}`,
    实体层只读这里, 不再碰原始帧。
    """
    vehicle = dict(vehicle or {})
    raw = dict(raw or {})
    # 未收录的信号保留数字串, 这样 cn_raw_signal_names 能如实反映"本轮返回了什么"。
    named = {SIGNAL_NAMES.get(str(key), str(key)): value for key, value in raw.items()}
    car_type = str(vehicle.get("car_type") or "")
    charge_raw = named.get("chargeState")

    return {
        "vehicle": {
            "vin": str(vehicle.get("vin") or ""),
            "car_type": car_type,
            "nickname": vehicle.get("nickname"),
            "is_shared": bool(vehicle.get("is_shared")),
        },
        "status": {
            "battery_percent": named.get("soc"),
            "precise_battery_percent": named.get("preciseSoc"),
            "remaining_range_km": named.get(range_signal(car_type)),
            "standard_range_km": named.get("electricRangeStandard"),
            "odometer_km": named.get("totalMileage"),
            "speed_kmh": named.get("speed"),
            "interior_temp_c": named.get("interiorTemp"),
            "battery_voltage_v": named.get("batteryVoltage"),
            "battery_current_a": named.get("batteryCurrent"),
            "minimum_battery_temp_c": named.get("minBatteryTemp"),
            "remaining_charge_time_min": named.get("chargeRemainTime"),
            "climate_set_temp_left_c": named.get("acSetting"),
            "charge_state": charge_state(charge_raw),
            "sentry_enabled": explicit_bool(named.get("sentryMode")),
            "driver_door_open": explicit_bool(named.get("lbcmDriverDoorStatus")),
            "passenger_door_open": explicit_bool(named.get("rbcmDriverDoorStatus")),
            "left_rear_door_open": explicit_bool(named.get("lbcmLeftRearDoorStatus")),
            "right_rear_door_open": explicit_bool(named.get("rbcmRightRearDoorStatus")),
            "left_front_tire_pressure_kpa": named.get("leftFrontTirePressure"),
            "right_front_tire_pressure_kpa": named.get("rightFrontTirePressure"),
            "left_rear_tire_pressure_kpa": named.get("leftRearTirePressure"),
            "right_rear_tire_pressure_kpa": named.get("rightRearTirePressure"),
            "raw_charge_status_code": charge_raw,
            "last_vehicle_timestamp": collect_time,
        },
        # AC/DC 输入是"连接标志", 不能当作"正在充电"; 完成态只认 chargeState=2。
        "charging": {
            "ac_input": explicit_bool(named.get("acInputSlowCharge")),
            "dc_input": explicit_bool(named.get("dcInputFastCharge")),
            "charge_completed": charge_completed(charge_raw),
        },
        # 参照实现里这两段为空(CN 版未实现), 保持同形状便于将来扩展。
        "diagnostics": {},
        "location": {},
        "cn_raw_signal_names": sorted(named),
        "raw_updated_at": time.time(),
    }
