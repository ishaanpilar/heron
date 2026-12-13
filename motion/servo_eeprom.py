"""READ-ONLY report of the servo settings that matter for safety, plus PROPOSED (never written) changes.

    .venv/bin/python -m motion.servo_eeprom            # dry run: fake in-memory bus, no hardware
    .venv/bin/python -m motion.servo_eeprom --json     # same, as JSON
    .venv/bin/python -m motion.servo_eeprom --arm      # real arm: reads only, torque untouched

This module only reads. It has no write path at all: no register write, no torque on/off, no
calibration, no `robot.connect()` (that runs SOFollower.configure(), which writes). On the real arm it
opens the port like RealArm.read_unpowered_raw: bus.connect(handshake=False), reads,
bus.disconnect(disable_torque=False). Only one process may own the serial port: stop the hub and the
so101-follower MCP server first.

Register names come from rustypot's STS3215 definition (what LeRobot's SerialMotorsBus uses); a name the
definition doesn't know is skipped. Units below are from Feetech's STS docs and are NOT verified on this
arm: the raw value is always shown next to the converted one.
"""
from __future__ import annotations

import argparse
import json
import sys
import warnings
from dataclasses import dataclass

from . import config as C

MODEL = "sts3215"
MOTORS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
OUR_NAME = {"gripper": "tilt"}  # motor 6 carries the MagSafe head
TICKS_PER_DEG = 4095 / 360       # same 4095 LeRobot and config.TILT_DEG_PER_PCT use

# Factory calibration of my_follower (copied from the LeRobot calibration file on 2026-12-13). Only used
# if that file can't be loaded, so the dry run still works on a machine without it.
FALLBACK_CALIBRATION = {
    "shoulder_pan": (1, 0, -1946, 1666, 2051),
    "shoulder_lift": (2, 0, -1217, 861, 3247),
    "elbow_flex": (3, 0, -1447, 884, 3120),
    "wrist_flex": (4, 0, 1405, 879, 3240),
    "wrist_roll": (5, 0, 1307, 0, 4095),
    "gripper": (6, 0, 1031, 1994, 3491),
}


@dataclass(frozen=True)
class Reg:
    name: str        # LeRobot spelling; rustypot matches without case
    kind: str        # "eeprom" | "ram" | "info"
    unit: str        # unit of the converted value
    scale: float     # converted = raw * scale
    note: str = ""


REGISTERS = [
    Reg("Firmware_Major_Version", "info", "", 1),
    Reg("Firmware_Minor_Version", "info", "", 1),
    Reg("Model_Number", "info", "", 1, "777 = STS3215"),
    Reg("Lock", "ram", "", 1, "1 = EEPROM locked against writes"),
    Reg("Min_Position_Limit", "eeprom", "ticks", 1, "same register as Min_Angle_Limit; LeRobot keeps calibration range_min here"),
    Reg("Max_Position_Limit", "eeprom", "ticks", 1, "same register as Max_Angle_Limit; LeRobot keeps calibration range_max here"),
    Reg("Max_Torque_Limit", "eeprom", "%", 0.1, "0..1000 = 0..100 % of stall torque; copied into Torque_Limit at power-up"),
    Reg("Torque_Limit", "ram", "%", 0.1, "live torque ceiling, 0..1000"),
    Reg("Protection_Current", "eeprom", "mA", 6.5, "unit ~6.5 mA (unverified)"),
    Reg("Over_Current_Protection_Time", "eeprom", "ms", 10, "unit ~10 ms (unverified)"),
    Reg("Overload_Torque", "eeprom", "%", 1, "load % that starts the overload timer (unverified)"),
    Reg("Protection_Time", "eeprom", "ms", 10, "overload must last this long before protection (unit ~10 ms, unverified)"),
    Reg("Protective_Torque", "eeprom", "%", 1, "torque % allowed once overload protection trips (unverified)"),
    Reg("Unloading_Condition", "eeprom", "bits", 1, "faults that cut torque (go limp)"),
    Reg("Max_Temperature_Limit", "eeprom", "C", 1),
    Reg("Max_Voltage_Limit", "eeprom", "V", 0.1),
    Reg("Min_Voltage_Limit", "eeprom", "V", 0.1),
    Reg("Present_Voltage", "ram", "V", 0.1),
    Reg("Present_Temperature", "ram", "C", 1),
    Reg("Present_Position", "ram", "ticks", 1),
    Reg("Torque_Enable", "ram", "", 1, "1 = torque on"),
    Reg("Status", "ram", "bits", 1, "fault bits, 0 = ok"),
]

