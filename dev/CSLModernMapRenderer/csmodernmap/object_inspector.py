"""生成对象检查信息并处理限定范围内的样式修改。

渲染属性仅供查看；所有可修改的目标路径都在本模块构造，客户端不能提交任意主题路径。"""
from __future__ import annotations

from copy import deepcopy
import json
import hashlib
import math
import re

from . import i18n
from .ribbon_schema import FIELDS
from .theme_contract import building_inner_lighten, field_default
from .theme_metadata import ROAD_LEVEL_NAMES as LEVELS, ROAD_MODE_NAMES as MODES, describe_theme, ribbon_field_metadata, style_categories
from .services.poi.direct_mapping import load_mapping, localized_entry_name





TYPES = {
    'road': 'ui.object_inspector.catalog.a44c7ba211', 'building': 'ui.object_inspector.catalog.5b46860a8e',
    'poi': 'ui.object_inspector.catalog.9fc7d0cf1d', 'transit_line': 'ui.object_inspector.catalog.3fb4ae5556',
    'transit_station': 'ui.object_inspector.catalog.ed867ccbf0', 'railway': 'ui.object_inspector.catalog.10b329e9a6',
    'district': 'ui.object_inspector.catalog.4f56683e73', 'zone': 'ui.object_inspector.catalog.06f15683dd',
    'water': 'gui.layer.title.water',
}
GROUPS = {'transit': 'ui.object_inspector.catalog.f7ccd76bf8', 'facility': 'ui.object_inspector.catalog.666dd3886c',
          'ordinary': 'ui.object_inspector.catalog.85155a34a5', 'area': 'gui.style_editor.section.zone'}
CATEGORIES = {
    'residential': 'ui.object_inspector.catalog.2a8548b84f', 'commercial': 'ui.object_inspector.catalog.b1c0532855',
    'industrial': 'ui.object_inspector.catalog.af5a323677', 'industry': 'ui.object_inspector.catalog.af5a323677',
    'office': 'ui.object_inspector.catalog.7823428e45', 'hospital': 'ui.object_inspector.catalog.1f6835c0d8',
    'school': 'ui.object_inspector.catalog.dc6e2aafeb', 'university': 'ui.object_inspector.catalog.4513bba543',
    'police': 'ui.object_inspector.catalog.b76daf0239', 'fire': 'ui.object_inspector.catalog.674ddf7793',
    'fire_station': 'ui.object_inspector.catalog.4a91350aa5', 'park': 'ui.object_inspector.catalog.e852dca995',
    'metro': 'ui.object_inspector.catalog.b8466cd555', 'train': 'ui.object_inspector.catalog.97492a0e5d', 'bus': 'ui.object_inspector.catalog.0711877f34',
    'tram': 'ui.object_inspector.catalog.170c9b910c', 'monorail': 'ui.object_inspector.catalog.cf7a18690f',
    'ship': 'ui.object_inspector.catalog.92f0b57fd4', 'ferry': 'ui.object_inspector.catalog.7f48b47270', 'airport': 'ui.object_inspector.catalog.6a5347ac5f',
    'airplane': 'ui.object_inspector.catalog.7f2e47390d', 'cablecar': 'ui.object_inspector.catalog.70b41c7440',
    'trolleybus': 'ui.object_inspector.catalog.358023d968', 'helicopter': 'ui.object_inspector.catalog.341394deda',
    'station': 'ui.object_inspector.catalog.a59fe62777', 'other': 'ui.object_inspector.catalog.d2909f1647',
    'park_zone': 'ui.object_inspector.catalog.3cb53b9c23', 'district': 'ui.object_inspector.catalog.4f56683e73',
    'campus': 'ui.guir_backend.facility_poi_catalog.cf3e1046a3', 'zoo': 'ui.guir_backend.facility_poi_catalog.0fd9e19000',
    'amusement': 'ui.guir_backend.facility_poi_catalog.82be57d9af', 'nature_reserve': 'ui.guir_backend.facility_poi_catalog.b2c3ea6ae5',
    'cargo_harbor': 'ui.guir_backend.facility_poi_catalog.163ee5a292',
}


