"""kerniger CN 0.8.0b4 移植的纯逻辑层测试(cn_port.py, 不依赖 Home Assistant)。

对照基准: kerniger/leapmotor-ha @ origin/feat/eu-cn-0.8.0b1 的
cn/cn_api.py、cn/freshness.py、cn/sensor.py(numeric_value)。
"""

from __future__ import annotations

import datetime
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "leapmotor_cn"
sys.path.insert(0, str(PKG))

import cn_port  # noqa: E402


# ── build_cn_view ──────────────────────────────────────────────────
def test_build_view_maps_known_signals():
    raw = {
        "1204": 73, "100003": 72.6, "2188": 301, "3257": 500,
        "1318": 9598, "1319": 42, "1349": 21.5, "1177": 400,
        "1178": -2.5, "1182": 5, "1200": 0, "2183": 24,
        "3636": 1, "47": 0, "1197": 1, "1149": 1,
        "1277": 0, "1278": 1, "1279": 0, "1280": 0,
        "2646": 250, "2653": 251, "2660": 249, "2667": 252,
    }
    view = cn_port.build_cn_view(
        {"vin": "TESTVIN", "car_type": "C10", "nickname": "测试", "is_shared": False},
        raw, 1_700_000_000_000,
    )
    status = view["status"]
    assert status["battery_percent"] == 73                 # 原样, 不在这里做浮点转换
    assert status["precise_battery_percent"] == 72.6
    assert status["remaining_range_km"] == 301             # 非 T03 用 liveRemainingRange
    assert status["standard_range_km"] == 500
    assert status["odometer_km"] == 9598
    assert status["speed_kmh"] == 42
    assert status["interior_temp_c"] == 21.5
    assert status["battery_voltage_v"] == 400
    assert status["battery_current_a"] == -2.5
    assert status["minimum_battery_temp_c"] == 5
    assert status["remaining_charge_time_min"] == 0
    assert status["climate_set_temp_left_c"] == 24
    assert status["left_front_tire_pressure_kpa"] == 250
    assert status["charge_state"] == "charging"
    assert status["sentry_enabled"] is True
    assert status["driver_door_open"] is False
    assert status["passenger_door_open"] is True
    assert status["raw_charge_status_code"] == 1
    assert status["last_vehicle_timestamp"] == 1_700_000_000_000
    assert view["vehicle"]["vin"] == "TESTVIN"
    assert view["vehicle"]["car_type"] == "C10"
    assert view["charging"] == {
        "ac_input": False, "dc_input": True, "charge_completed": False,
    }
    assert view["diagnostics"] == {} and view["location"] == {}


def test_build_view_keeps_unmapped_signal_as_numeric_name():
    """未收录的信号保留数字串 —— 门禁靠它判断"本轮到底返回了什么"。"""
    view = cn_port.build_cn_view({}, {"1400": 1, "1204": 50}, 0)
    assert "soc" in view["cn_raw_signal_names"]
    assert "1400" in view["cn_raw_signal_names"]
    assert view["cn_raw_signal_names"] == sorted(view["cn_raw_signal_names"])


def test_build_view_range_uses_expected_mileage_on_t03():
    raw = {"2188": 111, "3260": 222}
    t03 = cn_port.build_cn_view({"car_type": "T03"}, raw, 0)
    other = cn_port.build_cn_view({"car_type": "C10"}, raw, 0)
    assert t03["status"]["remaining_range_km"] == 222
    assert other["status"]["remaining_range_km"] == 111
    assert cn_port.range_signal("t03") == "expectedMileage"
    assert cn_port.range_signal(None) == "liveRemainingRange"


def test_build_view_tolerates_empty_input():
    view = cn_port.build_cn_view(None, None, None)
    assert view["status"]["battery_percent"] is None
    assert view["status"]["charge_state"] is None
    assert view["charging"]["ac_input"] is None
    assert view["cn_raw_signal_names"] == []


# ── chargeState 码表(保真: 5 解不出来) ────────────────────────────
@pytest.mark.parametrize("value,expected", [
    (0, "unplugged"), (1, "charging"), (2, "completed"),
    (3, "fault"), (4, "scheduled_waiting"), (6, "paused"),
])
def test_charge_state_known_codes(value, expected):
    assert cn_port.charge_state(value) == expected
    assert cn_port.charge_state(str(value)) == expected


@pytest.mark.parametrize("value", [5, "5", 7, 9, None, True, "", "unknown", 1.5])
def test_charge_state_unknown_codes_stay_unknown(value):
    """5 = 非连接(CN 真车常见), 但 0.8.0b4 没收录 —— 保真移植保持 unknown。"""
    assert cn_port.charge_state(value) is None


def test_charge_completed_only_for_code_two():
    assert cn_port.charge_completed(2) is True
    assert cn_port.charge_completed("2") is True
    for value in (0, 1, 3, 4, 5, 6, None):
        assert cn_port.charge_completed(value) is not True


