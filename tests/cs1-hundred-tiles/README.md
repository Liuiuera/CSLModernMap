# CS1 HundredTiles regression tests

Set the three game reference paths from the [CS1 build instructions](../../codemod/CS1/README.md). From the repository root, build the offline viewer and generate a 100-tile archive with the production map writer.

```powershell
npm --prefix dev/CSLModernMapRenderer/viewer ci
npm --prefix dev/CSLModernMapRenderer/viewer run build
$fixtureDir = Join-Path $env:TEMP "csl-hundred-tiles"
dotnet run --project tests/cs1-hundred-tiles -c Release -- $fixtureDir
$env:CS1_HUNDRED_TILES_FIXTURE = Join-Path $fixtureDir "hundred-tiles.cmm"
python -m pytest tests/renderer/test_cs1_hundred_tiles.py tests/renderer/test_surface_model.py -k hundred_tiles
```
