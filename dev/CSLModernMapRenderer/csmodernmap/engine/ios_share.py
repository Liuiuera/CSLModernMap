"""Bundle the phone viewer and its installation guide."""
from io import BytesIO
import json
import re

from .._paths import bundle_root
from ..i18n import AVAILABLE_LANGS, has_translation, tr_for


def _assets():
    from PIL import Image
    root = bundle_root() / "resources"
    folder = root / "ios"
    html = (folder / "index.html").read_text("utf-8")
    script = (folder / "app.js").read_text("utf-8")
    keys = set(re.findall(r'data-i18n(?:-aria-label|-title)?="([^"]+)"', html))
    keys.update(re.findall(r"\bt\('([^']+)'", script))
    keys = sorted(keys)
    phone_text = {}
    for language in AVAILABLE_LANGS:
        missing = [key for key in keys if not has_translation(key, language)]
        if missing:
            raise ValueError(f"Missing phone web translations for {language}: {', '.join(missing)}")
        phone_text[language] = {key: tr_for(language, key) for key in keys}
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
