# Map grid recovery checks

Run without game DLLs using .NET 10:

```sh
dotnet run --project tests/cs1-map-grid-recovery -- /tmp/cmm-grid-fixtures
```

The harness uses the production capture, mapper and writer. It checks the standard 81-tile layout, the confirmed 100-tile layout, and fallback to 81 tiles for patch counts 0, 99 and 144. It checks terrain and water samples and writes CMM archives containing roads and a building.
