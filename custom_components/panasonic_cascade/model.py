"""Point classification kept independent of Home Assistant for fixture testing."""
import math
import re
from .const import BOOL_CONTROLS, ENUM_CONTROLS, NUMBER_CONTROLS
from .zinc import MARKER, Number, Ref, value, reference


POINT_LABELS = {
 'compensationCurveHeatZone1MaxTemperature': 'Zone 1 – Heizkurve – Max. Wassertemperatur',
 'compensationCurveHeatZone1MinTemperature': 'Zone 1 – Heizkurve – Min. Wassertemperatur',
 'compensationCurveHeatZone1OutdoorAirMaxTemperature': 'Zone 1 – Heizkurve – Max. Außentemperatur',
 'compensationCurveHeatZone1OutdoorAirMinTemperature': 'Zone 1 – Heizkurve – Min. Außentemperatur',
'operation': 'Betriebsanforderung',
 'errorCodeConnected': 'Fehlercode (Rohwert)',
 'errorStatus': 'Fehlerstatus',
 'heatModeEnergyConsumption': 'Heizen – Elektrische Leistung',
 'heatModeEnergyGeneration': 'Heizen – Thermische Leistung',
 'heatModeEnergyConsumptionTotalMsb': 'Heizen – Aufgenommene Energie',
 'heatModeEnergyGenerationTotalMsb': 'Heizen – Erzeugte Energie',
 'tankModeEnergyConsumption': 'Warmwasser – Elektrische Leistung',
 'tankModeEnergyGeneration': 'Warmwasser – Thermische Leistung',
 'tankModeEnergyConsumptionMsb': 'Warmwasser – Aufgenommene Energie',
 'tankModeEnergyGenerationMsb': 'Warmwasser – Erzeugte Energie',
 'coolModeHeatRecoveryModeEnergyConsumption': 'Kühlen/Wärmerückgewinnung – Elektrische Leistung',
 'coolModeHeatRecoveryModeEnergyGeneration': 'Kühlen/Wärmerückgewinnung – Thermische Leistung',
 'coolModeHeatRecoveryModeEnergyConsumptionTotalMsb': 'Kühlen/Wärmerückgewinnung – Aufgenommene Energie',
 'coolModeHeatRecoveryModeEnergyGenerationTotalMsb': 'Kühlen/Wärmerückgewinnung – Erzeugte Energie',
 'zone1WaterShiftRoomPoolSetpointTemperature': 'Zone 1 – Solltemperatur (Gerät)',
 'zone2WaterShiftRoomPoolSetpointTemperature': 'Zone 2 – Solltemperatur (Gerät)',
 'zone1Zone2OnOff': 'Zone 1/2 – Zustand (Gerät)',
 'tankWaterSetTemperature': 'Warmwasser – Solltemperatur (Gerät)',
 'heatCapacity1': 'Heizkapazität 1',
 'heatCapacity2': 'Heizkapazität 2',
 'coolCapacity1': 'Kühlkapazität 1',
 'coolCapacity2': 'Kühlkapazität 2',
 'quietRequest': 'Leisemodus (Gerät)',
 'direction': 'Betriebsrichtung',
 'mode': 'Betriebsart (Gerät)',
 'externalCompressorSw': 'Externer Kompressorschalter'}

def model_key(row):
    for tag in ("bufferModelId", "tankModelId", "siteModelId", "heatPumpModelId", "heatPumpAquareaModelId"):
        model = row.get(tag)
        if isinstance(model, str):
            return model.rsplit(":", 1)[-1]
    return ""


def name(row):
    ident = row.get("id")
    raw = row.get("dis") or (ident.display if isinstance(ident, Ref) else "") or row.get("navName") or "Cascade point"
    key = model_key(row)
    if key in POINT_LABELS:
        raw = POINT_LABELS[key]
    # FIN display strings can contain empty hierarchy levels (leading pipes).
    return " – ".join(part.strip() for part in str(raw).split("|") if part.strip()) or "Cascade point"


HEATING_CURVE_KEYS = frozenset({
    "compensationCurveHeatZone1MaxTemperature",
    "compensationCurveHeatZone1MinTemperature",
    "compensationCurveHeatZone1OutdoorAirMaxTemperature",
    "compensationCurveHeatZone1OutdoorAirMinTemperature",
})


def is_heating_curve(row):
    """Only the four observed cascade Zone 1 heating-curve points."""
    key = model_key(row)
    return (key in HEATING_CURVE_KEYS and
            row.get("bufferModelId") ==
            "_equip:buffer_equip:zoneGroup_equip:compCurve_point:" + key and
            row.get("compensationCurve") is MARKER)


