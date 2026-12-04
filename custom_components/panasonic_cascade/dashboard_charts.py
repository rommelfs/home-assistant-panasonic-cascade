"""Readable generated charts, without changing measurements or requiring HACS cards."""
from copy import deepcopy
from math import ceil

from homeassistant.components.lovelace.const import LOVELACE_DATA

from .const import DOMAIN

COLORS = ('#0072B2', '#D55E00', '#009E73', '#8B5CF6', '#64748B')
STARTS_MARKER = '{# Panasonic Cascade daily-start table #}'
STARTS_TITLE = 'WP-Einschaltungen pro Tag · 7 Tage'
POWER_TITLES = ('Leistungsverlauf', 'Leistung während des Betriebs', 'Elektrische und thermische Leistung')


def apex_available(hass):
    """Use only an already registered resource; never install a new dependency."""
    if not isinstance(hass.data, dict):
        return False
    resources = getattr(hass.data.get(LOVELACE_DATA), 'resources', None)
    if resources is None:
        return False
    return any('apexcharts-card' in item.get('url', '')
               for item in resources.async_items() if isinstance(item, dict))


def chart_title(card):
    return card.get('title') or card.get('header', {}).get('title')


def entity_ids(card):
    values = card.get('series', card.get('entities', []))
    if not isinstance(values, list):
        return []
    return [r if isinstance(r, str) else r.get('entity') for r in values if isinstance(r, (str, dict))]


def chart(hass, registry, title, rows, hours=24, *, apex=False, band=False):
    """Means bridge unchanged event samples; null buckets retain real outages."""
    rows = deepcopy(rows)
    def attributes(row):
        state = hass.states.get(row['entity'])
        entry = registry.entities.get(row['entity'])
        attrs = dict(state.attributes) if state else {}
        return {**(getattr(entry, 'capabilities', None) or {}), **attrs,
                'unit_of_measurement': attrs.get('unit_of_measurement') or getattr(entry, 'unit_of_measurement', None)}

    metadata = [attributes(row) for row in rows]
    has_statistics = all(a.get('state_class') == 'measurement' for a in metadata)
    # HA's native statistics chart renders min/max as a translucent range band
    # with a 1.5px mean line, and explicitly inserts nulls across missing periods.
    if band and has_statistics:
        return {'type': 'statistics-graph', 'title': title, 'chart_type': 'line',
                'period': '5minute', 'days_to_show': max(1, ceil(hours / 24)),
                'stat_types': ['min', 'mean', 'max'], 'entities': rows}
    if not apex:
        if has_statistics:
            return {'type': 'statistics-graph', 'title': title, 'chart_type': 'line',
                    'period': '5minute', 'days_to_show': max(1, ceil(hours / 24)),
                    'stat_types': ['mean'], 'entities': rows}
        return {'type': 'history-graph', 'title': title, 'hours_to_show': hours, 'entities': rows}
    powers = all(a['unit_of_measurement'] in ('W', 'kW') for a in metadata)
    series = []
    for i, (row, attrs) in enumerate(zip(rows, metadata)):
        item = {'entity': row['entity'], 'name': row.get('name', row['entity']),
                'color': row.get('color', COLORS[i % len(COLORS)]), 'type': 'line',
                'curve': 'straight', 'stroke_width': 1.6, 'extend_to': False,
                'fill_raw': 'null', 'float_precision': 2 if powers else 1,
                'show': {'legend_value': False}}
        if attrs.get('state_class') == 'measurement':
            item['statistics'] = {'type': 'mean', 'period': '5minute', 'align': 'middle'}
            item['group_by'] = {'func': 'avg', 'duration': '5min', 'fill': 'null'}
        if powers:
            item['unit'] = 'kW'
            if attrs['unit_of_measurement'] == 'W':
                item['transform'] = "if (x === null || x === '' || !Number.isFinite(Number(x))) return null; return Number(x) / 1000;"
        series.append(item)
    return {'type': 'custom:apexcharts-card', 'header': {'show': True, 'title': title},
            'graph_span': f'{hours}h', 'update_interval': '1min',
            'apex_config': {'chart': {'height': 260, 'toolbar': {'show': False}, 'animations': {'enabled': False}},
                            'markers': {'size': 0}, 'tooltip': {'shared': True, 'intersect': False},
                            'legend': {'position': 'bottom'}}, 'series': series}


