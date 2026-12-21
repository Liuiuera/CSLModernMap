using System;
using System.IO;
using System.Text;
using ICSharpCode.SharpZipLib.Zip;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace CSLModernMap.Exporter
{
    internal static class CmmWriter
    {
        public static string Write(JObject document, string path, ExportProgress progress = null,
            Dictionary<string, byte[]> satelliteLayers = null, int satelliteOutputSize = 0, CmmTrees trees = null)
        {
            path = Path.GetFullPath(path);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var members = new JObject();
            if (satelliteLayers != null)
            {
                foreach (string name in satelliteLayers.Keys) members[name] = "satellite/" + name + ".png";
                JToken tiles = document["extensions"]["map_tile_grid"];
                double x = (double)tiles["origin"][0], z = (double)tiles["origin"][1], size = (double)tiles["tile_size_m"];
                JArray bounds = new JArray(x, z, x + (int)tiles["columns"] * size, z + (int)tiles["rows"] * size);
                document["satellite"] = new JObject { { "world_bounds_xz", bounds },
                    { "output_size", satelliteOutputSize }, { "layers", members } };
            }
            CmmArchive.Write(path, replace: true, zip =>
            {
                byte[] city;
                if (trees != null) document.Add("trees", trees.Manifest());
                try { city = Encoding.UTF8.GetBytes(document.ToString(Formatting.None)); }
                finally { if (trees != null) document.Remove("trees"); }
                zip.PutNextEntry(new ZipEntry("city.json") { IsUnicodeText = true, Size = city.Length });
                zip.Write(city, 0, city.Length);
                zip.CloseEntry();
                if (trees != null) trees.Write(zip);
                ExportStages.Report(progress, satelliteLayers == null ? 98 : 88, "EXPORT_PROGRESS_WRITING");
                if (satelliteLayers != null)
                {
                    int written = 0;
                    foreach (var layer in satelliteLayers)
                    {
                        CmmArchive.WritePng(zip, (string)members[layer.Key], layer.Value);
                        ExportStages.Report(progress, 88 + 10 * ++written / satelliteLayers.Count, "EXPORT_PROGRESS_WRITING");
                    }
                }
            });
            ExportStages.Report(progress, 100, "EXPORT_PROGRESS_READY");
            return path;
        }
    }
}
