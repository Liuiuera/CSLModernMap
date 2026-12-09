# Map grid recovery checks

Run without game DLLs using .NET 10:

```sh
dotnet run --project tests/cs1-map-grid-recovery -- /tmp/cmm-grid-fixtures
CS1_UNKNOWN_GRID_FIXTURE=/tmp/cmm-grid-fixtures/unknown-grid-99.cmm python -m pytest tests/renderer/test_cs1_hundred_tiles.py -k unknown
```

The project compiles the production grid, snapshot, mapper and archive writer. Only the game-owned water cell and road surface capture types are substituted. It checks valid 81/100 layouts and unavailable 0/99/144 layouts, with real CMM archive output retaining an outer road and building. Game coroutine and satellite camera behavior still require the game environment; unknown grids are rejected by the existing satellite-only recovery boundary before camera changes.