def starts_chart(rows):
    """Plot absolute daily attributes, not changes of a resetting today counter."""
    return {'type': 'custom:apexcharts-card', 'header': {'show': True, 'title': STARTS_TITLE},
            'graph_span': '7d', 'span': {'end': 'day'}, 'update_interval': '1min',
            'apex_config': {'chart': {'height': 270, 'toolbar': {'show': False}},
                            'plotOptions': {'bar': {'columnWidth': '55%', 'borderRadius': 3}},
                            'dataLabels': {'enabled': False}, 'stroke': {'width': 0},
                            'yaxis': {'min': 0, 'decimalsInFloat': 0},
                            'xaxis': {'type': 'datetime', 'labels': {'datetimeUTC': False, 'format': 'dd.MM.'}},
                            'tooltip': {'x': {'format': 'dd.MM.yyyy'}}},
            'series': [{'entity': row['entity'], 'name': row.get('name', row['entity']),
                        'type': 'column', 'color': COLORS[i % len(COLORS)], 'float_precision': 0,
                        'data_generator': "return (entity.attributes.daily_starts || []).slice().reverse().map(d => [new Date(d.date + 'T12:00:00').getTime(), d.starts === null || d.starts === undefined ? null : Number(d.starts)]);"}
                       for i, row in enumerate(rows)]}


def starts_note(rows):
    sources = repr([row['entity'] for row in rows])
    return {'type': 'markdown', 'title': 'Einschaltungen · Messhinweis', 'text_only': True,
            'content': STARTS_MARKER + '\n**Leistungsbasierte Schätzung**, kein direkter Verdichterzähler. '
                       'Kurze Takte zwischen Abfragen können fehlen; heute ist noch nicht abgeschlossen.\n\n'
                       '{% set ns = namespace(days=[]) %}{% for source in ' + sources + ' %}'
                       '{% for d in state_attr(source, "daily_starts") or [] %}'
                       '{% if d.partial and d.date not in ns.days %}{% set ns.days = ns.days + [d.date] %}'
                       '{% endif %}{% endfor %}{% endfor %}{% if ns.days %}'
                       '**Teilweise erfasste Tage (Mindestzahlen):** {{ ns.days | sort | join(", ") }}.{% endif %}'}


