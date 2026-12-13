"""Tests for the read-only servo settings report. Fake bus only: no serial port is ever touched."""
import io
import json
import re
import tokenize
from pathlib import Path
from types import SimpleNamespace

import pytest

from motion import config as C
from motion import servo_eeprom as SE


def cal():
    return {m: SimpleNamespace(id=i, drive_mode=d, homing_offset=h, range_min=lo, range_max=hi)
            for m, (i, d, h, lo, hi) in SE.FALLBACK_CALIBRATION.items()}


TAUGHT = {"zero_pct": 40.0, "sign": 1, "q_sign": 1, "verified": True}


def _code_only(path):
    """Module source with strings and comments removed (the notes talk about configure() etc.)."""
    toks = tokenize.generate_tokens(io.StringIO(Path(path).read_text()).readline)
    return " ".join(t.string for t in toks if t.type not in (tokenize.STRING, tokenize.COMMENT))


def test_source_has_no_write_or_torque_calls():
    src = _code_only(SE.__file__)
    assert "sync_read" in src and "disconnect" in src  # the stripper kept the code
    bad = re.findall(r"\.\s*(?:sync_)?write\w*\s*\(|enable_torque|disable_torque\s*\(|torque_disabled|"
                     r"configure\w*\s*\(|set_operating_mode|\.\s*calibrate\s*\(|robot\s*\.\s*connect\s*\(", src)
    assert bad == []


def test_fake_bus_has_no_write_methods():
    bus = SE.FakeBus(cal())
    for name in ("write", "sync_write", "enable_torque", "disable_torque", "write_calibration"):
        assert not hasattr(bus, name)


def test_read_bus_connects_without_handshake_and_keeps_torque():
    bus = SE.FakeBus(cal())
    SE.read_bus(bus)
    assert bus.calls[0] == ("connect", {"handshake": False})
    assert bus.calls[-1] == ("disconnect", {"disable_torque": False})
    assert all(c[0] in ("connect", "disconnect", "sync_read") for c in bus.calls)
    assert all(c[1]["normalize"] is False for c in bus.calls if c[0] == "sync_read")
    assert not bus.connected


def test_disconnect_happens_even_if_reads_blow_up():
    class Boom(SE.FakeBus):
        def sync_read(self, *a, **k):
            raise KeyboardInterrupt

    bus = Boom(cal())
    with pytest.raises(KeyboardInterrupt):
        SE.read_bus(bus)
    assert bus.calls[-1] == ("disconnect", {"disable_torque": False})


def test_register_names_exist_in_sts3215_table():
    pytest.importorskip("rustypot")
    for name in ("Max_Torque_Limit", "Torque_Limit", "Protection_Current", "Overload_Torque", "Protection_Time",
                 "Max_Temperature_Limit", "Min_Voltage_Limit", "Max_Voltage_Limit", "Min_Position_Limit",
                 "Max_Position_Limit", "Present_Voltage", "Present_Temperature", "Model_Number"):
        assert SE.available(name), name
    assert not SE.available("No_Such_Register")


def test_missing_register_is_skipped(monkeypatch):
    monkeypatch.setattr(SE, "available", lambda name: name != "Protection_Time")
    rep = SE.build_report(SE.read_bus(SE.FakeBus(cal())), cal(), "test", "test", {}, (-8.0, 8.0))
    assert "Protection_Time" not in rep["motors"]["tilt"]["registers"]
    assert "Protection_Current" in rep["motors"]["tilt"]["registers"]


def test_failing_register_is_reported_not_fatal():
    class Flaky(SE.FakeBus):
        def sync_read(self, data_name, *a, **k):
            if data_name == "Overload_Torque":
                raise RuntimeError("refused")
            return super().sync_read(data_name, *a, **k)

    read = SE.read_bus(Flaky(cal()))
    assert "Overload_Torque" in read["errors"]
    assert read["values"]["elbow_flex"]["Overload_Torque"] is None
    assert read["values"]["elbow_flex"]["Max_Torque_Limit"] == 1000


