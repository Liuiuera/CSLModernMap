"""旧版 CSLMap XML 的大文本、压缩和错误分类。"""
import gzip

import numpy as np
import pytest

from csmodernmap.cmm import load_document
from csmodernmap.cmm.file_format import MapFileError


@pytest.mark.parametrize("encoding,compressed", [("UTF-16", False), ("UTF-16", True), ("GBK", True), ("Big5", True)])
def test_legacy_xml_section_order_and_signed_terrain(tmp_path, encoding, compressed):
    xml = f"""<?xml version="1.0" encoding="{encoding}"?>
    <CSLExportXML version="4.1">
        <City>河口</City>
        <Segments><Seg id="7" sn="1" en="2" /></Segments>
        <Terrains rows="1" cols="2"><Ter> -64: +32, 128:0 </Ter></Terrains>
        <Nodes><Node id="1"><Pos x="12"/></Node><Node id="2"><Pos x="16"/></Node></Nodes>
    </CSLExportXML>""".encode(encoding)
    path = tmp_path / ("河口.mmap.GZ" if compressed else "河口.mmap")
    path.write_bytes(gzip.compress(xml) if compressed else xml)
    doc = load_document(path)
    assert doc.metadata.origin.source_name == "河口"
    assert [point.x for point in doc.networks[0].geometry.points] == [12, 16]
    np.testing.assert_array_equal(doc.terrain.height.values, [[-1, 2]])
    np.testing.assert_array_equal(doc.terrain.water_depth.values, [[0.5, 0]])


def test_legacy_large_terrain_text(tmp_path):
    # 一个超过 10 MiB 的文本节点，行宽与分块边界不对齐。
    path = tmp_path / "terrain.mmap.gz"
    with gzip.open(path, "wb", compresslevel=1) as stream:
        stream.write(b'<CSLExportXML version="4.1"><Terrains><Ter>')
        for row in range(1081):
            stream.write(b"14500:1024," * 1080 + f"{row * 64}:32".encode())
            if row < 1080:
                stream.write(b",")
        stream.write(b"</Ter></Terrains></CSLExportXML>")
    terrain = load_document(path).terrain
    assert terrain.height.values.shape == (1081, 1081)
    np.testing.assert_array_equal(terrain.height.values[:, -1], np.arange(1081))
    np.testing.assert_array_equal(terrain.height.values[:, :-1], 14500 / 64)
    np.testing.assert_array_equal(terrain.water_depth.values[:, -1], 0.5)
    np.testing.assert_array_equal(terrain.water_depth.values[:, :-1], 16)


@pytest.mark.parametrize("text", [
    "1:2,", "1,2:3:4", "1:2,3:4x", "1:2,3:", "1:2", "1:2,3:4,", "1:2,2147483648:4",
])
def test_invalid_terrain_does_not_silently_truncate(tmp_path, text):
    path = tmp_path / "invalid.mmap"
    path.write_text(f'<CSLExportXML><Terrains rows="1" cols="2"><Ter>{text}</Ter>'
                    '</Terrains></CSLExportXML>', encoding="utf-8")
    with pytest.raises(MapFileError) as exc:
        load_document(path)
    assert exc.value.code == "invalid_terrain"


@pytest.mark.parametrize("data,code", [
    (gzip.compress(b"<CSLExportXML>"), "invalid_xml"),
    (gzip.compress(b'<?xml version="1.0" encoding="unknown-charset"?><City/>'), "invalid_xml"),
    (b"broken", "invalid_gzip"),
    (gzip.compress(b"<CSLExportXML><City/></CSLExportXML>")[:-4], "invalid_gzip"),
])
def test_legacy_xml_gzip_errors(tmp_path, data, code):
    path = tmp_path / "invalid.mmap.gz"
    path.write_bytes(data)
    with pytest.raises(MapFileError) as exc:
        load_document(path)
    assert exc.value.code == code
