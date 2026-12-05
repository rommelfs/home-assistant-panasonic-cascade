"""Reversible entity visibility; dashboard writes require explicit admin actions."""
from copy import deepcopy

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .model import is_dhw, operating_mode, is_buffer_offset, is_heating_curve, is_quiet_mode, control_kind


def dhw_entity_ids(registry, entry, rows):
    prefix = entry.unique_id + "|"
    result = set()
    for entity in registry.entities.values():
        if entity.platform != DOMAIN or entity.config_entry_id != entry.entry_id or not entity.unique_id.startswith(prefix):
            continue
        parts = entity.unique_id[len(prefix):].split("|")
        if len(parts) >= 2 and is_dhw(rows.get(parts[0], {}), parts[1], rows):
            result.add(entity.entity_id)
    return result


def without_dhw(config, hidden):
    """Remove only matching entity references from native dashboard cards."""
    result = deepcopy(config)

    def prune(container):
        if container.get("entity") in hidden:
            return False
        # Native conditional cards can wrap a single child instead of a stack.
        if isinstance(container.get("card"), dict) and not prune(container["card"]):
            return False
        if isinstance(container.get("entities"), dict) and any(isinstance(ident, str) and ident in hidden for ident in container["entities"].values()):
            return False
        if isinstance(container.get("entities"), list):
            container["entities"] = [row for row in container["entities"]
                                     if (row if isinstance(row, str) else row.get("entity") if isinstance(row, dict) else None) not in hidden]
            if not container["entities"]:
                return False
        for key in ("cards", "sections", "elements"):
            if isinstance(container.get(key), list):
                prior = container[key]
                container[key] = [child for child in prior if not isinstance(child, dict) or prune(child)]
                if prior and not container[key]:
                    return False
        return True

    for view in result.get("views", []):
        for key in ("cards", "sections", "elements"):
            if isinstance(view.get(key), list):
                view[key] = [card for card in view[key] if not isinstance(card, dict) or prune(card)]
        if isinstance(view.get("badges"), list):
            view["badges"] = [badge for badge in view["badges"]
                              if (badge if isinstance(badge, str) else badge.get("entity") if isinstance(badge, dict) else None) not in hidden]
    return result


async def async_apply_dhw_visibility(hass, entry, rows):
    """Keep customized registry IDs; restore only changes still owned by us."""
    registry = er.async_get(hass)
    store = Store(hass, 1, f"{DOMAIN}.dhw_visibility.{entry.entry_id}")
    saved = await store.async_load() or {"entities": {}, "dashboards": {}}
    use_dhw = entry.options.get("use_dhw", True)
    if use_dhw and not saved["entities"] and not saved["dashboards"]:
        return
    hidden = dhw_entity_ids(registry, entry, rows)
    if use_dhw:
        for entity_id, flags in saved["entities"].items():
            entity = registry.entities.get(entity_id)
            if not entity or entity.config_entry_id != entry.entry_id:
                continue
            changes = {}
            if flags.get("disabled") and entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
                changes["disabled_by"] = None
            if flags.get("hidden") and entity.hidden_by == er.RegistryEntryHider.INTEGRATION:
                changes["hidden_by"] = None
            if changes:
                registry.async_update_entity(entity_id, **changes)
        saved["entities"] = {}
    else:
        # The saved set also covers points temporarily absent from the controller.
        hidden.update(saved["entities"])
        for entity_id in hidden:
            entity = registry.entities.get(entity_id)
            if not entity:
                continue
            flags = saved["entities"].setdefault(entity_id, {})
            changes = {}
            if entity.disabled_by is None:
                changes["disabled_by"] = er.RegistryEntryDisabler.INTEGRATION
                flags["disabled"] = True
            if entity.hidden_by is None:
                changes["hidden_by"] = er.RegistryEntryHider.INTEGRATION
                flags["hidden"] = True
            if changes:
                registry.async_update_entity(entity_id, **changes)

    await store.async_save(saved)


async def async_apply_mode_visibility(hass, entry, rows):
    """Hide seasonal rows reversibly, retaining telemetry, history and automation IDs."""
    mode = entry.options.get("display_mode", "both")
    if mode not in ("heat", "cool", "both"):
        mode = "both"
    registry = er.async_get(hass)
    store = Store(hass, 1, f"{DOMAIN}.mode_visibility.{entry.entry_id}")
    saved = await store.async_load() or {"entities": [], "dashboards": {}}
    prefix = entry.unique_id + "|"
    hidden = set()
    for entity in registry.entities.values():
        if entity.platform != DOMAIN or entity.config_entry_id != entry.entry_id or not entity.unique_id.startswith(prefix):
            continue
        ident, _, field = entity.unique_id[len(prefix):].partition("|")
        specific = operating_mode(rows.get(ident, {}), field.split("|")[0], rows)
        if mode != "both" and specific and specific != mode:
            hidden.add(entity.entity_id)
    # Keep our saved classification if a controller point is temporarily missing.
    if saved.get("mode") == mode:
        hidden.update(saved["entities"])
    owned = set(saved["entities"])
    for entity_id in owned - hidden:
        entity = registry.entities.get(entity_id)
        if entity and entity.hidden_by == er.RegistryEntryHider.INTEGRATION:
            registry.async_update_entity(entity_id, hidden_by=None)
    owned.intersection_update(hidden)
    for entity_id in hidden:
        entity = registry.entities.get(entity_id)
        if entity and entity.hidden_by is None:
            registry.async_update_entity(entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION)
            owned.add(entity_id)
    saved["entities"] = sorted(owned)
    saved["mode"] = mode
    await store.async_save(saved)


async def async_disable_unverified_controls(hass, entry, rows):
    """Retain registry IDs but disable unsupported controls from earlier versions."""
    registry = er.async_get(hass)
    prefix = entry.unique_id + "|"
    for entity in list(registry.entities.values()):
        if (entity.platform != DOMAIN or entity.config_entry_id != entry.entry_id
                or entity.domain not in ("number", "switch", "select")
                or not entity.unique_id.startswith(prefix)):
            continue
        ident, _, field = entity.unique_id[len(prefix):].partition("|")
        if field not in ("curVal|control", "curVal|zone1_control"):
            continue
        row = rows.get(ident, {})
        supported = ((entity.domain == "number" and is_heating_curve(row) and control_kind(row) == "number") or
                     (entity.domain == "select" and is_quiet_mode(row) and control_kind(row) == "select"))
        if supported and entry.options.get("enable_controls", False):
            changes = {}
            if entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
                changes["disabled_by"] = None
            if entity.hidden_by == er.RegistryEntryHider.INTEGRATION:
                changes["hidden_by"] = None
            if changes:
                registry.async_update_entity(entity.entity_id, **changes)
            continue
        # A temporarily absent or read-only buffer point must not be retired.
        if entity.domain == "number" and (ident not in rows or is_buffer_offset(rows[ident])):
            continue
        changes = {}
        if entity.disabled_by is None:
            changes["disabled_by"] = er.RegistryEntryDisabler.INTEGRATION
        if entity.hidden_by is None:
            changes["hidden_by"] = er.RegistryEntryHider.INTEGRATION
        if changes:
            registry.async_update_entity(entity.entity_id, **changes)