def validate_heating_curve(rows, ident, new_value):
    """Validate fresh defaults, one shared curve and the resulting endpoints."""
    if type(new_value) not in (int, float) or not math.isfinite(new_value) or int(new_value) != new_value:
        raise ValueError("Heating curve requires a finite whole-degree value")
    if ident not in rows or not is_heating_curve(rows[ident]):
        raise ValueError("Unsupported heating curve point")
    target = rows[ident]
    group = reference(target.get("equipRef"))
    zone = reference(target.get("zoneRef"))
    if not group or not zone:
        raise ValueError("Heating curve group metadata is missing")
    points = {}
    for row in rows.values():
        if not is_heating_curve(row) or reference(row.get("equipRef")) != group:
            continue
        key = model_key(row)
        if key in points or reference(row.get("zoneRef")) != zone:
            raise ValueError("Ambiguous heating curve points")
        if row.get("curStatus") != "ok" or control_kind(row) != "number":
            raise ValueError("Heating curve feedback or writable metadata is unavailable")
        if row.get("curTracksWrite") is not MARKER or value(row.get("writeLevel")) != 17:
            raise ValueError("An override or schedule is active on the heating curve")
        for field in ("curVal", "writeDef"):
            current = row.get(field)
            if not isinstance(current, Number) or current.unit != "°C" or not math.isfinite(current.value):
                raise ValueError("Heating curve feedback must be a finite temperature in °C")
        if value(row["curVal"]) != value(row["writeDef"]):
            raise ValueError("Heating curve effective value differs from its default")
        low, high = bounds(row)
        if not low <= value(row["writeDef"]) <= high:
            raise ValueError("Current heating curve is outside supported bounds")
        points[key] = value(row["writeDef"])
    if set(points) != HEATING_CURVE_KEYS:
        raise ValueError("All four fresh heating curve endpoints are required")
    low, high = bounds(target)
    if not low <= new_value <= high:
        raise ValueError("Heating curve value is outside controller bounds")
    points[model_key(target)] = new_value
    if (points["compensationCurveHeatZone1OutdoorAirMinTemperature"] >=
            points["compensationCurveHeatZone1OutdoorAirMaxTemperature"]):
        raise ValueError("Minimum outdoor temperature must be below maximum")
    if points["compensationCurveHeatZone1MinTemperature"] > points["compensationCurveHeatZone1MaxTemperature"]:
        raise ValueError("Minimum water temperature must not exceed maximum")
    return target


def is_quiet_mode(row):
    """The observed site-level request, never per-device feedback points."""
    return (model_key(row) == "quietModeRequest" and row.get("siteModelId") ==
            "_site:site_floor:siteInfo_equip:quietMode_point:quietModeRequest")


def control_kind(row):
    if row.get("writable") is not MARKER or row.get("bacnetServerReadOnly") is MARKER:
        return None
    # The captured records advertise this exact action; do not infer writable APIs.
    if "pointSetDef(" not in str(row.get("actions", "")):
        return None
    key = model_key(row)
    # Keep other legacy controls disabled. Curve writes additionally require fresh
    # whole-curve validation and post-write feedback in the coordinator.
    if not is_buffer_offset(row) and not is_heating_curve(row) and not is_quiet_mode(row):
        return None
    if row.get("kind") == "Bool" and key in BOOL_CONTROLS:
        return "switch"
    if row.get("kind") == "Str" and key in ENUM_CONTROLS and enum_options(row):
        return "select"
    if row.get("kind") == "Number" and key in NUMBER_CONTROLS and unit(row) == "°C":
        low, high = bounds(row)
        if low < high:
            return "number"
    return None


def is_buffer_offset(row):
    return model_key(row) == "tBufferTank" and row.get("bufferModelId") == "_equip:buffer_point:tBufferTank" and not any(row.get(tag) for tag in ("heatPumpModelId", "heatPumpAquareaModelId", "tankModelId"))


def validate_buffer_offset(row, require_effective_default=True):
    """Refuse missing feedback and active schedules/overrides before editing a default."""
    if not is_buffer_offset(row) or control_kind(row) != "number":
        raise ValueError("Buffer offset control is not supported")
    if row.get("curStatus") != "ok":
        raise ValueError("Current buffer offset is unavailable")
    for tag in ("curVal", "writeDef"):
        raw = row.get(tag)
        if isinstance(raw, Number) and raw.unit not in ("", "°C"):
            raise ValueError("Buffer offset feedback has incompatible units")
    effective, default = value(row.get("curVal")), value(row.get("writeDef"))
    if any(type(raw) not in (int, float) or not math.isfinite(raw) for raw in (effective, default)):
        raise ValueError("Current buffer offset/default is unavailable")
    if require_effective_default and effective != default:
        raise ValueError("A buffer offset schedule or override is active; remove it in the controller first")


def enum_options(row):
    return [s.strip() for s in str(row.get("enum", "")).split(",") if s.strip()]


