# CS1 HundredTiles regression tests

Set the three game reference paths from the [CS1 build instructions](../../codemod/CS1/README.md). From the repository root, build the offline viewer and generate a 100-tile archive with the production map writer.

```powershell
npm --prefix dev/CSLModernMapRenderer/viewer ci
npm --prefix dev/CSLModernMapRenderer/viewer run build
$fixtureDir = Join-Path $env:TEMP "csl-hundred-tiles"
dotnet run --project tests/cs1-hundred-tiles -c Release -- $fixtureDir
$env:CS1_HUNDRED_TILES_FIXTURE = Join-Path $fixtureDir "hundred-tiles.cmm"
python -m pytest tests/renderer/cs1_native.py -k hundred_tiles
```

For the separate archive compatibility checks, set `CS1_CMM11_FIXTURE_DIR` and `CS1_CMM12_FIXTURE_DIR` to the original CS1 sample directories and run `python -m pytest tests/renderer/cs1_native.py -k cross_language`. Both directories need `native-city.cmm` and `native-pending-satellite.cmm`. Version 1.1 also needs `legacy-city.cmm.gz` and accepts `native-satellite.cmm` for the satellite sample.
