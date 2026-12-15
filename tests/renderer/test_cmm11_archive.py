"""CMM archive compatibility, integrity and satellite placement."""
import io
import json
import zipfile

import numpy as np
import pytest
from PIL import Image

from csmodernmap.cmm.model import MapDocument, dump_json
from csmodernmap.cmm.loader import load_document
from csmodernmap.cmm.archive import read_archive
from csmodernmap.cmm.file_format import MapFileError, read_information


def members(version='cmm1.1'):
    doc = MapDocument.from_dict({}).to_dict()
    doc['schema_version'] = version
    doc['satellite'] = {'world_bounds_xz': [0, 0, 4, 4]}
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    pixels[:2,:2] = [255,0,0]
    pixels[:2,2:] = [0,255,0]
    pixels[2:,:2] = [0,0,255]
    pixels[2:,2:] = [255,255,0]
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format='PNG')
    return {'city.json': json.dumps(doc), 'satellite.png': stream.getvalue()}


def package(path, entries):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return path


@pytest.mark.parametrize('version', ['cmm1.1', 'cmm1.2'])
def test_archive_roundtrip_preserves_image_coordinates_and_edits(tmp_path, version):
    entries = members(version)
    entries['edits.json'] = '{"building_names":{"7":"学校"}}'
    path = package(tmp_path/'city.cmm', entries)
    doc = load_document(path)
    assert doc.schema_version == version
    assert doc._satellite_png == entries['satellite.png']
    assert not any(i.code == 'SCHEMA_VERSION' for i in doc.validate())
    doc.metadata.origin.game = 'cs1'
    saved = tmp_path/'saved.cmm'
    dump_json(doc, saved)
    reread = load_document(saved)
    assert reread.schema_version == version
    assert reread._satellite_info == doc._satellite_info
    assert reread._archive_edits == doc._archive_edits
    assert reread._satellite_png == doc._satellite_png
    with pytest.raises(ValueError, match='preserve'):
        dump_json(doc, tmp_path/'lossy.json')


def test_city_only_archive_and_optional_unknown_member(tmp_path):
    entries = members()
    raw = json.loads(entries['city.json']); raw.pop('satellite')
    path = package(tmp_path/'city.cmm', {'city.json': json.dumps(raw), 'future.txt':'ignored'})
    assert load_document(path)._satellite_png is None


@pytest.mark.parametrize('case', ['missing_city','missing_png','missing_coords','bad_bounds','bad_png','bad_version','bad_metadata'])
def test_archive_integrity_and_optional_image_recovery(tmp_path, case):
    entries = members(); raw = json.loads(entries['city.json'])
    if case == 'missing_city': entries.pop('city.json')
    elif case == 'missing_png': entries.pop('satellite.png')
    elif case == 'missing_coords': raw.pop('satellite')
    elif case == 'bad_bounds': raw['satellite']['world_bounds_xz'] = [0,0,0,4]
    elif case == 'bad_metadata': raw['satellite'] = []
    elif case == 'bad_version': raw['schema_version'] = 'cmm9.0'
    elif case == 'bad_png': entries['satellite.png'] = b'broken'
    if 'city.json' in entries: entries['city.json'] = json.dumps(raw)
    path = package(tmp_path/'invalid.cmm', entries)
    with pytest.raises((ValueError, OSError)):
        read_archive(path)
    if case in {'missing_city', 'bad_version'}:
        with pytest.raises(MapFileError) as caught:
            load_document(path)
        assert caught.value.code == ('unsupported_version' if case == 'bad_version' else 'invalid_cmm')
    else:
        original = path.read_bytes()
        recovered = load_document(path)
        assert recovered._satellite_info is None and recovered._satellite_png is None
        assert any(issue.code == 'READ_SATELLITE_SKIPPED' for issue in recovered.issues)
        notice, = read_information(recovered)
        assert notice and not notice.startswith("gui.")
        assert path.read_bytes() == original