def unit(row):
    raw = row.get("curVal")
    return row.get("unit") or (raw.unit if isinstance(raw, Number) else "")


def bounds(row):
    low, high = NUMBER_CONTROLS[model_key(row)]
    outdoor = "OutdoorAir" in model_key(row)
    relative = is_buffer_offset(row)
    if relative:
        for tag in ('minVal', 'maxVal'):
            raw = row.get(tag)
            if raw is not None and (not isinstance(raw, Number) or raw.unit not in ('', '°C') or not math.isfinite(raw.value)):
                return 0, 0
    min_tags = ("minVal",) if outdoor or relative else ("minVal", "hotSpMin" if "Cold" not in model_key(row) else "coldSpMin")
    max_tags = ("maxVal",) if outdoor or relative else ("maxVal", "hotSpMax" if "Cold" not in model_key(row) else "coldSpMax")
    for tag in min_tags:
        raw = row.get(tag)
        if isinstance(raw, Number) and raw.unit in ("", "°C"):
            low = max(low, raw.value)
    for tag in max_tags:
        raw = row.get(tag)
        if isinstance(raw, Number) and raw.unit in ("", "°C"):
            high = min(high, raw.value)
    return low, high


def state(row):
    if row.get("curStatus") not in (None, "ok"):
        return None
    raw = row.get("curVal")
    # Panasonic's UInt32 unavailable marker must never enter Recorder as energy.
    # TOTAL_INCREASING would retain its 4.29-billion jump after recovery.
    if unit(row) in ("Wh", "kWh") and isinstance(raw, Number) and raw.value == 0xFFFFFFFF:
        return None
    if invalid_temperature(row):
        return None
    result = value(raw)
    return result if isinstance(result, (str, int, float, bool)) else None


def zone_states(raw):
    if raw not in ("Off/Off", "On/Off", "Off/On", "On/On"):
        raise ValueError("Unknown zone status; no change sent")
    return raw.split("/")


def zone1_value(row, enabled):
    if type(enabled) is not bool or model_key(row) != "zone1Zone2OnOffSetpoint" or control_kind(row) != "select":
        raise ValueError("Zone control is not supported")
    if row.get("curStatus") != "ok":
        raise ValueError("Current zone status is unavailable")
    current = zone_states(row.get("curVal"))
    default = zone_states(row.get("writeDef"))
    if current != default:
        raise ValueError("A schedule or override is active; remove it in the controller before switching Zone 1")
    current[0] = "On" if enabled else "Off"
    target = "/".join(current)
    if target not in enum_options(row):
        raise ValueError("Requested zone combination is not supported")
    return target


def is_dhw(row, field="curVal", rows=None):
    """Pure domestic hot water; a heating buffer tank is deliberately retained."""
    if field in ("isAvailableTank", "isRunningTank", "runRequestTank", "orderTank"):
        return True
    seen = set()
    while row:
        key = model_key(row).casefold()
        if row.get("tankModelId") or key.startswith(("dhw", "bivalentdhw", "tankmode", "tankwater")) or "sterilization" in key:
            return True
        parent = row.get("equipRef")
        ident = parent.id if isinstance(parent, Ref) else None
        if not rows or not ident or ident in seen:
            break
        seen.add(ident)
        row = rows.get(ident, {})
    return False


def visible_data(rows, use_dhw=True):
    if use_dhw:
        return rows
    return {ident: {key: val for key, val in row.items() if key not in ("isAvailableTank", "isRunningTank", "runRequestTank", "orderTank")}
            for ident, row in rows.items() if not is_dhw(row, rows=rows)}


def invalid_temperature(row):
    raw = row.get("curVal")
    return isinstance(raw, Number) and unit(row) in ("°C", "°F") and raw.value == -32768


def operating_mode(row, field="curVal", rows=None):
    """Classify only mode-specific telemetry; shared plant/DHW points stay visible."""
    if is_dhw(row, field, rows):
        return None
    if field.endswith(("Cold", "Cool")):
        return "cool"
    if field.endswith(("Hot", "Heat")):
        return "heat"
    seen = set()
    while row:
        key = model_key(row)
        tokens = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", key).casefold().split()
        # 'heatPump' is equipment, not a heating-only value.
        if key != "heatPump":
            if any(token in tokens for token in ("cool", "cold")):
                return "cool"
            if any(token in tokens for token in ("heat", "hot")):
                return "heat"
        label = name(row).casefold()
        if any(word in label for word in ("kühlen", "cold water")):
            return "cool"
        if any(word in label for word in ("heizen", "hot water")):
            return "heat"
        parent = row.get("equipRef")
        ident = parent.id if isinstance(parent, Ref) else None
        if not rows or not ident or ident in seen:
            break
        seen.add(ident)
        row = rows.get(ident, {})
    return None
