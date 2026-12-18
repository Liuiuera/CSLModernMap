"""连接 WinUI 进程边界上的 POI 映射编辑操作。"""
from __future__ import annotations
from pathlib import Path
from . import i18n
from ._paths import icons_library_dir
from .services.poi.direct_mapping import (
    LIBRARIES, bundled_path, clear_cache, entry_key, game_for,
    icon_files, load_mapping, localized_entry_name, save_mapping, user_path,
    document_warnings, read_editor_mapping,
)


def document_entries(document) -> tuple[dict,list[str]]:
    result={};warnings=[]
    if document is None:return result,warnings
    game=game_for(document)
    # 同类别沿用最后一条建筑名称，保留首次出现的类别顺序。
    categories = {b.category_id: b for b in document.buildings if b.category_id}
    for native_id, building in categories.items():
        key=entry_key(game,native_id)
        names={building.category_locale:building.category_name} if building.category_name and building.category_locale else {}
        result[key]={'game':game,'id':native_id,'names':names,'source':'current document',
                     'icons':{library:'' for library in LIBRARIES},'display':True}
    for stop in document.stops:
        native_id='stop:'+str(getattr(stop.kind,'value',stop.kind)).lower()
        result.setdefault(entry_key(game,native_id),{'game':game,'id':native_id,'names':{},'source':'current document',
                     'icons':{library:'' for library in LIBRARIES},'display':True})
    for park in document.districts:
        if str(getattr(park.kind,'value',park.kind))!='PARK_ZONE':continue
        native_id='park:'+(park.source_raw or str(getattr(park.zone_kind,'value',park.zone_kind)))
        result.setdefault(entry_key(game,native_id),{'game':game,'id':native_id,'names':{},'source':'current document',
                     'icons':{library:'' for library in LIBRARIES},'display':True})
    warnings.extend(document_warnings(document))
    return result,warnings


class PoiEditorBridge:
    def __init__(self, backend) -> None:
        self.backend=backend
        self.entries = None
        self.defaults = None
        self.mapping_path=bundled_path()
        self.override_path=Path(getattr(backend,'poi_mapping_override',user_path()))
        if self.override_path.suffix.lower()!='.json':
            self.override_path=self.override_path.with_name('poi_direct_mapping.json')

    def _add_document(self, entries):
        current, warnings = document_entries(getattr(self.backend, 'document', None))
        for key, entry in current.items():
            entries.setdefault(key, entry)
        return warnings

    def read(self, contents=None) -> dict:
        clear_cache()
        if contents is None:
            contents = {self.mapping_path: self.mapping_path.read_bytes()}
            if self.override_path != self.mapping_path and self.override_path.is_file():
                contents[self.override_path] = self.override_path.read_bytes()
        available = {library: icon_files(library) for library in LIBRARIES}
        defaults, entries = read_editor_mapping(
            self.mapping_path, self.override_path, available, contents)
        warnings = self._add_document(entries)
        self.entries = entries
        self.defaults = defaults
        libraries={}
        for library in LIBRARIES:
            directory=icons_library_dir(library)
            libraries[library]=[{'file':filename,'name':item['name'],'url':(directory/filename).as_uri()}
                                for filename,item in available[library].items()]
        language=i18n.LANG
        rows={}
        for key,entry in entries.items():
            title=localized_entry_name(entry, language) or entry['id']
            default=defaults.get(key)
            rows[key] = {
                'game': entry['game'], 'id': entry['id'], 'name': title,
                'names': dict(entry['names']), 'icons': dict(entry['icons']),
                'display': entry['display'],
                'default': {
                    'icons': dict(default['icons']) if default else {library: '' for library in LIBRARIES},
                    'display': default['display'] if default else True,
                },
            }
        return {'entries': rows, 'libraries': libraries, 'warnings': warnings}

    def _validated(self,changes):
        if not isinstance(changes,dict):raise ValueError('映射修改必须是对象')
        if self.entries is None:
            entries = load_mapping(self.override_path).copy()
            self._add_document(entries)
        else:
            entries = self.entries.copy()
        available={library:icon_files(library) for library in LIBRARIES}
        for key,fields in changes.items():
            if key not in entries:raise ValueError(f'未知游戏条目：{key}')
            if not isinstance(fields,dict) or set(fields)!={'icons','display'}:
                raise ValueError(f'映射字段不完整：{key}')
            icons=fields['icons']
            if not isinstance(icons,dict) or set(icons)!=set(LIBRARIES):raise ValueError(f'必须提供 CSLModernMap 图库：{key}')
            for library,filename in icons.items():
                if not isinstance(filename,str) or (filename and filename not in available[library]):raise ValueError(f'未知图片：{library}/{filename}')
            if type(fields['display']) is not bool:raise ValueError(f'显示开关必须为布尔值：{key}')
            entries[key]={**entries[key], 'icons':dict(icons),'display':fields['display']}
        return entries

    def validate(self,changes) -> list:
        self._validated(changes)
        return []

    def save(self,changes) -> int:
        entries=self._validated(changes)
        if changes:
            if self.override_path == self.mapping_path:
                raise ValueError('不能覆盖内置图标映射')
            defaults = self.defaults if self.defaults is not None else load_mapping(defaults=True)
            overrides = {}
            for key, entry in entries.items():
                # 只比较编辑器允许修改的字段，旧版全量文件中的名称、来源不应锁定默认映射。
                default = defaults.get(key)
                if default is not None:
                    if entry['icons'] == default['icons'] and entry['display'] == default['display']:
                        continue
                elif entry.get('source') == 'current document' and entry['display'] and not any(entry['icons'].values()):
                    continue
                overrides[key] = entry
            save_mapping(overrides, self.override_path)
            self.backend.poi_mapping_saved()
        return len(changes)