# ── explicit_bool ─────────────────────────────────────────────────
@pytest.mark.parametrize("value,expected", [
    (True, True), (False, False), (1, True), (0, False), (1.0, True),
    ("1", True), ("0", False), ("true", True), ("false", False),
    (" TRUE ", True),
])
def test_explicit_bool_accepts_only_explicit_values(value, expected):
    assert cn_port.explicit_bool(value) is expected


@pytest.mark.parametrize("value", [2, -1, 0.5, "yes", "on", "", None, [1]])
def test_explicit_bool_rejects_everything_else(value):
    """参照实现不做真值判断: 非显式 0/1 一律 None。"""
    assert cn_port.explicit_bool(value) is None


# ── numeric_value 区间钳制 ────────────────────────────────────────
@pytest.mark.parametrize("key,value,expected", [
    ("battery_percent", 0, 0.0), ("battery_percent", 100, 100.0),
    ("battery_percent", -1, None), ("battery_percent", 101, None),
    ("precise_battery_percent", 72.6, 72.6),
    ("remaining_range_km", 3000, 3000.0), ("remaining_range_km", 3001, None),
    ("speed_kmh", 500, 500.0), ("speed_kmh", 501, None),
    ("battery_current_a", -2000, -2000.0), ("battery_current_a", -2001, None),
    ("battery_current_a", 2000, 2000.0),
    ("climate_set_temp_left_c", 10, 10.0), ("climate_set_temp_left_c", 9.9, None),
    ("left_front_tire_pressure_kpa", 50, 50.0),
    ("left_front_tire_pressure_kpa", 49, None),
    ("left_front_tire_pressure_kpa", 1000, 1000.0),
    ("left_front_tire_pressure_kpa", 1001, None),
])
def test_numeric_value_clamps_per_key(key, value, expected):
    assert cn_port.numeric_value(key, value) == expected


@pytest.mark.parametrize("value", [True, False, None, "abc", "", [], math.nan, math.inf])
def test_numeric_value_rejects_non_numbers(value):
    assert cn_port.numeric_value("battery_percent", value) is None


def test_numeric_value_without_limit_just_converts():
    assert cn_port.numeric_value("unknown_key", "12.5") == 12.5
    assert cn_port.numeric_value("unknown_key", math.inf) is None


# ── freshness(15 分钟 / 未来 60 秒容差) ───────────────────────────
def test_is_fresh_boundaries():
    now = 1_700_000_000.0
    assert cn_port.is_fresh(now, now) is True
    assert cn_port.is_fresh(now - cn_port.MAX_STATUS_AGE, now) is True
    assert cn_port.is_fresh(now - cn_port.MAX_STATUS_AGE - 1, now) is False
    assert cn_port.is_fresh(now + cn_port.MAX_FUTURE_SKEW, now) is True
    assert cn_port.is_fresh(now + cn_port.MAX_FUTURE_SKEW + 1, now) is False


@pytest.mark.parametrize("value", [None, 0, -1, "", "abc", True])
def test_is_fresh_rejects_unusable_timestamps(value):
    assert cn_port.is_fresh(value) is False


def test_timestamp_seconds_accepts_ms_and_iso():
    assert cn_port.timestamp_seconds(1_700_000_000_000) == pytest.approx(1_700_000_000.0)
    assert cn_port.timestamp_seconds(1_700_000_000) == pytest.approx(1_700_000_000.0)
    assert cn_port.timestamp_seconds("2026-11-30T00:00:00+00:00") == pytest.approx(
        datetime.datetime.fromisoformat("2026-11-30T00:00:00+00:00").timestamp())
    # 无时区的 ISO 一律不认(避免把本地时间当 UTC)
    assert cn_port.timestamp_seconds("2026-11-30T00:00:00") is None


# ── 信号名表与参照实现一致 ────────────────────────────────────────
def test_signal_names_cover_reference_set():
    assert len(cn_port.SIGNAL_NAMES) == 29
    for sid, name in {
        "1204": "soc", "100003": "preciseSoc", "2188": "liveRemainingRange",
        "3257": "electricRangeStandard", "1318": "totalMileage", "1319": "speed",
        "1349": "interiorTemp", "1177": "batteryVoltage", "1178": "batteryCurrent",
        "1182": "minBatteryTemp", "1200": "chargeRemainTime", "1149": "chargeState",
        "1298": "driverDoorLockStatus", "3260": "expectedMileage",
        "1277": "lbcmDriverDoorStatus", "1278": "rbcmDriverDoorStatus",
        "1279": "lbcmLeftRearDoorStatus", "1280": "rbcmRightRearDoorStatus",
        "2183": "acSetting", "3636": "sentryMode", "1480": "parkingBrakeState",
        "47": "acInputSlowCharge", "1197": "dcInputFastCharge",
        "3736": "chargeCompleted", "48": "healthyChargeEnabled",
        "2646": "leftFrontTirePressure", "2653": "rightFrontTirePressure",
        "2660": "leftRearTirePressure", "2667": "rightRearTirePressure",
    }.items():
        assert cn_port.SIGNAL_NAMES[sid] == name
