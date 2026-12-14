// Read only the CMM header needed by the empty view.
#nullable enable

using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text.Json;
using CSLModernMap;

namespace CSLModernMapWinUI;

internal sealed record RecentCmmExport(FileInfo MapFile, string Version)
{
    internal static RecentCmmExport? FindLatest(string registry, Action<string> log)
    {
        var candidates = GameExportDirectories
            .EnumerateRegisteredMaps(registry, log)
            .OrderByDescending(file => file.LastWriteTimeUtc)
            .ThenBy(file => file.FullName, StringComparer.OrdinalIgnoreCase);
        foreach (var file in candidates)
        {
            try { return new RecentCmmExport(file, ReadVersion(file.FullName)); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidDataException or JsonException)
            {
                log($"Cannot read CMM header: {file.FullName}: {error.Message}");
            }
        }
        return null;
    }

    internal static string ReadVersion(string path)
    {
        using var source = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
        Span<byte> signature = stackalloc byte[2];
        source.ReadExactly(signature);
        source.Position = 0;

        if (signature.SequenceEqual("PK"u8))
        {
            using var archive = new ZipArchive(source, ZipArchiveMode.Read);
            using var city = (archive.GetEntry("city.json") ?? throw new InvalidDataException("Missing city.json.")).Open();
            var version = ReadHeader(city);
            if (version is not ("CMM 1.1" or "CMM 1.2"))
                throw new InvalidDataException("CMM ZIP requires schema_version cmm1.1 or cmm1.2.");
            return version;
        }
        if (signature[0] == 0x1f && signature[1] == 0x8b)
        {
            using var city = new GZipStream(source, CompressionMode.Decompress);
            return ReadHeader(city);
        }
        return ReadHeader(source);
    }

    private static string ReadHeader(Stream city)
    {
        var buffer = new byte[16 * 1024];
        int length = city.ReadAtLeast(buffer, buffer.Length, false);
        bool final = length < buffer.Length;
        if (buffer.AsSpan(0, length).StartsWith("\uFEFF"u8))
        {
            length -= 3;
            buffer.AsSpan(3, length).CopyTo(buffer);
        }
        var reader = new Utf8JsonReader(buffer.AsSpan(0, length), final, default);
        string? version = null;
        bool inMetadata = false, hasOrigin = false;
        while (ReadNext(ref reader))
        {
            if (inMetadata && reader.TokenType == JsonTokenType.EndObject && reader.CurrentDepth == 1 && !hasOrigin)
                throw new InvalidDataException("Missing CMM origin.");
            if (reader.TokenType != JsonTokenType.PropertyName) continue;
            if (reader.CurrentDepth == 1)
                inMetadata = reader.ValueTextEquals("metadata"u8);
            if (reader.CurrentDepth == 1 && reader.ValueTextEquals("schema_version"u8))
            {
                if (!ReadNext(ref reader) || reader.TokenType != JsonTokenType.String)
                    throw new InvalidDataException("Invalid CMM schema_version.");
                version = reader.GetString() switch
                {
                    "cmm-v1" => "CMM v1",
                    "cmm1.1" => "CMM 1.1",
                    "cmm1.2" => "CMM 1.2",
                    _ => throw new InvalidDataException("Unsupported CMM schema_version."),
                };
            }
            else if (inMetadata && reader.CurrentDepth == 2 && reader.ValueTextEquals("origin"u8))
            {
                if (!ReadNext(ref reader) || reader.TokenType != JsonTokenType.StartObject)
                    throw new InvalidDataException("Invalid CMM origin.");
                while (ReadNext(ref reader) && reader.CurrentDepth > 2) { }
                hasOrigin = true;
            }
            if (version is not null && hasOrigin) return version;
        }
        throw new InvalidDataException("Missing CMM version or metadata.");

        bool ReadNext(ref Utf8JsonReader reader)
        {
            while (!reader.Read())
            {
                if (reader.IsFinalBlock) return false;
                // Keep only the unfinished token. A large metadata object can span many blocks.
                int consumed = (int)reader.BytesConsumed;
                length -= consumed;
                buffer.AsSpan(consumed, length).CopyTo(buffer);
                if (length == buffer.Length)
                {
                    if (length >= 1024 * 1024) throw new InvalidDataException("CMM header token too large.");
                    Array.Resize(ref buffer, length * 2);
                }
                length += city.ReadAtLeast(buffer.AsSpan(length), buffer.Length - length, false);
                reader = new Utf8JsonReader(buffer.AsSpan(0, length), length < buffer.Length, reader.CurrentState);
            }
            return true;
        }
    }
}