# Feetech STS fault bits, used by Unloading_Condition, LED_Alarm_Condition and Status (unverified on STS3215).
FAULT_BITS = {0: "voltage", 1: "angle sensor", 2: "overheat", 3: "overcurrent", 5: "overload"}

# PROPOSED max temperatures. Above the software watchdog (TEMP_FAULT_C / TEMP_FAULT_OVERRIDE_C) so the
# watchdog always acts first; the hardware limit only catches a dead/hung host.
PROPOSED_MAX_TEMP_C = 60
PROPOSED_MAX_TEMP_TILT_C = 55   # PLA head on motor 6 softens from ~55 C; software faults it at 50 C
TILT_BACKSTOP_MARGIN_DEG = 3.0  # hardware limit sits this far outside the software clamp


def available(name: str) -> bool:
    """Whether the STS3215 control table has this register (rustypot definition; no port involved)."""
    try:
        import rustypot
    except ImportError:
        return True  # can't check offline; the read itself will fail cleanly
    found = rustypot.find_model(MODEL)
    return found is not None and found[1].register(name.lower()) is not None


def describe_bits(value: int) -> str:
    if value is None:
        return ""
    names = [label for bit, label in FAULT_BITS.items() if value >> bit & 1]
    other = value & ~sum(1 << b for b in FAULT_BITS)
    if other:
        names.append(f"other 0x{other:02x}")
    return ",".join(names) or "none"


# ---------------------------------------------------------------------------------------------- buses

class FakeBus:
    """In-memory stand-in for LeRobot's SerialMotorsBus, read side only.

    It deliberately has NO write / sync_write / enable_torque / disable_torque methods: any stray write
    call fails with AttributeError. Values are plausible SO-101 numbers (gripper settings as
    SOFollower.configure() leaves them), position limits from the calibration.
    """

    def __init__(self, calibration: dict, overrides: dict | None = None):
        self.calibration = calibration
        self.calls: list[tuple] = []
        self.connected = False
        self.values: dict[str, dict[str, int]] = {}
        temps = {"shoulder_pan": 29, "shoulder_lift": 33, "elbow_flex": 32, "wrist_flex": 31,
                 "wrist_roll": 28, "gripper": 30}
        for m in MOTORS:
            cal = calibration[m]
            grip = m == "gripper"
            self.values[m] = {
                "firmware_major_version": 3, "firmware_minor_version": 10, "model_number": 777, "lock": 1,
                "min_position_limit": cal.range_min, "max_position_limit": cal.range_max,
                "max_torque_limit": 500 if grip else 1000, "torque_limit": 500 if grip else 1000,
                "protection_current": 250 if grip else 500, "over_current_protection_time": 200,
                "overload_torque": 25 if grip else 80, "protection_time": 200, "protective_torque": 20,
                "unloading_condition": 0b101100, "max_temperature_limit": 70,
                "max_voltage_limit": 80, "min_voltage_limit": 40, "present_voltage": 50,
                "present_temperature": temps[m], "present_position": (cal.range_min + cal.range_max) // 2,
                "torque_enable": 0, "status": 0,
            }
        for m, regs in (overrides or {}).items():
            self.values[m].update({k.lower(): v for k, v in regs.items()})

    def connect(self, handshake: bool = True) -> None:
        self.calls.append(("connect", {"handshake": handshake}))
        self.connected = True

    def disconnect(self, disable_torque: bool = True) -> None:
        self.calls.append(("disconnect", {"disable_torque": disable_torque}))
        self.connected = False

    def sync_read(self, data_name: str, motors=None, *, normalize: bool = True, num_retry: int = 0) -> dict:
        self.calls.append(("sync_read", {"data_name": data_name, "normalize": normalize}))
        if not self.connected:
            raise ConnectionError("FakeBus is not connected")
        names = MOTORS if motors is None else ([motors] if isinstance(motors, str) else list(motors))
        key = data_name.lower()
        if key not in self.values[names[0]]:
            raise RuntimeError(f"FakeBus has no register '{data_name}'")
        return {m: self.values[m][key] for m in names}