def test_bad_edits_keep_the_city_and_satellite(tmp_path):
    entries = members()
    entries["edits.json"] = "{"
    path = package(tmp_path / "broken-edits.cmm", entries)
    with pytest.raises(ValueError):
        read_archive(path)
    document = load_document(path)
    assert document._archive_edits is None
    assert document._satellite_png == entries["satellite.png"]
    assert any(issue.code == "READ_EDITS_SKIPPED" for issue in document.issues)
    assert len(read_information(document)) == 1


def test_failed_save_keeps_existing_archive(tmp_path, monkeypatch):
    from csmodernmap.cmm import archive

    path = package(tmp_path / "city.cmm", members())
    original = path.read_bytes()
    document = load_document(path)
    monkeypatch.setitem(archive._LIMITS, "city.json", 1)
    with pytest.raises(ValueError, match="size limit"):
        dump_json(document, path)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


def test_image_crc_failure_keeps_city_and_edits(tmp_path):
    import struct
    entries = members()
    entries["edits.json"] = '{"building_names":{"7":"School"}}'
    path = tmp_path / "bad-image-crc.cmm"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
        offset = archive.getinfo("satellite.png").header_offset
    data = bytearray(path.read_bytes())
    name_size, extra_size = struct.unpack_from("<HH", data, offset + 26)
    data[offset + 30 + name_size + extra_size] ^= 1
    path.write_bytes(data)
    recovered = load_document(path)
    assert recovered._archive_edits == {"building_names": {"7": "School"}}
    assert recovered._satellite_info is None
    assert any("CRC" in issue.message for issue in recovered.issues)
    with pytest.raises(ValueError):
        read_archive(path)


def test_duplicate_and_crc_corruption_rejected(tmp_path):
    path = package(tmp_path/'duplicate.cmm', members())
    with pytest.warns(UserWarning):
        with zipfile.ZipFile(path, 'a') as archive:
            archive.writestr('city.json', '{}')
    with pytest.raises(ValueError, match='Duplicate'):
        read_archive(path)
    path = package(tmp_path/'crc.cmm', members())
    data = bytearray(path.read_bytes()); data[50] ^= 255; path.write_bytes(data)
    with pytest.raises(ValueError):
        read_archive(path)


def test_oversized_composite_rejected(tmp_path):
    entries = members()
    stream = io.BytesIO()
    with Image.new('RGB', (8193, 1)) as image:
        image.save(stream, format='PNG')
    entries['satellite.png'] = stream.getvalue()
    with pytest.raises(ValueError):
        read_archive(package(tmp_path/'bad-composite.cmm', entries))


def layered_members(size=4096, target=4096):
    entries = members()
    entries.pop('satellite.png')
    raw = json.loads(entries['city.json'])
    raw['satellite'] = {'world_bounds_xz': [0, 0, 100, 100], 'output_size': target,
                        'layers': {'land': 'satellite/land.png', 'water': 'satellite/water.png'}}
    entries['city.json'] = json.dumps(raw)
    for name, mode, color in [('land', 'RGB', (180, 90, 30)), ('water', 'RGBA', (20, 70, 160, 128))]:
        stream = io.BytesIO()
        with Image.new(mode, (size, size), color) as im: im.save(stream, format='PNG')
        entries[f'satellite/{name}.png'] = stream.getvalue()
    return entries


@pytest.mark.parametrize('case', ['missing', 'dimensions', 'water_mode', 'target', 'path'])
def test_invalid_layered_archive(tmp_path, case):
    entries = layered_members(size=64, target=64)
    raw = json.loads(entries['city.json'])
    if case == 'missing': entries.pop('satellite/water.png')
    elif case == 'target': raw['satellite']['output_size'] = 8193
    elif case == 'path': raw['satellite']['layers']['land'] = '../land.png'
    else:
        stream = io.BytesIO()
        with Image.new('RGB' if case == 'water_mode' else 'RGBA', (64, 64) if case == 'water_mode' else (32,32)) as image:
            image.save(stream, format='PNG')
        entries['satellite/water.png'] = stream.getvalue()
    entries['city.json'] = json.dumps(raw)
    path = package(tmp_path/'bad.cmm', entries)
    with pytest.raises(ValueError): read_archive(path)
    assert not load_document(path)._satellite_layers
