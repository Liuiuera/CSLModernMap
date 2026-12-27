// 生成和加载界面预览所需的图像。
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Storage.Streams;
using Windows.Graphics.Imaging;
using Windows.Data.Pdf;

namespace CSLModernMapWinUI;

internal static class PreviewImages
{
    public static async Task<BitmapImage> LoadAsync(string url, int maxEdge = 0)
    {
        var uri = new Uri(url, UriKind.Absolute);
        var bitmap = new BitmapImage();
        if (IsVectorThumbnail(uri))
        {
            await LoadVectorThumbnailAsync(uri, bitmap, maxEdge > 0 ? maxEdge : 1024);
            return bitmap;
        }
        using var file = uri.IsFile ? File.OpenRead(uri.LocalPath) : null;
        using var stream = file?.AsRandomAccessStream()
            ?? await RandomAccessStreamReference.CreateFromUri(uri).OpenReadAsync();
        if (maxEdge > 0)
        {
            var decoder = await BitmapDecoder.CreateAsync(stream);
            var edge = Math.Max(decoder.PixelWidth, decoder.PixelHeight);
            if (edge > maxEdge)
                bitmap.DecodePixelWidth = Math.Max(1, (int)Math.Round(decoder.PixelWidth * (double)maxEdge / edge));
            stream.Seek(0);
        }
        await bitmap.SetSourceAsync(stream);
        return bitmap;
    }

    internal static bool IsVectorThumbnail(Uri uri) =>
        uri.IsFile && Path.GetExtension(uri.LocalPath).Equals(".pdf", StringComparison.OrdinalIgnoreCase);

    internal static async Task LoadVectorThumbnailAsync(Uri uri, BitmapImage bitmap, int edge)
    {
        using var file = File.OpenRead(uri.LocalPath);
        using var source = file.AsRandomAccessStream();
        var document = await PdfDocument.LoadFromStreamAsync(source);
        using var page = document.GetPage(0);
        using var raster = new InMemoryRandomAccessStream();
        var options = new PdfPageRenderOptions { BitmapEncoderId = BitmapEncoder.PngEncoderId };
        if (page.Size.Width >= page.Size.Height) options.DestinationWidth = (uint)edge;
        else options.DestinationHeight = (uint)edge;
        await page.RenderToStreamAsync(raster, options);
        raster.Seek(0);
        await bitmap.SetSourceAsync(raster);
    }
    public static async Task SetAsync(Image image, string url, Func<bool> current, Action<string>? failed = null, Action? loaded = null, int maxEdge = 0)
    {
        try { var bitmap = await LoadAsync(url, maxEdge); if (current()) { image.Source = bitmap; loaded?.Invoke(); } }
        catch (Exception error) { if (current()) failed?.Invoke(error.Message); }
    }
}