def load_calibration() -> tuple[dict, str]:
    """my_follower's LeRobot calibration and where it came from. Reads the file only; no port."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from .arm import _calibration
            cal = _calibration()
        if cal:
            return cal, "LeRobot calibration file"
    except Exception:  # noqa: BLE001  dry run must work without LeRobot/its cache
        pass
    from types import SimpleNamespace
    cal = {m: SimpleNamespace(id=i, drive_mode=d, homing_offset=h, range_min=lo, range_max=hi)
           for m, (i, d, h, lo, hi) in FALLBACK_CALIBRATION.items()}
    return cal, "built-in copy (calibration file not found)"


# --------------------------------------------------------------------------------------------- reading

def read_all(bus) -> dict:
    """Read every available register of every motor. Returns {motor: {register: raw or None}}, errors.

    The caller owns connect/disconnect. One failing register never stops the report.
    """
    out: dict[str, dict] = {m: {} for m in MOTORS}
    errors: dict[str, str] = {}
    for reg in REGISTERS:
        if not available(reg.name):
            continue
        try:
            values = bus.sync_read(reg.name, MOTORS, normalize=False, num_retry=2)
        except Exception as e:  # noqa: BLE001
            errors[reg.name] = f"{type(e).__name__}: {e}"
            values = {}
        for m in MOTORS:
            v = values.get(m)
            out[m][reg.name] = None if v is None else int(v)
    return {"values": out, "errors": errors}


def read_bus(bus) -> dict:
    """Open the port without a handshake, read, and close it with the torque left exactly as it was."""
    bus.connect(handshake=False)
    try:
        return read_all(bus)
    finally:
        bus.disconnect(disable_torque=False)


# ------------------------------------------------------------------------------------------- proposals

def tilt_deg_to_ticks(deg: float, cal, tilt_cal: dict) -> float:
    """Our tilt degrees -> motor 6 raw ticks, through LeRobot's RANGE_0_100 gripper normalisation."""
    pct = float(tilt_cal["zero_pct"]) + tilt_cal["sign"] * deg / C.TILT_DEG_PER_PCT
    if getattr(cal, "drive_mode", 0):
        pct = 100 - pct
    return cal.range_min + pct / 100 * (cal.range_max - cal.range_min)


def propose(values: dict, calibration: dict, tilt_cal: dict | None, tilt_range: tuple[float, float]) -> dict:
    """PROPOSED settings. Pure function of its inputs: nothing here touches a bus or a file."""
    items: list[dict] = []
    notes: list[str] = []

    # 1. Motor 6 angle limits as a hardware backstop to the software tilt clamp.
    taught = bool(tilt_cal) and tilt_cal.get("sign") in (1, -1) and tilt_cal.get("q_sign") in (1, -1) \
        and "zero_pct" in tilt_cal
    if not taught:
        notes.append("tilt (motor 6): NOT TAUGHT (poses.json has no complete '_tilt'). Nothing proposed for its "
                     "angle limits. Teach it first, unpowered: python -m motion --arm teach tilt_zero")
    else:
        cal = calibration["gripper"]
        lo_deg, hi_deg = tilt_range
        lo_deg -= TILT_BACKSTOP_MARGIN_DEG
        hi_deg += TILT_BACKSTOP_MARGIN_DEG
        a, b = tilt_deg_to_ticks(lo_deg, cal, tilt_cal), tilt_deg_to_ticks(hi_deg, cal, tilt_cal)
        t_min = max(cal.range_min, int(round(min(a, b))))
        t_max = min(cal.range_max, int(round(max(a, b))))
        now = values.get("gripper", {})
        reason = (f"software clamp {tilt_range[0]:+.1f}..{tilt_range[1]:+.1f} deg, "
                  f"+/-{TILT_BACKSTOP_MARGIN_DEG:.0f} deg margin -> {lo_deg:+.1f}..{hi_deg:+.1f} deg")
        items.append({"motor": "tilt", "register": "Min_Position_Limit", "current": now.get("Min_Position_Limit"),
                      "proposed": t_min, "reason": reason})
        items.append({"motor": "tilt", "register": "Max_Position_Limit", "current": now.get("Max_Position_Limit"),
                      "proposed": t_max, "reason": reason})
        notes.append(
            "tilt angle limits: these registers ARE LeRobot's calibration (range_min/range_max). Writing them makes "
            "RealArm.connect() refuse ('Motors don't match the saved calibration'). Editing my_follower.json to match "
            "changes the gripper % scale, so TILT_DEG_PER_PCT (hard-coded 1497 ticks) and _tilt.zero_pct would both "
            "be wrong and tilt must be re-taught. Ways out: (a) change the calibration file, the tilt constants and "
            "re-teach together, or (b) stop using SOFollower for motor 6 / talk to the bus directly (rustypot).")

    # 2. Lower max temperature on the load-bearing joints.
    for joint in C.LOAD_BEARING:
        motor = "gripper" if joint == "tilt" else joint
        target = PROPOSED_MAX_TEMP_TILT_C if joint == "tilt" else PROPOSED_MAX_TEMP_C
        cur = values.get(motor, {}).get("Max_Temperature_Limit")
        if cur is None or cur > target:
            soft = C.TEMP_FAULT_OVERRIDE_C.get(joint, C.TEMP_FAULT_C)
            items.append({"motor": joint, "register": "Max_Temperature_Limit", "current": cur, "proposed": target,
                          "reason": f"load-bearing; software watchdog faults at {soft} C first"})
    notes.append("Max_Temperature_Limit: when it trips, the servo unloads (goes LIMP) if the overheat bit is set in "
                 "Unloading_Condition. On a load-bearing joint that drops the phone. Keep it a last-resort backstop "
                 "above the software watchdog, which can stop and hold instead.")

    # 3. Settings SOFollower rewrites on every connect.
    notes.append("SOFollower.configure() runs on every robot.connect() and rewrites motor 6's Max_Torque_Limit=500, "
                 "Protection_Current=250, Overload_Torque=25 (plus PID/acceleration on all motors). EEPROM changes "
                 "to those registers on motor 6 are overwritten unless that code path changes.")
    return {"status": "PROPOSED, NOT WRITTEN", "items": items, "notes": notes}