def modernize_dashboard(hass, config, registry, owners=None):
    """Migrate recognized native defaults only; keep personal/custom charts intact."""
    result = deepcopy(config)
    if not hasattr(registry, 'entities'):
        return result
    apex = apex_available(hass)
    records = registry.entities
    def owned(ident):
        entry = records.get(ident)
        return entry is not None and entry.platform == DOMAIN and (owners is None or entry.config_entry_id in owners)
    def uid(row):
        return records[row['entity']].unique_id
    def unit(row):
        state = hass.states.get(row['entity'])
        return (state.attributes.get('unit_of_measurement') if state else None) or getattr(records.get(row['entity']), 'unit_of_measurement', None)
    def defaults(view):
        for key in ('cards', 'sections'):
            for child in view.get(key, []):
                yield child
                yield from defaults(child)
    for view in result.get('views', []):
        existing = list(defaults(view))
        # A custom Apex version of a default is authoritative, even if the
        # resource collection is temporarily unavailable during startup.
        custom = [c for c in existing if c.get('type') == 'custom:apexcharts-card']
        def replace(container):
            for key in ('cards', 'sections'):
                if key not in container:
                    continue
                updated = []
                for c in container[key]:
                    title = chart_title(c)
                    ids = entity_ids(c)
                    rows = [r if isinstance(r, dict) else {'entity': r} for r in c.get('entities', [])] if isinstance(c.get('entities'), list) else []
                    managed = bool(ids) and all(owned(i) for i in ids)
                    water_title = title and any(t in title for t in ('Puffer · Panasonic / ESPHome', 'Puffertemperaturen', 'Vorlauf / Rücklauf'))
                    if c.get('type') == 'custom:apexcharts-card' and water_title and ids and any(owned(i) for i in ids):
                        probe_rows = [{k: s[k] for k in ('entity', 'name', 'color') if k in s} for s in c['series']]
                        if all(unit(r) in ('°C', '°F') for r in probe_rows) and not any(s.get('data_generator') or s.get('transform') or s.get('offset') or s.get('attribute') for s in c['series']):
                            # Recognized water panels gain the requested measured
                            # range band; personal power/COP/custom charts stay intact.
                            span = c.get('graph_span', '24h')
                            hours = int(span[:-1]) * (24 if span.endswith('d') else 1) if span[:-1].isdigit() and span[-1:] in ('h', 'd') else 24
                            band = chart(hass, registry, title, probe_rows, hours, band=True)
                            if band.get('type') == 'statistics-graph':
                                if 'grid_options' in c:
                                    band['grid_options'] = deepcopy(c['grid_options'])
                                updated.append(band)
                                continue
                    if c.get('type') == 'markdown' and c.get('title') == 'Einschaltungen pro Tag' and c.get('content', '').startswith(STARTS_MARKER) and apex:
                        starts = [{'entity': e.entity_id, 'name': e.name or e.original_name or e.entity_id}
                                  for e in records.values() if owned(e.entity_id) and e.unique_id.endswith('|starts_today')
                                  and repr(e.entity_id) in c.get('content', '')
                                  and not getattr(e, 'disabled', False) and not getattr(e, 'hidden', False)]
                        starts.sort(key=lambda r:r['entity'])
                        if starts:
                            if not any(chart_title(x) == STARTS_TITLE for x in custom):
                                updated.append(starts_chart(starts))
                            updated.append(starts_note(starts))
                            continue
                    if c.get('type') == 'history-graph' and managed and title in POWER_TITLES:
                        # The runtime view owns this plot; do not repeat it in Energy.
                        if view.get('path') == 'energy' and any(v.get('path') == 'runtime' for v in result['views']):
                            continue
                        for thermal, label in ((False, 'Elektrische Leistung'), (True, 'Thermische Leistung')):
                            selected = [r for r in rows if unit(r) in ('W', 'kW') and
                                        (any(t in (uid(r) + ' ' + r.get('name', '')).casefold() for t in ('generatedpower', 'thermisch', 'thermal', 'wärme')) == thermal)]
                            units = [r for r in selected if '|summary:unit:' in uid(r)]
                            covered = {records[r['entity']].config_entry_id for r in units}
                            selected = [r for r in selected if r in units or records[r['entity']].config_entry_id not in covered]
                            # Native cards cannot normalize mixed W/kW on one axis.
                            groups = [selected] if apex else [[r for r in selected if unit(r) == u] for u in ('kW', 'W')]
                            for group in groups:
                                if group:
                                    name = label + (' · ' + unit(group[0]) if not apex else '')
                                    if not any(set(entity_ids(x)) == {r['entity'] for r in group} for x in custom):
                                        updated.append(chart(hass, registry, name, group, c.get('hours_to_show', 24), apex=apex))
                        continue
                    if c.get('type') == 'history-graph' and managed and title == 'Temperaturverlauf':
                        groups = {}
                        for row in rows:
                            u, label = unit(row), row.get('name', '')
                            if u not in ('°C', '°F', 'K'):
                                continue
                            identity = uid(row)
                            if ':waterDelta|' in identity or 'ΔT' in label:
                                group = 'Vorlauf − Rücklauf · ΔT' if ':waterDelta|' in identity else 'Puffer · Temperaturspreizung'
                            elif any(t in label.casefold() for t in ('außen', 'aussen', 'outdoor')):
                                group = 'Außentemperatur'
                            else:
                                # Equipment identity also separates units after renaming.
                                group = label.split(' · ')[0] if ' · ' in label else 'Wassertemperaturen'
                            groups.setdefault((group, u), []).append(row)
                        for (label, u), selected in groups.items():
                            if u in ('°C', '°F') and any('Vorlauf' in r.get('name', '') for r in selected) and any('Rücklauf' in r.get('name', '') for r in selected):
                                label += ' · Vorlauf / Rücklauf'
                            # At most two probe/flow curves per panel.
                            for i in range(0, len(selected), 2):
                                batch = selected[i:i + 2]
                                if not any(set(entity_ids(x)) == {r['entity'] for r in batch} for x in custom):
                                    updated.append(chart(hass, registry, label + (f' · {i // 2 + 1}' if len(selected) > 2 else ''), batch,
                                                         c.get('hours_to_show', 24), apex=apex,
                                                         band=u in ('°C', '°F') and label != 'Außentemperatur'))
                        continue
                    if c.get('type') == 'history-graph' and managed and title == 'Wasserdruck · 24 Stunden':
                        if not any(set(entity_ids(x)) == set(ids) for x in custom):
                            updated.append(chart(hass, registry, title, rows, c.get('hours_to_show', 24), apex=apex))
                        continue
                    replace(c)
                    updated.append(c)
                container[key] = updated
        replace(view)
        # Only exact duplicate generated cards: ranges/options and personal cards matter.
        seen = []
        for container in [view] + view.get('sections', []):
            if 'cards' not in container:
                continue
            kept = []
            for c in container['cards']:
                if c in seen and entity_ids(c) and all(owned(i) for i in entity_ids(c)):
                    continue
                seen.append(c)
                kept.append(c)
            container['cards'] = kept
    return result