def readable(value, *, unknown=''):
    value = str(value or '')
    entry = CATEGORIES.get(value.lower()) or MODES.get(value.lower()) or LEVELS.get(value.lower())
    return i18n.tr(entry) if entry else unknown


def read_path(data, path, default=None):
    node = data
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return deepcopy(default)
        node = node[part]
    return deepcopy(node)


def write_path(data, path, value):
    node = data
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = deepcopy(value)


def display_color(value, fallback='#808080'):
    from PIL import ImageColor
    if isinstance(value, dict):
        value = value.get('color', fallback)
    try:
        r, g, b, a = ImageColor.getcolor(str(value), 'RGBA')
        return f'#{r:02X}{g:02X}{b:02X}' + (f'{a:02X}' if a != 255 else '')
    except (TypeError, ValueError):
        return fallback


def _array(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return []
    return value if isinstance(value, list) else []


def settings_revision(backend, style, options):
    values = [backend.theme_stem, style, options, backend.poi_visibility_snapshot()]
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def describe(backend, frame, context='map', options=None, *, style_data=None, for_edit=False):
    """汇总选中对象的只读事实与可编辑样式字段。"""
    if context not in ('map', 'transit'):
        raise ValueError('Unsupported inspector context')
    props = frame.get('properties') or {}
    if not isinstance(props, dict):
        raise ValueError('Object properties must be an object')
    kind = str(frame.get('objectType') or frame.get('styleLayer') or '')
    style = backend.current_style_data() if style_data is None else style_data
    options = options or {}
    sections, bindings, summary = [], {}, []
    used = {'name', 'featureId'}
    type_label = i18n.tr(TYPES[kind]) if kind in TYPES else i18n.tr('ui.object_inspector.describe.efc9ada2bd')
    subtitle = style_label = type_label
    quick_fields = ()
    name = str(props.get('name') or '').strip()
    title = name or i18n.tr('ui.object_inspector.describe.67bee6acfc') + ' ' + type_label
    notice = []

    def fact(key, label, unit='', value=None, kind=None):
        used.add(key)
        value = props.get(key) if value is None else value
        if value is None or value == '':
            return
        if isinstance(value, float):
            value = f'{value:,.1f}'
        elif isinstance(value, bool):
            value = i18n.tr('ui.object_inspector.fact.b5141d3d19') if value else i18n.tr('ui.object_inspector.fact.0c70665b6e')
        summary.append({'label': label, 'value': str(value) + (' ' + unit if unit else ''),
                        'kind': kind or ('color' if key in ('color', 'poiColor') else 'text')})

    def section(key, label, scope, expanded=True):
        result = {'key': key, 'title': label, 'scope': scope, 'expanded': expanded, 'fields': []}
        sections.append(result)
        return result

    def category_fact(label):
        category = str(props.get('category') or '')
        if category.startswith(('cs1::', 'cs2::')):
            entry = load_mapping(backend.poi_mapping_override).get(category)
            value = localized_entry_name(entry, i18n.LANG) if entry else ''
        else:
            value = readable(category, unknown=category if kind == 'building' else '')
        fact('category', i18n.tr(label), value=value)

    def path_field(group, key, label, path, default, field_kind='color', unit='', low=0, high=100):
        value = read_path(style, path, default)
        if field_kind == 'color':
            value = display_color(value)
        bindings[key] = {'path': path, 'default': default}
        group['fields'].append({'key': key, 'label': label, 'kind': field_kind,
                                'value': value, 'unit': unit, 'low': low, 'high': high,
                                'choices': [], 'enabled': True})

    def field(group, key, label=None, unit=''):
        meta = FIELDS[key]
        value = backend.field_value(key, meta.default, style_data=style)
        if meta.kind == 'color':
            value = display_color(value, meta.default)
        bindings[key] = {'viewField' if backend.is_view_field(key) else 'field': key}
        group['fields'].append(dict(ribbon_field_metadata(style, key), key=key, label=label or meta.label,
                                    value=value, unit=unit, enabled=True))

    def names(label_kind, toggle_key):
        group = section('names', i18n.tr('ui.object_inspector.names.c86c040c4c'),
                        i18n.tr('ui.object_inspector.names.2f66a7f608'), False)
        if toggle_key:
            field(group, toggle_key, i18n.tr('ui.object_inspector.names.a98585871c'))
        for attr, label in [('size', i18n.tr('ui.object_inspector.names.f71561b5af')), ('color', i18n.tr('ui.object_inspector.names.f21ef4aba5')),
                            ('outline', i18n.tr('ui.object_inspector.names.3cc1ba50ed')), ('font', i18n.tr('ui.object_inspector.names.078838da42'))]:
            field(group, f'label.{attr}.{label_kind}', label, 'px' if attr == 'size' else '')

    def option_field(group, key, label, default, field_kind='number', unit='', low=0, high=100, choices=None):
        bindings['view.' + key] = {'option': key, 'default': default, 'map': context == 'map'}
        group['fields'].append({'key': 'view.' + key, 'label': label, 'kind': field_kind,
                                'value': options.get(key, default), 'unit': unit,
                                'low': low, 'high': high, 'choices': choices or [], 'enabled': True})

    def visibility_field(group, channel, group_key):
        visibility = backend.poi_visibility_snapshot()
        key = 'visibility.' + channel
        bindings[key] = {'visibility': (channel, group_key)}
        group['fields'].append({'key': key,
                               'label': i18n.tr('ui.object_inspector.visibility_field.a98585871c' if channel == 'names' else 'ui.object_inspector.visibility_field.39e0705286'),
                               'qualifier': i18n.tr(GROUPS[group_key]),
                               'kind': 'toggle', 'value': visibility[channel][group_key],
                               'enabled': channel == 'icons' or visibility['icons'][group_key], 'choices': []})

    layer = {'transit_line': 'metro', 'transit_station': 'metro'}.get(kind, kind)
    theme_section = {'road': 'roads', 'building': 'buildings', 'poi': 'poi_icons', 'metro': 'transports'}.get(layer, layer)
    style_path = theme_section
    building_category = None

    def category_fields(group, category, prefix):
        category_model = style_categories(style, backend.theme_reset_defaults(), category)[category]
        for attr, meta in category_model['fields'].items():
            key = prefix + attr
            bindings[key] = {'path': tuple(meta['path'].split('.')), 'default': meta['resetValue']}
            group['fields'].append(dict(meta, key=key, enabled=True))
        return category

    if kind == 'road':
        level = str(props.get('level') or '').lower()
        mode = str(props.get('mode') or 'ground').lower()
        subtitle = readable(level, unknown=type_label)
        fact('level', i18n.tr('ui.object_inspector.describe.fbe666f1e0'), value=readable(level))
        fact('mode', i18n.tr('ui.object_inspector.describe.44c9e48874'), value=readable(mode))
        chain = int(props.get('segmentCount') or 1) > 1
        fact('physicalWidth', (i18n.tr('ui.object_inspector.describe.c97044edbe') if chain else i18n.tr('ui.object_inspector.describe.81a3bdaa03')), 'm')
        fact('lengthMeters', (i18n.tr('ui.object_inspector.describe.b874b614a7') if chain else i18n.tr('ui.object_inspector.describe.29941bc99d')), 'm')
        if level in LEVELS:
            roads = style.get('roads', {})
            from .road_hierarchy import RoadLevel, road_category_key
            group = section('appearance', i18n.tr(LEVELS[level]), i18n.tr('ui.object_inspector.describe.ae299c3aef'))
            group['qualifier'] = readable(mode)
            style_path = category_fields(group, road_category_key(roads, RoadLevel(level), mode), 'road.')
            style_label = f'{subtitle} · {readable(mode)}' if style_path.endswith(('_elevated', '_tunnel')) else subtitle
            quick_fields = ('road.fill', 'road.border', 'road.line_width')
            used.add('styleKey')
        else:
            notice.append(i18n.tr('ui.object_inspector.describe.747c2ffdcb'))
        names('road', 'road.names')
        group = section('overall', i18n.tr('ui.object_inspector.describe.047fa9d803'), i18n.tr('ui.object_inspector.describe.4c93e617e4'), False)
        for key in ('road.bridge', 'road.tunnel'):
            field(group, key)
    elif kind == 'building':
        from PIL import ImageColor
        from .building_categories import CATEGORIES, category_palette
        from .poi_color import mix_color, poi_contrast, poi_tint_base

        color_category = props.get('outerColorCategory', props.get('colorCategory'))
        category_label = i18n.tr('building.category.' + color_category) if color_category in CATEGORIES else None
        if category_label:
            building_category = color_category
            fact('colorCategory', i18n.tr('building.category.label'), value=category_label, kind='category')
        buildings = style.get('buildings', {})
        mode = backend.field_value('building.color_mode', 'poi', style_data=style)
        override = category_palette(buildings).get(color_category) if mode == 'category' and category_label else None
        default_color = backend.field_value('building.default', '#D8D2C6', style_data=style)
        if override:
            color, source = override, 'building.category.color'
        elif mode == 'uniform':
            color, source = default_color, 'ui.object_inspector.describe.9659c81207'
        elif poi_color := props.get('outerPoiColor', props.get('poiColor')):
            rgb = ImageColor.getcolor(poi_color, 'RGB')
            base = ImageColor.getcolor(poi_tint_base(style), 'RGB')
            color = '#%02X%02X%02X' % mix_color(rgb, 1 - poi_contrast(buildings), base)
            source = 'ui.object_inspector.describe.1a1ef51c8d'
        else:
            color, source = default_color, 'building.category.fallback'
        depth = props.get('innerDepth', 0)
        if depth:
            amount = building_inner_lighten(buildings)
            color = '#%02X%02X%02X' % mix_color(ImageColor.getcolor(color, 'RGB'), 1 - (1 - amount) ** depth)
        fact('colorSource', i18n.tr('ui.object_inspector.describe.dcbc3f5adb'), value=i18n.tr(source))
        fact('poiColor', i18n.tr('ui.object_inspector.describe.4ff1d894c3'), value=display_color(color))
        category_fact('ui.object_inspector.describe.72c55cb5e7')
        fact('height_m', i18n.tr('building.height'), 'm', kind='height')
        fact('base_elevation_m', i18n.tr('building.base_elevation'), 'm', kind='elevation')
        if props.get('groupMemberCount'):
            fact('groupMemberCount', i18n.tr('ui.object_inspector.describe.1d4da9cc30'))
        group = section('appearance', i18n.tr('ui.object_inspector.describe.2b42dd52ee'), i18n.tr('ui.object_inspector.describe.1712bbea62'))
        field(group, 'building.color_mode', i18n.tr('ui.object_inspector.describe.836cbed510'))
        field(group, 'building.default' if mode == 'uniform' else 'building.poi_tint.contrast',
              i18n.tr('ui.object_inspector.describe.711617512b') if mode == 'uniform' else i18n.tr('ui.object_inspector.describe.e55e6f2bac'), '' if mode == 'uniform' else '%')
        if depth:
            path = ('buildings', 'inner_lighten')
            path_field(group, 'building.inner_lighten', i18n.tr('gui.style_editor.field.inner_lighten'),
                       path, field_default(path), 'number', '', 0, 1)
        field(group, 'building.border', i18n.tr('ui.object_inspector.describe.5e3f198ad9'))
        width_path = ('buildings', 'border_width')
        default_width = field_default(width_path)
        path_field(group, 'building.border_width', i18n.tr('ui.object_inspector.describe.a8e3637209'),
                   width_path, default_width, 'number', 'px', 0, 1e300)
        if mode != 'uniform':
            group = section('fallback', i18n.tr('ui.object_inspector.describe.43f6aa3376'), i18n.tr('building.category.fallback_scope'), False)
            field(group, 'building.default', i18n.tr('ui.object_inspector.describe.fbe0108a42'))
        if mode == 'category' and category_label:
            scope = i18n.tr('building.category.scope', category=category_label)
            if color_category == 'unclassified':
                scope += '\n' + i18n.tr('building.category.unknown_notice')
            group = section('building_category', i18n.tr('building.category.selected'), scope)
            sections.insert(0, sections.pop())
            style_path = category_fields(group, f'buildings.category_colors.{color_category}', 'building.category.')
        names('building', None)
        if props.get('parentPoiId') or props.get('groupId'):
            notice.append(i18n.tr('ui.object_inspector.describe.c3cdf137f2'))
    elif kind == 'poi':
        group_key = str(props.get('visibilityGroup') or 'ordinary')
        if group_key not in GROUPS:
            group_key = 'ordinary'
        category_fact('ui.object_inspector.describe.f8febafe49')
        fact('visibilityGroup', i18n.tr('ui.object_inspector.describe.6efd17aac1'), value=i18n.tr(GROUPS[group_key]))
        fact('groupMemberCount', i18n.tr('ui.object_inspector.describe.c3b7111911'))
        quick_fields = ('poi.size', 'poi.name_size')
        visibility = backend.poi_visibility_snapshot()
        group = section('appearance', i18n.tr('ui.object_inspector.describe.bc8600a16e'),
                        i18n.tr('ui.object_inspector.describe.a54fa2904e'))
        field(group, 'poi.size', i18n.tr('ui.object_inspector.describe.7aeb540769'), 'px')
        visibility_field(group, 'names', group_key)
        field(group, 'poi.name_size', i18n.tr('ui.object_inspector.describe.3fbdb548d1'), 'px')
        field(group, 'poi.set', i18n.tr('ui.object_inspector.describe.c8a2d11ead'))
        group = section('names', i18n.tr('ui.object_inspector.describe.bf21786b6a'), i18n.tr('ui.object_inspector.describe.c6c54bf846'), False)
        for key in ('poi.font', 'poi.name_stroke', 'poi.name_stroke_width'):
            field(group, key)
        group = section('visibility', i18n.tr('ui.object_inspector.describe.e3b04e065c'), i18n.tr(GROUPS[group_key]), False)
        visibility_field(group, 'icons', group_key)
        if not visibility['icons'][group_key]:
            notice.append(i18n.tr('ui.object_inspector.describe.f7ec5c27de'))
        if props.get('iconStatus') in ('missing', 'orphan'):
            notice.append(i18n.tr('ui.object_inspector.describe.34cf4e5507'))
    elif kind in ('transit_line', 'transit_station'):
        from .transit import type_def
        transit_type = type_def(str(props.get('kind') or ''))
        if transit_type:
            subtitle = readable(transit_type.key, unknown=type_label)
        fact('kind', i18n.tr('ui.object_inspector.describe.c122178ce4'), value=readable(props.get('kind')))
        if kind == 'transit_line':
            fact('stopCount', i18n.tr('ui.object_inspector.describe.0af2dc2f96'))
            fact('lengthMeters', i18n.tr('ui.object_inspector.describe.614eb9e832'), 'm')
            fact('color', i18n.tr('ui.object_inspector.describe.a76488cf50'))
            group = section('appearance', i18n.tr('ui.object_inspector.describe.1efb861668'), i18n.tr('ui.object_inspector.describe.77007520ba'))
            option_field(group, 'line_width', FIELDS['transport.width'].label, 3, unit='px', high=1e300)
            option_field(group, 'line_label_enabled', i18n.tr('ui.object_inspector.describe.a8a9631df4'), True, 'toggle')
            option_field(group, 'line_label_size', i18n.tr('ui.object_inspector.describe.8b301292a2'),
                         12, unit='px', high=1e300)
            if transit_type:
                from .services.transit.color import type_color
                transport = style.get('transports', {})
                path = ('transports', 'types', transit_type.key)
                style_path = '.'.join(path)
                style_label = subtitle
                width = FIELDS['transport.width']
                path_field(group, 'line.width', width.label, (*path, 'width'),
                           transport.get('width', width.default), 'number', 'px', width.low, width.high)
                path_field(group, 'line.fallback_color', i18n.tr('ui.object_inspector.describe.fbe0108a42'),
                           (*path, 'color'), type_color({}, transit_type.style))
                quick_fields = ('line.width', 'line.fallback_color')
        else:
            fact('servingLineCount', i18n.tr('ui.object_inspector.describe.57baf59886'))
            ids = _array(props.get('servingLineIds'))
            if ids:
                catalog = {str(item['id']): item for item in backend.transit_line_catalog()}
                names_in_service = [catalog.get(str(n), {}).get('name') for n in ids]
                names_in_service = list(dict.fromkeys(name for name in names_in_service if name))
                if names_in_service:
                    fact('servingLineIds', i18n.tr('ui.object_inspector.describe.995f11ecdc'),
                         value='\n'.join(names_in_service[:2]) + (' …' if len(names_in_service) > 2 else ''))
            group = section('appearance', i18n.tr('ui.object_inspector.describe.e5bd2eef37'), i18n.tr('ui.object_inspector.describe.b05f246ac9'))
            option_field(group, 'stations', i18n.tr('gui.metro.show_stations'), True, 'toggle')
            option_field(group, 'station_diameter', FIELDS['transport.diameter'].label, 8,
                         unit='px', low=.000001, high=1e300)
            option_field(group, 'station_name_size', i18n.tr('ui.object_inspector.describe.5910b70e80'),
                         12, unit='px', high=1e300)
            style_path = 'transports.station'
            field(group, 'transport.diameter', i18n.tr('ui.object_inspector.describe.d211657dd1'), 'px')
            path_field(group, 'station.fill', i18n.tr('ui.object_inspector.describe.54f5431ad3'),
                       ('transports', 'station', 'fill'), '#FFFFFF')
            path_field(group, 'station.outline', i18n.tr('ui.object_inspector.describe.5e3f198ad9'),
                       ('transports', 'station', 'outline'), '#3A3F4A')
            quick_fields = ('station.fill', 'station.outline', 'transport.diameter')
            group = section('names', i18n.tr('ui.object_inspector.describe.ac41b1adda'), i18n.tr('ui.object_inspector.describe.f2c5395498'), False)
            for key in ('poi.font', 'poi.name_stroke', 'poi.name_stroke_width'):
                field(group, key)
            group = section('visibility', i18n.tr('ui.object_inspector.describe.4247a9c3ad'), i18n.tr('ui.object_inspector.describe.ac0bf8c3b7'), False)
            option_field(group, 'facilities_enabled', i18n.tr(GROUPS['transit']), True, 'toggle')
    elif kind == 'railway':
        fact('railType', i18n.tr('ui.object_inspector.describe.18202c5a9d'), value=readable(props.get('railType')))
        fact('station', i18n.tr('ui.object_inspector.describe.eccafde326'))
        fact('lengthMeters', i18n.tr('gui.tree.length'), 'm')
        rail_kind = str(props.get('railType') or '').lower()
        if rail_kind in ('train', 'tram', 'metro', 'monorail', 'cablecar'):
            subtitle = style_label = readable(rail_kind)
            quick_fields = ('track.color', 'track.width')
            group = section('appearance', i18n.tr('ui.object_inspector.describe.2cb3f5a066'), i18n.tr('ui.object_inspector.describe.f4017deede'))
            style_path = 'railway.' + rail_kind
            cfg = style.get('railway', {})
            catalog = style_categories(style, backend.theme_reset_defaults(), style_path).get(style_path)
            from .layers.railway_layer import railway_kind_config
            effective = railway_kind_config(cfg, rail_kind)
            width = 'station_width' if props.get('station') else 'width'
            for key, attr, fallback, label_key in (
                ('track.color', 'line', '#C36E69', 'ui.object_inspector.describe.2abba61725'),
                ('track.width', width, effective.get('width', 4.5 if props.get('station') else 2), 'ui.object_inspector.describe.ef34af6177' if props.get('station') else 'ui.object_inspector.describe.e58ee3c2db'),
                ('track.dash', 'dash', '#FFFFFF', 'ui.object_inspector.describe.42a2766d08'),
            ):
                meta = catalog['fields'].get(attr) if catalog else None
                if meta is not None:
                    bindings[key] = {'path': tuple(meta['path'].split('.')), 'default': meta['resetValue']}
                    group['fields'].append(dict(meta, key=key, enabled=True))
                else:
                    path_field(group, key, i18n.tr(label_key), ('railway', rail_kind, attr),
                               effective.get(attr, fallback), 'number' if key == 'track.width' else 'color',
                               'px' if key == 'track.width' else '', high=1e300)
    elif kind == 'water':
        group = section('appearance', type_label, type_label)
        field(group, 'water.color', i18n.tr('ui.object_inspector.describe.54f5431ad3'))
        field(group, 'water.border', i18n.tr('ui.object_inspector.describe.5e3f198ad9'))
        field(group, 'water.width', i18n.tr('ui.object_inspector.describe.a8e3637209'), 'px')
        quick_fields = ('water.color', 'water.border', 'water.width')
    elif kind in ('district', 'zone'):
        from .services.poi.classifier import functional_area_kind
        zone_kind = props.get('zoneKind')
        function = readable(zone_kind) or readable(functional_area_kind(zone_kind))
        subtitle = (function or type_label) if kind == 'zone' else type_label
        fact('kind', i18n.tr('ui.object_inspector.describe.f8ddaae464'), value=readable(props.get('kind')))
        if function:
            fact('zoneKind', i18n.tr('ui.object_inspector.describe.492aa3d50c'), value=function)
        group = section('appearance', i18n.tr('ui.object_inspector.describe.5d2232b103'), i18n.tr('ui.object_inspector.describe.fbd529d0c7') if kind == 'district' else i18n.tr('ui.object_inspector.describe.86a200764b'))
        if kind == 'zone':
            path_field(group, 'zone.fill', i18n.tr('ui.object_inspector.describe.54f5431ad3'), ('zone', 'fill'), '#C8C8C8')
        field(group, kind + '.color', i18n.tr('ui.object_inspector.describe.5e3f198ad9'))
        path_field(group, 'area.width', i18n.tr('ui.object_inspector.describe.a8e3637209'), (kind, 'border_width'), 1, 'number', 'px', 0, 1e300)
        field(group, kind + '.opacity', i18n.tr('ui.object_inspector.describe.6fb3f1e4e4'), '%')
        quick_fields = (kind + '.color', 'area.width', kind + '.opacity')
        if kind == 'zone':
            quick_fields = ('zone.fill', *quick_fields)
        if kind == 'district':
            names('district', 'label.districts')
        else:
            group = section('names', i18n.tr(GROUPS['area']), i18n.tr('ui.object_inspector.describe.86a200764b'))
            visibility_field(group, 'icons', 'area')
            visibility_field(group, 'names', 'area')

    if not sections:
        notice.append(i18n.tr('ui.object_inspector.describe.b6d3e078db'))
    for group in sections:
        group['canReset'] = any('field' in bindings[f['key']] or 'path' in bindings[f['key']] for f in group['fields'])
        for item in group['fields']:
            path = bindings[item['key']].get('path')
            if path and 'path' not in item:
                item['path'] = '.'.join(path)
                metadata = describe_theme(style, values={path: item['value']})[item['path']]
                if metadata['kind'] == item['kind']:
                    for prop in ('step', 'allowAlpha'):
                        if prop in metadata:
                            item[prop] = metadata[prop]
                if style_path == theme_section and len(path) > 2 and path[0] == theme_section:
                    style_path = '.'.join(path[:-1])
    revision = settings_revision(backend, style, options)
    if for_edit:
        return {'sections': sections, 'settingsRevision': revision}, bindings

    # 完整只读事实保持可用，不任意截断。
    technical, details = [], []
    detail_names = {'role': 'ui.object_inspector.describe.9c41525ce4', 'semanticLevel': 'ui.object_inspector.describe.b1349d2cb4',
                    'groupMemberCount': 'ui.object_inspector.describe.c3b7111911', 'groupRootCount': 'ui.object_inspector.describe.9f1de8eaf7',
                    'nameSource': 'ui.object_inspector.describe.e522761331', 'meanHeight': 'ui.object_inspector.describe.abd181271c',
                    'priority': 'ui.object_inspector.describe.4a0788a10b', 'drawName': 'ui.object_inspector.describe.198dd9da2d',
                    'iconStatus': 'ui.object_inspector.describe.fa715dea69',
                    'pathKind': 'ui.object_inspector.describe.cfcef8fa7d', 'poiColor': 'ui.object_inspector.describe.f38d46b4f4'}
    technical_names = {'height_source': 'building.height_source', 'iconKey': 'ui.object_inspector.describe.5e85b1c73c'}
    for key, value in props.items():
        if key == 'name':
            continue
        target = details if key in detail_names and key not in used else technical
        label = detail_names.get(key) or technical_names.get(key)
        target.append({'label': i18n.tr(label) if label else key,
                       'value': json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else
                       i18n.tr('ui.object_inspector.describe.b5141d3d19') if value is True else i18n.tr('ui.object_inspector.describe.0c70665b6e') if value is False else
                       str(value) if value is not None else i18n.tr('ui.object_inspector.describe.756762e293')})
    for key in ('featureId', 'layerId', 'source', 'geometryType'):
        if frame.get(key):
            technical.append({'label': key, 'value': str(frame[key])})
    model = {'objectType': kind, 'title': title, 'typeLabel': type_label, 'summary': summary,
             'notices': notice, 'sections': sections, 'details': details, 'technical': technical,
             'themeSection': theme_section, 'stylePath': style_path, 'settingsRevision': revision}
    if kind == 'building':
        model['buildingCategory'] = building_category
    else:
        model.update(subtitle=subtitle, styleLabel=style_label, quickFields=quick_fields)
        if kind in ('water', 'district', 'zone') and 'areaSquareMeters' in props:
            model['areaSquareMeters'] = props['areaSquareMeters']
        if kind == 'water' and 'shorelineMeters' in props:
            model['shorelineMeters'] = props['shorelineMeters']
    return model, bindings


def validate(field, value):
    kind = field['kind']
    if kind == 'toggle':
        if type(value) is not bool:
            raise ValueError('Expected a boolean')
    elif kind == 'number':
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not field['low'] <= value <= field['high']:
            raise ValueError('Number is outside the supported range')
    elif kind == 'color':
        if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', value):
            raise ValueError('Invalid color')
        if field.get('allowAlpha') is False and len(value) != 7:
            raise ValueError('Category fill requires #RRGGBB')
    elif kind == 'choice':
        if value not in [c['value'] for c in field['choices']]:
            raise ValueError('Unknown choice')
    elif kind == 'font':
        from .fonts import FontPicker
        if not isinstance(value, str) or value not in {item['value'] for item in FontPicker().options}:
            raise ValueError('Unknown font')
    else:
        raise ValueError('Unsupported inspector control')
    return value


def selected_fields(model, bindings, params, reset):
    if reset:
        for section in model['sections']:
            if section['key'] == params.get('group') and section['canReset']:
                return [(field, bindings[field['key']]) for field in section['fields']
                        if 'path' in bindings[field['key']] or 'field' in bindings[field['key']]]
        raise ValueError('Unknown inspector reset group')
    for section in model['sections']:
        for field in section['fields']:
            if field['key'] == params.get('key') and field['enabled']:
                validate(field, params['value'])
                return [(field, bindings[field['key']])]
    raise ValueError('Unavailable inspector field')


def preference_value(backend, binding, options):
    if 'viewField' in binding:
        return backend.field_value(binding['viewField'])
    if 'visibility' in binding:
        channel, group = binding['visibility']
        return backend.poi_visibility_snapshot()[channel][group]
    if 'profile' in binding:
        return read_path(backend.get_poi_profile('preview'), binding['profile'])
    return options.get(binding['option'], binding['default'])


def set_preference(backend, binding, value, options):
    if 'viewField' in binding:
        backend.apply_view_field(binding['viewField'], value)
    elif 'visibility' in binding:
        channel, group = binding['visibility']
        snapshot = backend.poi_visibility_snapshot()
        snapshot[channel][group] = value
        backend.set_poi_visibility_snapshot(snapshot)
    elif 'profile' in binding:
        profile = backend.get_poi_profile('preview')
        write_path(profile, binding['profile'], value)
        backend.set_poi_profile('preview', profile)
    elif binding['map']:
        backend.set_map_transit_option(binding['option'], value)
    else:
        backend.update_transit_options(False, {**options, binding['option']: value})