# ---------------------------------------------------------------------------------------------- report

def build_report(read: dict, calibration: dict, cal_source: str, source: str,
                 tilt_cal: dict | None = None, tilt_range: tuple[float, float] | None = None) -> dict:
    if tilt_cal is None:
        try:
            tilt_cal = C.load_poses().get("_tilt") or {}
        except (OSError, ValueError):
            tilt_cal = {}
    if tilt_range is None:
        tilt_range = C.tilt_limits()
    values = read["values"]
    motors = {}
    for m in MOTORS:
        regs = {}
        for reg in REGISTERS:
            if reg.name not in values[m]:
                continue
            raw = values[m][reg.name]
            entry = {"raw": raw, "kind": reg.kind}
            if raw is not None and reg.unit not in ("", "ticks", "bits"):
                entry["value"] = round(raw * reg.scale, 2)
                entry["unit"] = reg.unit
            if raw is not None and reg.unit == "bits":
                entry["decoded"] = describe_bits(raw)
            regs[reg.name] = entry
        cal = calibration[m]
        motors[OUR_NAME.get(m, m)] = {"id": cal.id, "lerobot_name": m, "registers": regs,
                                      "calibration": {"range_min": cal.range_min, "range_max": cal.range_max}}
    return {
        "source": source,
        "read_only": True,
        "calibration_source": cal_source,
        "tilt_calibration": tilt_cal or None,
        "tilt_software_range_deg": list(tilt_range),
        "units_note": "Converted units follow Feetech STS docs and are unverified on this arm; trust 'raw'.",
        "motors": motors,
        "read_errors": read["errors"],
        "proposed": propose(values, calibration, tilt_cal, tilt_range),
    }


COLUMNS = [  # (header, register, field)
    ("fw", None, None), ("lock", "Lock", "raw"), ("min_lim", "Min_Position_Limit", "raw"),
    ("max_lim", "Max_Position_Limit", "raw"), ("maxTq%", "Max_Torque_Limit", "value"),
    ("tqLim%", "Torque_Limit", "value"), ("protI_mA", "Protection_Current", "value"),
    ("ocT_ms", "Over_Current_Protection_Time", "value"), ("ovlTq%", "Overload_Torque", "value"),
    ("protT_ms", "Protection_Time", "value"), ("protTq%", "Protective_Torque", "value"),
    ("maxT_C", "Max_Temperature_Limit", "value"), ("V_min", "Min_Voltage_Limit", "value"),
    ("V_max", "Max_Voltage_Limit", "value"), ("V_now", "Present_Voltage", "value"),
    ("T_now", "Present_Temperature", "value"), ("pos", "Present_Position", "raw"),
    ("torque", "Torque_Enable", "raw"), ("status", "Status", "decoded"),
]