def test_report_values_and_units():
    rep = SE.build_report(SE.read_bus(SE.FakeBus(cal())), cal(), "test", "test", {}, (-8.0, 8.0))
    assert set(rep["motors"]) == {"shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "tilt"}
    tilt = rep["motors"]["tilt"]
    assert tilt["lerobot_name"] == "gripper" and tilt["id"] == 6
    assert tilt["registers"]["Max_Torque_Limit"] == {"raw": 500, "kind": "eeprom", "value": 50.0, "unit": "%"}
    assert tilt["registers"]["Present_Voltage"]["value"] == 5.0
    assert tilt["registers"]["Min_Position_Limit"]["raw"] == 1994
    json.dumps(rep)  # --json must serialise


def test_untaught_tilt_proposes_nothing_for_motor6():
    vals = SE.read_bus(SE.FakeBus(cal()))["values"]
    p = SE.propose(vals, cal(), {}, (-8.0, 8.0))
    assert p["status"] == "PROPOSED, NOT WRITTEN"
    assert not any(i["motor"] == "tilt" and "Position" in i["register"] for i in p["items"])
    assert any("NOT TAUGHT" in n for n in p["notes"])


def test_taught_tilt_proposes_backstop_outside_software_clamp():
    c = cal()
    vals = SE.read_bus(SE.FakeBus(c))["values"]
    p = SE.propose(vals, c, TAUGHT, (-12.0, 30.0))
    lim = {i["register"]: i["proposed"] for i in p["items"] if i["motor"] == "tilt" and "Position" in i["register"]}
    g = c["gripper"]
    # software limits in ticks; the hardware limits must sit outside them, inside the calibrated range
    soft = sorted(SE.tilt_deg_to_ticks(d, g, TAUGHT) for d in (-12.0, 30.0))
    assert g.range_min <= lim["Min_Position_Limit"] < soft[0]
    assert soft[1] < lim["Max_Position_Limit"] <= g.range_max
    # zero tilt lands on zero_pct of the gripper range
    assert SE.tilt_deg_to_ticks(0, g, TAUGHT) == pytest.approx(g.range_min + 0.40 * (g.range_max - g.range_min))
    # 1 deg of tilt = 4095/360 ticks
    assert SE.tilt_deg_to_ticks(1, g, TAUGHT) - SE.tilt_deg_to_ticks(0, g, TAUGHT) == pytest.approx(SE.TICKS_PER_DEG)
    assert any("calibration" in n and "RealArm.connect()" in n for n in p["notes"])


def test_negative_sign_and_drive_mode_flip_ticks():
    g = cal()["gripper"]
    neg = dict(TAUGHT, sign=-1)
    assert SE.tilt_deg_to_ticks(10, g, neg) < SE.tilt_deg_to_ticks(0, g, neg)
    inv = SimpleNamespace(**{**vars(g), "drive_mode": 1})
    assert SE.tilt_deg_to_ticks(10, inv, TAUGHT) < SE.tilt_deg_to_ticks(0, inv, TAUGHT)


def test_temperature_proposal_only_lowers_load_bearing():
    vals = SE.read_bus(SE.FakeBus(cal(), overrides={"elbow_flex": {"Max_Temperature_Limit": 55}}))["values"]
    p = SE.propose(vals, cal(), {}, (-8.0, 8.0))
    temps = {i["motor"]: i["proposed"] for i in p["items"] if i["register"] == "Max_Temperature_Limit"}
    assert set(temps) <= set(C.LOAD_BEARING)
    assert "elbow_flex" not in temps                 # already below the proposal
    assert temps["shoulder_lift"] == SE.PROPOSED_MAX_TEMP_C
    assert temps["tilt"] == SE.PROPOSED_MAX_TEMP_TILT_C
    for joint, t in temps.items():                   # hardware backstop stays above the software fault
        assert t > C.TEMP_FAULT_OVERRIDE_C.get(joint, C.TEMP_FAULT_C)


def test_cli_dry_run_table_and_json(capsys):
    assert SE.main([]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "PROPOSED, NOT WRITTEN" in out and "tilt" in out
    assert SE.main(["--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["read_only"] is True and rep["proposed"]["status"] == "PROPOSED, NOT WRITTEN"


def test_cli_arm_path_with_stub_arm(monkeypatch, capsys):
    """--arm wiring without hardware: RealArm is replaced by a stub that carries a FakeBus."""
    bus = SE.FakeBus(cal())

    class StubArm:
        def __init__(self):
            self.robot = SimpleNamespace(bus=bus, calibration=cal())

    monkeypatch.setattr("motion.arm.RealArm", StubArm)
    assert SE.main(["--arm", "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["source"].startswith("REAL arm")
    assert bus.calls[0] == ("connect", {"handshake": False})
    assert bus.calls[-1] == ("disconnect", {"disable_torque": False})
