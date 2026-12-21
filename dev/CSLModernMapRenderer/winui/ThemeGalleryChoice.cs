// 定义主题图库中的可选项。
using Microsoft.UI.Xaml.Media.Imaging;

namespace CSLModernMapWinUI;

internal readonly record struct ThemeGalleryItem(string Id, string Name, string? PreviewId, string Group, string GalleryName)
{
    public static ThemeGalleryItem Read(System.Text.Json.JsonElement theme) => new(
        theme.GetProperty("id").GetString()!, theme.GetProperty("name").GetString()!, theme.GetProperty("preview").GetString(),
        theme.GetProperty("group").GetString()!, theme.GetProperty("galleryName").GetString()!);
}

public sealed class ThemeGalleryChoice
{
    internal ThemeGalleryChoice(ThemeGalleryItem item)
    {
        Item = item;
        var previewId = item.PreviewId;
        if (previewId is not null)
        {
            bool external = previewId.StartsWith("file:", StringComparison.OrdinalIgnoreCase);
            var uri = external ? new Uri(previewId)
                : previewId == "satellite" ? new Uri("ms-appx:///Assets/Themes/satellite.png")
                : new Uri(Path.Combine(AppContext.BaseDirectory, "Assets", "Themes", $"{previewId}.pdf"));
            if (PreviewImages.IsVectorThumbnail(uri))
            {
                Preview = new BitmapImage();
                VectorPreviewError = LoadVectorPreviewAsync(uri, Preview, external ? 608 : 304);
            }
            else
            {
                Preview = new BitmapImage { CreateOptions = uri.IsFile ? BitmapCreateOptions.IgnoreImageCache : BitmapCreateOptions.None,
                    UriSource = uri };
            }
        }
    }

    internal ThemeGalleryItem Item { get; }
    public string Id => Item.Id;
    public string Name => Item.Name;
    public string Group => Item.Group;
    public string GalleryName => Item.GalleryName;
    public string Category => GroupTitle(Group);
    internal static int GroupOrder(string group) => group switch { "light" => 0, "dark" => 1, _ => 2 };
    internal static string GroupTitle(string group) => UiLanguage.Text(group switch {
        "light" => "MainWindow_File_BuildFileMenu_AA0819DFC4",
        "dark" => "MainWindow_File_BuildFileMenu_A6B75D0680",
        _ => "ThemeEditor_Personal"
    });
    public BitmapImage? Preview { get; }
    internal Task<string?>? VectorPreviewError { get; }

    private static async Task<string?> LoadVectorPreviewAsync(Uri uri, BitmapImage bitmap, int edge)
    {
        try
        {
            await PreviewImages.LoadVectorThumbnailAsync(uri, bitmap, edge);
            return null;
        }
        catch (Exception error)
        {
            return error.Message;
        }
    }

}