def _cell(regs: dict, register: str, field: str) -> str:
    e = regs.get(register)
    if e is None:
        return "-"
    v = e.get(field, e.get("raw"))
    if v is None:
        return "?"
    if "Voltage" in register:
        return f"{v:.1f}"
    return f"{v:g}" if isinstance(v, float) else str(v)


def format_report(rep: dict) -> str:
    lines = [f"SERVO SETTINGS REPORT (read-only) - source: {rep['source']}",
             f"calibration: {rep['calibration_source']}", ""]
    rows = [["motor", "id"] + [h for h, _, _ in COLUMNS]]
    for name, mot in rep["motors"].items():
        regs = mot["registers"]
        fw = "?"
        if "Firmware_Major_Version" in regs:
            fw = f"{_cell(regs, 'Firmware_Major_Version', 'raw')}.{_cell(regs, 'Firmware_Minor_Version', 'raw')}"
        row = [name, str(mot["id"]), fw] + [_cell(regs, r, f) for _, r, f in COLUMNS[1:]]
        rows.append(row)
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        lines.append("  ".join(c.rjust(w) if i > 0 else c.ljust(w) for i, (c, w) in enumerate(zip(r, widths))))

    first = next(iter(rep["motors"].values()))["registers"]
    extra = []
    if "Model_Number" in first:
        models = {m["registers"]["Model_Number"]["raw"] for m in rep["motors"].values()}
        extra.append(f"model number(s): {sorted(x for x in models if x is not None) or '?'} (777 = STS3215)")
    if "Unloading_Condition" in first:
        conds = {n: m["registers"]["Unloading_Condition"].get("decoded", "?") for n, m in rep["motors"].items()}
        extra.append("unloading condition (faults that make it go LIMP): "
                     + "; ".join(f"{n}={v}" for n, v in conds.items()))
    lines += [""] + extra
    lines.append("units: limits/pos in raw ticks; " + rep["units_note"])
    if rep["read_errors"]:
        lines.append("read errors:")
        lines += [f"  {k}: {v}" for k, v in rep["read_errors"].items()]

    p = rep["proposed"]
    lo, hi = rep["tilt_software_range_deg"]
    lines += ["", "=" * 78, f"PROPOSED SETTINGS - {p['status']}. Nothing below has been sent to any servo.",
              "=" * 78, f"tilt software clamp now: {lo:+.1f}..{hi:+.1f} deg "
              f"({'taught' if rep['tilt_calibration'] else 'NOT taught: unverified +/-8 deg clamp'})"]
    if p["items"]:
        for it in p["items"]:
            cur = "?" if it["current"] is None else it["current"]
            lines.append(f"  [PROPOSED] {it['motor']:<13} {it['register']:<22} {str(cur):>5} -> {it['proposed']:<5}"
                         f"  ({it['reason']})")
    else:
        lines.append("  (no register changes proposed)")
    lines.append("notes:")
    lines += [f"  - {n}" for n in p["notes"]]
    lines.append("PROPOSED, NOT WRITTEN. This tool has no write mode.")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m motion.servo_eeprom",
                                 description="Read-only servo settings report (dry run on a fake bus by default).")
    ap.add_argument("--arm", action="store_true",
                    help="read the REAL arm (reads only; torque untouched; port must be free)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    a = ap.parse_args(argv)

    if a.arm:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from .arm import RealArm
            arm = RealArm()  # builds SOFollower; does not open the port
        calibration, cal_source = arm.robot.calibration, "LeRobot calibration file"
        bus, source = arm.robot.bus, f"REAL arm on {C.PORT} (read-only, torque untouched)"
    else:
        calibration, cal_source = load_calibration()
        bus, source = FakeBus(calibration), "DRY RUN (fake in-memory bus, plausible values, no hardware)"

    rep = build_report(read_bus(bus), calibration, cal_source, source)
    print(json.dumps(rep, indent=2) if a.json else format_report(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
