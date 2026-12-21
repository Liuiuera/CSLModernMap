"""Write the single-page PDF used for desktop map thumbnails."""
from zlib import compress

from PIL import ImageColor


def _rgb(color):
    return " ".join(f"{channel / 255:.4f}" for channel in ImageColor.getrgb(color)[:3])


def _path(points):
    x, y = points[0]
    lines = [f"{x:.1f} {y:.1f} m"]
    lines.extend(f"{x:.1f} {y:.1f} l" for x, y in points[1:])
    return "\n".join(lines)


def _stream(data, attributes=b""):
    packed = compress(data)
    return (b"<< /Filter /FlateDecode /Length %d %s >>\nstream\n" % (len(packed), attributes)
            + packed + b"\nendstream")


class ThumbnailPage:
    def __init__(self, width, height, background=None, *, color="#ffffff"):
        self.width, self.height = width, height
        self.background = background
        self.commands = [f"1 0 0 -1 0 {height} cm"]
        if background is None:
            self.commands.append(f"{_rgb(color)} rg 0 0 {width} {height} re f")
        else:
            self.commands.append(f"q {width} 0 0 {-height} 0 {height} cm /Background Do Q")

    def fill_path(self, path, color, *, border=None, width=0):
        """Paint a PDF path that can contain curves and rectangles."""
        if border is None:
            self.commands.append(f"{_rgb(color)} rg {path} f")
        else:
            self.commands.append(f"{_rgb(color)} rg {_rgb(border)} RG {width:g} w 2 j {path} B")

    def stroke_path(self, path, color, width):
        self.commands.append(f"{_rgb(color)} RG {width:g} w 1 J 1 j {path} S")

    def fill(self, polygons, color, *, border=None, width=0):
        self.commands.append(f"{_rgb(color)} rg")
        if border is not None and width > 0:
            self.commands.append(f"{_rgb(border)} RG {width:.2f} w")
            operator = "B*"
        else:
            operator = "f*"
        for rings in polygons:
            self.commands.extend(f"{_path(ring)} h" for ring in rings)
            self.commands.append(operator)

    def stroke(self, lines, color, width):
        self.commands.append(f"{_rgb(color)} RG {width:.2f} w 1 J 1 j")
        self.commands.extend(f"{_path(points)} S" for points in lines)

    def encode(self):
        content = _stream("\n".join(self.commands).encode("ascii"))
        resources = b"<< /XObject << /Background 5 0 R >> >>" if self.background is not None else b"<< >>"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources %s /Contents 4 0 R >>"
            % (self.width, self.height, resources),
            content,
        ]
        if self.background is not None:
            image = self.background
            objects.append(_stream(image.tobytes(),
                                   b"/Type /XObject /Subtype /Image /ColorSpace /DeviceRGB /BitsPerComponent 8 "
                                   b"/Interpolate true /Width %d /Height %d" % image.size))
        pdf = bytearray(b"%PDF-1.4\n%\xff\xff\xff\xff\n")
        offsets = [b"0000000000 65535 f \n"]
        for number, data in enumerate(objects, 1):
            offsets.append(b"%010d 00000 n \n" % len(pdf))
            pdf.extend(b"%d 0 obj\n" % number + data + b"\nendobj\n")
        xref = len(pdf)
        pdf.extend(b"xref\n0 %d\n" % len(offsets) + b"".join(offsets))
        pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets), xref))
        return bytes(pdf)
