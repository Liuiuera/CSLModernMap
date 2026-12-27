using System;
using System.IO;
using System.Text.RegularExpressions;
using ICSharpCode.SharpZipLib.Zip;
using Newtonsoft.Json.Linq;

namespace CSLModernMap
{
    internal enum TreeOwner : byte { Independent = 0, Road = 1, Building = 2, Other = 3, Unknown = 4 }
    internal enum VegetationKind { Unknown, Tree, Shrub, Grass }
    internal enum TreeForm { Unknown, Broadleaf, Conifer, Palm, Bamboo }

    // One capture buffer shared by CS1 and CS2. Only the populated prefix of each
    // column is written, so callers can allocate before filtering hidden trees.
    internal sealed class CmmTrees
    {
        internal const string Member = "trees.bin";
        private readonly JArray types = new JArray();
        private readonly float[] x, z, y;
        private readonly ushort[] typeIds;
        private readonly byte[] heights, flags;
        internal int Count { get; private set; }

        internal CmmTrees(int capacity)
        {
            x = new float[capacity];
            z = new float[capacity];
            y = new float[capacity];
            typeIds = new ushort[capacity];
            heights = new byte[capacity];
            flags = new byte[capacity];
        }

        internal ushort AddType(string asset, VegetationKind kind, TreeForm form, string foliageColor = null)
        {
            ushort index = checked((ushort)types.Count);
            if (string.IsNullOrEmpty(asset) || asset.Trim().Length == 0)
                throw new InvalidDataException("Missing tree asset name.");
            if (foliageColor != null && !Regex.IsMatch(foliageColor, @"\A#[0-9a-fA-F]{6}\z"))
                throw new InvalidDataException("Expected #RRGGBB foliage color.");
            types.Add(new JObject {
                { "asset", asset }, { "kind", kind.ToString().ToLowerInvariant() },
                { "form", form.ToString().ToLowerInvariant() }, { "foliage_color", foliageColor }
            });
            return index;
        }

        // Some CS2 bushes have growth stages too. Use the component only as a fallback.
        internal ushort AddPlantType(string asset, VegetationKind fallback = VegetationKind.Unknown)
        {
            if (asset == "Umbrella Thorn" || asset == "Flame Tree")
                return AddType(asset, VegetationKind.Tree, TreeForm.Broadleaf);

            // Split names such as mp9-TallGrassClustervnl and Tree3variant once per prefab.
            string words = Regex.Replace(asset, @"(?<=[a-z])(?=[A-Z])|[\W_\d]+", " ").ToLowerInvariant();
            VegetationKind kind = fallback;
            TreeForm form = TreeForm.Unknown;
            foreach (string word in words.Split(' '))
            {
                switch (word)
                {
                    case "grass": return AddType(asset, VegetationKind.Grass, TreeForm.Unknown);
                    case "shrub": case "bush": case "hedge":
                        return AddType(asset, VegetationKind.Shrub, TreeForm.Unknown);
                    case "tree": kind = VegetationKind.Tree; break;
                    case "bamboo": form = TreeForm.Bamboo; break;
                    case "palm": form = TreeForm.Palm; break;
                    case "conifer": case "coniferwinter": case "pine": case "spruce": case "fir": case "redwood":
                    case "larch": case "cedar": case "cypress":
                        form = TreeForm.Conifer; break;
                    case "alder": case "beech": case "cottonwood": case "baobab": case "oak": case "birch":
                    case "chestnut": case "linden": case "aspen": case "sycamore": case "maple": case "willow":
                    case "elm": case "poplar": case "apple": case "hickory": case "plane": case "fig": case "olive":
                        form = TreeForm.Broadleaf; break;
                }
            }
            if (form != TreeForm.Unknown) kind = VegetationKind.Tree;
            return AddType(asset, kind, form);
        }

        internal void Add(float worldX, float worldZ, float worldY, ushort typeId,
                          float? heightMeters, TreeOwner owner, bool dead)
        {
            if (!Finite(worldX) || !Finite(worldZ) || !Finite(worldY))
                throw new InvalidDataException("Invalid tree position.");
            if (typeId >= types.Count || owner > TreeOwner.Unknown)
                throw new InvalidDataException("Invalid tree type or owner.");
            byte height = 0;
            if (heightMeters.HasValue)
            {
                float meters = heightMeters.Value;
                if (!Finite(meters) || meters <= 0)
                    throw new InvalidDataException("Invalid tree height.");
                height = meters > 127f ? (byte)255 : (byte)Math.Max(1, (int)(meters * 2 + 0.5f));
            }
            x[Count] = worldX;
            z[Count] = worldZ;
            y[Count] = worldY;
            typeIds[Count] = typeId;
            heights[Count] = height;
            flags[Count] = (byte)((byte)owner | (dead ? 8 : 0));
            Count++;
        }

        private static bool Finite(float value)
        {
            return !float.IsInfinity(value) && !float.IsNaN(value);
        }

        internal JObject Manifest()
        {
            return new JObject {
                { "version", 1 }, { "count", Count }, { "member", Member }, { "types", types }
            };
        }

        internal void Write(ZipOutputStream zip)
        {
            if (!BitConverter.IsLittleEndian) throw new PlatformNotSupportedException("CMM trees require little endian.");
            if (Count > (256 << 20) / 16) throw new InvalidDataException("trees.bin exceeds 256 MiB.");
            zip.SetLevel(1);
            zip.PutNextEntry(new ZipEntry(Member) { IsUnicodeText = true, Size = Count * 16L });
            byte[] buffer = new byte[Math.Min(Count * 4, 65536)];
            WriteColumn(zip, buffer, x, Count * 4);
            WriteColumn(zip, buffer, z, Count * 4);
            WriteColumn(zip, buffer, y, Count * 4);
            WriteColumn(zip, buffer, typeIds, Count * 2);
            zip.Write(heights, 0, Count);
            zip.Write(flags, 0, Count);
            zip.CloseEntry();
        }

        private static void WriteColumn(Stream stream, byte[] buffer, Array data, int bytes)
        {
            for (int offset = 0; offset < bytes; offset += buffer.Length)
            {
                int length = Math.Min(buffer.Length, bytes - offset);
                Buffer.BlockCopy(data, offset, buffer, 0, length);
                stream.Write(buffer, 0, length);
            }
        }
    }
}
