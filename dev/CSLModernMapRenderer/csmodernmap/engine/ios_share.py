"""Bundle the phone viewer and its installation guide."""
from functools import cache
from io import BytesIO
import json

from .. import __version__
from .._paths import bundle_root, is_bundled
from ..i18n import AVAILABLE_LANGS, catalog_keys, tr_for


@cache
def phone_release():
    root = bundle_root() if is_bundled() else bundle_root().parents[1]
    return json.loads((root / "version.json").read_text("utf-8"))


@cache
def _assets():
    from PIL import Image
    root = bundle_root() / "resources"
    folder = root / "ios"
    html = (folder / "index.html").read_text("utf-8")
    script = (folder / "app.js").read_text("utf-8")
    keys = sorted(key for key in catalog_keys() if key.startswith("ios."))
    keys.append("gui.about.title")
    release = phone_release()
    html = html.replace("{{version}}", release["ios_version"])
    phone_text = {language: {key: tr_for(language, key) for key in keys} for language in AVAILABLE_LANGS}
    notes = {}
    if release["version"] == __version__:
        notes = {lang: release[f"changenote_{lang}"] for lang in ("zh", "en")}
    script = script.replace("'{{release-notes}}'", json.dumps(notes, ensure_ascii=False).replace("</", "<\\/"))
    script = script.replace("'{{phone-text}}'", json.dumps(phone_text, ensure_ascii=False).replace("</", "<\\/"))
    html = html.replace("{{app.css}}", (folder / "app.css").read_text("utf-8")).replace("{{app.js}}", script)
    html = html.replace("<title>", "<!-- Ionicons 8.1.1\n" +
                        (folder / "IONICONS-LICENSE.txt").read_text("utf-8") + "\n--><title>")
    icons = (folder / "ionicons.json").read_text("utf-8")
    for name, shapes in json.loads(icons).items():
        html = html.replace("{{icon." + name + "}}",
                            '<svg viewBox="0 0 512 512" aria-hidden="true">' + shapes + '</svg>')
    viewer = (folder / "viewer.js").read_text("utf-8").replace("'{{ionicons}}'", icons)
    skin = ("<style>" + (folder / "viewer.css").read_text("utf-8") + "</style>"
            "<script>" + viewer + "</script>")
    html = html.replace("'{{viewer}}'", json.dumps(skin).replace("</", "<\\/"))
    png = BytesIO()
    with Image.open(root / "app.ico") as icon:
        # iOS supplies its own corner mask. Extend the brand blue through the
        # transparent Windows icon margins so the Home Screen is full bleed.
        face = Image.new("RGB", icon.size, "#69B7E6")
        face.paste(icon, mask=icon.getchannel("A"))
        face.resize((180, 180), Image.Resampling.LANCZOS).save(png, "PNG")
    manifest = dict(name="CMM", short_name="CMM", start_url="/", scope="/",
                    display="standalone", icons=[dict(src="/icon.png?v=2", sizes="180x180", type="image/png")])
    guides = {f"/install-{i}.png": ("image/png", (folder / f"install-{i}.png").read_bytes())
              for i in range(1, 5)}
    page = ("text/html; charset=utf-8", html.encode())
    return {**guides, "/install": page, "/": page,
            "/icon.png": ("image/png", png.getvalue()),
            "/manifest.webmanifest": ("application/manifest+json", json.dumps(manifest).encode())}
