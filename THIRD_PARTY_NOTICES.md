# Third-party notices

CSLModernMap includes third-party dependencies and acknowledges implementation references.

See the [game mod notices](codemod/THIRD_PARTY_NOTICES.md) for the components used by the CS1 and CS2 exporters.

## Desktop and rendering dependencies

- Microsoft Edge WebView2 Runtime and SDK assemblies (Windows build): Microsoft license terms shipped by their respective distributors.

## Send to phone

- [Segno](https://github.com/heuer/segno) 1.6.6 by Lars Heuer generates the desktop QR code. Preserve the BSD-3-Clause license supplied in the Python distribution.
- The Android client uses [ZXing Android Embedded](https://github.com/journeyapps/zxing-android-embedded) 4.3.0 and [ZXing Core](https://github.com/zxing/zxing) 3.5.4 under Apache-2.0. The APK includes the license in `assets/THIRD_PARTY_LICENSES.txt`.

## POI icons

The shared POI library under `assets/cn_icons/` includes 150 outlined glyphs from Scott de Jonge's [Map Icons](https://github.com/scottdejonge/Map-Icons), seven project-drawn symbols and one project default marker. The pinned upstream font is declared SIL OFL 1.1; upstream code is MIT. No font binary is bundled. Attribution, pinned source information and license details are preserved in `assets/map_icons_source/THIRD-PARTY.md`. The two retired artwork sets are no longer distributed.

## Geographic export clipping

- Shapely 2.x: Shapely contributors, BSD-3-Clause. https://github.com/shapely/shapely
- GEOS (bundled with Shapely wheels): GEOS contributors, LGPL-2.1-or-later. https://libgeos.org/
- Preserve Shapely distribution metadata, its license files and bundled GEOS notices in standalone packages.

## Embedded Rail Map Painter

- Upstream: https://github.com/railmapgen/rmp
- Pinned tag: `rmp-6.0.18`, commit `401ddafeb869255d10a5b51e3fae1acb34322d57`.
- License: GPL-3.0-only; upstream license: `dev/third_party/rmp/LICENCE`.
- Local changes and build instructions: `dev/third_party/rmp/CSLMM-UPSTREAM.md`.
- The WinUI build bundles local RMP facilities/logo and an offline editor entry.
  The Metro Ribbon's About RMP dialog credits upstream contributors, identifies
  the modified embedded version and provides the software license and original
  bilingual image terms. Exports omit the visible RMP overlay; no subscription
  entitlement is granted or emulated.
- Upstream image terms: `dev/third_party/rmp/RMP-IMAGE-TERMS.txt`, reproduced from
  the pinned `src/components/page-header/terms-and-conditions.tsx`. These include
  attribution recommendations and separate commercial-use/design/font notices;
  do not treat the software GPL as permission for all depicted assets.
- Noto Sans SC 400: Google and contributors, SIL OFL-1.1, supplied by pinned
  `@fontsource/noto-sans-sc` 5.3.1. Original upstream public fonts are excluded.
- Bundled npm dependency versions and license files are collected by
  `tools/renderer/build_rmp_editor.py` into `Assets/Rmp/licenses`.

## WinUI native ribbon

- RibbonSpace.WinUI / RibbonSpace.Core 1.1.0: copyright 2026 Wiesław Šoltés, MIT.
- Upstream: https://github.com/wieslawsoltes/RibbonSpace
- Full license: `LICENSES/RibbonSpace-MIT.txt`, bundled as `Assets/Licenses/RibbonSpace-MIT.txt`.
- Microsoft.Graphics.Win2D 1.4.0: used for the WinUI text and icon samples.
- Upstream source and MIT notice: https://github.com/microsoft/Win2D. The notice is bundled as `Assets/Licenses/Win2D-MIT.txt`.
- The native viewer requires no commercial ribbon license key.

## Tabler Icons and Fluent UI System Icons

- Tabler Icons CSS identifies version 2.47.0; copyright 2020–2023 Paweł Kuna; MIT.
- Font, CSS and generated Ribbon artwork: `dev/CSLModernMapRenderer/resources/fonts/` and `winui/Assets/Ribbon/`.
- License: `dev/CSLModernMapRenderer/resources/fonts/Tabler-LICENSE.txt`.
- Upstream: https://github.com/tabler/tabler-icons/tree/v2.47.0
- Fluent UI System Icons: copyright Microsoft Corporation; MIT. License: `dev/CSLModernMapRenderer/resources/icons/fluent/LICENSE.txt`.

## Web preview and labels

- MapLibre GL JS 6.21.0: BSD-3-Clause; https://github.com/maplibre/maplibre-gl-js . The preview build collects installed production dependency notices into `THIRD_PARTY_LICENSES.txt`, also embedded into exported HTML.
- The generated transit-label layout includes PScript 0.8.1 runtime helpers (BSD-2-Clause). See [the bundled license](dev/CSLModernMapRenderer/viewer/PScript-LICENSE.txt).
- i18next: MIT; notice: `dev/CSLModernMapRenderer/viewer/public/I18NEXT_LICENSE.txt`.
- Vellum label implementation: copyright 2026 Sebastian Enrique Vargas Pizango; MIT; notice: `dev/CSLModernMapRenderer/viewer/public/VELLUM_LICENSE.txt`.
- Runtime dependency versions are pinned by the viewer's `package-lock.json`.

## Python engine

Runtime dependencies are declared in `dev/CSLModernMapRenderer/requirements.txt`: Pillow (HPND), NumPy (BSD-3-Clause), PyYAML (MIT), msgspec (BSD-3-Clause), aggdraw (HPND), contourpy (BSD-3-Clause) and Shapely (BSD-3-Clause). Python itself uses the PSF license. These summaries do not replace each installed distribution's notices. The Windows runtime pins msgspec. Audit the frozen build and its native libraries before binary distribution.

### msgspec 0.23.0

https://github.com/msgspec/msgspec

```text
Copyright (c) 2021, Jim Crist-Harif
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
  may be used to endorse or promote products derived from this software
  without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Offline map controls

The viewer embeds selected SVG shapes, with outer SVG wrappers removed, from
[Microsoft Fluent System Icons](https://github.com/microsoft/fluentui-system-icons) 1.1.348 (MIT),
[Google Material Design Icons](https://github.com/google/material-design-icons) via @material-design-icons/svg 0.14.15 (Apache 2.0)
and [Ionicons](https://github.com/ionic-team/ionicons) 8.1.1 (MIT).
See dev/CSLModernMapRenderer/viewer/MAP_ICONS_LICENSES.txt and
dev/CSLModernMapRenderer/resources/ios/IONICONS-LICENSE.txt.
The subsets are generated by tools/renderer/map_icons.py. No remote font is required.
