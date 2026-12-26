using System.Text.Json;
using Microsoft.UI.Xaml.Automation;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;

namespace CSLModernMapWinUI;

internal sealed partial class PhoneWindow : UserControl
{
    private static IEnumerable<string> PhoneAddresses()
    {
        foreach (var adapter in NetworkInterface.GetAllNetworkInterfaces()
            .Where(a => a.OperationalStatus == OperationalStatus.Up)
            .OrderByDescending(a => a.NetworkInterfaceType == NetworkInterfaceType.Wireless80211))
        {
            foreach (var unicast in adapter.GetIPProperties().UnicastAddresses)
            {
                if (unicast.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                var ip = unicast.Address.GetAddressBytes();
                if (ip[0] == 10 || ip[0] == 192 && ip[1] == 168 || ip[0] == 172 && ip[1] is >= 16 and <= 31)
                    yield return unicast.Address.ToString();
            }
        }
    }

    private readonly EditorWindow _window;
    private readonly EngineClient _engine;
    private readonly int _epoch;
    private CancellationTokenSource? _transfer;
    private readonly Button _cancel;
    private Task _active = Task.CompletedTask;
    private string? _path;
    private readonly string _mapName;

    internal PhoneWindow(Window owner, EngineClient engine, int epoch, string? path = null, string? city = null)
    {
        InitializeComponent();
        _engine = engine;
        _epoch = epoch;
        _path = path;
        _mapName = city ?? Path.GetFileName(path) ?? "";
        _window = new(UiLanguage.Text("Phone_Send"), "file-export", 780, 610,
            translucent: true, owner: owner, modal: true) { ActionsRightAligned = true };
        _window.SetBody(this);
        _cancel = _window.AddAction(UiLanguage.Text("MainWindow_xaml_BuildRibbon_537D17F1C5"), async () =>
        {
            _transfer?.Cancel();
            await _active;
        });
        _cancel.Visibility = Visibility.Collapsed;
        _window.AddAction(UiLanguage.Text("Phone_Close"), () => _window.RequestCloseAsync());
        _window.CanCloseAsync = async () =>
        {
            _transfer?.Cancel();
            await _active;
            return true;
        };
        CreateApk.Content = UiLanguage.Text("Phone_CreateApk");
        CreateCode.Content = UiLanguage.Text("Phone_Create");
        IosStatus.Text = UiLanguage.Text("Phone_IosPending");
        Hint.Text = UiLanguage.Text("Phone_Hint");
        AutomationProperties.SetName(Network, UiLanguage.Text("Phone_Network"));
        AutomationProperties.SetName(Refresh, UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_AEE8874341"));
        ToolTipService.SetToolTip(Refresh, UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_AEE8874341"));
        Refresh.Click += (_, _) => RefreshNetwork();
        CreateApk.Click += (_, _) => _active = TransferAsync(install: true);
        CreateCode.Click += (_, _) => _active = TransferAsync();
        PlatformChoice.SelectionChanged += (_, _) => UpdatePlatform();
        UpdatePlatform();
    }

    internal async Task ShowAsync()
    {
        try { await _window.ShowAsync(); }
        finally
        {
            _transfer?.Cancel();
            await _active;
        }
    }

    private void UpdatePlatform()
    {
        var ios = PlatformChoice.SelectedIndex == 1;
        SetupTitle.Text = UiLanguage.Text(ios ? "Phone_Shortcut" : "Phone_Install");
        SetupGuide.Text = UiLanguage.Text(ios ? "Phone_ShortcutGuide" : "Phone_InstallGuide");
        SetupIcon.Glyph = ios ? "\uE71B" : "\uE896";
        SetupStatus.Text = UiLanguage.Text(ios ? "Phone_ShortcutPending" : "Phone_AndroidVersion");
        SendTitle.Text = UiLanguage.Text("Phone_Map");
        SendGuide.Text = UiLanguage.Text(ios ? "Phone_IosGuide" : "Phone_AndroidGuide");
        MapName.Text = _mapName;
        MapName.Visibility = !ios && MapName.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        NetworkPanel.Visibility = CreateApk.Visibility = CreateCode.Visibility = ios ? Visibility.Collapsed : Visibility.Visible;
        IosStatus.Visibility = ios ? Visibility.Visible : Visibility.Collapsed;
        if (ios) Status.Text = "";
        else RefreshNetwork();
    }

    private void RefreshNetwork()
    {
        Network.Items.Clear();
        try
        {
            foreach (var address in PhoneAddresses().Distinct())
                Network.Items.Add(new ComboBoxItem { Content = address, Tag = address });
#if DEBUG
            Network.Items.Add(new ComboBoxItem { Content = UiLanguage.Text("Phone_Emulator") + " · 10.0.2.2", Tag = "127.0.0.1" });
#endif
            if (Network.Items.Count > 0) Network.SelectedIndex = 0;
            Status.Text = Network.Items.Count == 0 ? UiLanguage.Text("Phone_NoNetwork") : "";
        }
        catch (NetworkInformationException error) { Status.Text = error.Message; }
        CreateApk.IsEnabled = CreateCode.IsEnabled = Network.SelectedIndex >= 0;
    }

    // 复用浏览器预览的临时 HTML，只领取本次导出结果，不启动浏览器。
    private async Task<string> PrepareAsync(CancellationToken token)
    {
        var requestId = Guid.NewGuid().ToString("N");
        var ready = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        var queue = DispatcherQueue;
        void Failed(TaskError error) => ready.TrySetException(error);
        void Received(string name, JsonElement value)
        {
            if (!value.TryGetProperty("requestId", out var id) || id.ValueKind != JsonValueKind.String || id.GetString() != requestId) return;
            switch (name)
            {
                case "exportDone": ready.TrySetResult(value.GetProperty("path").GetString()!); break;
                case "error": Failed(TaskError.FromPayload(value)); break;
                case "exportCancelled": ready.TrySetCanceled(); break;
                case "progress": queue.TryEnqueue(() =>
                {
                    if (ready.Task.IsCompleted || token.IsCancellationRequested) return;
                    Progress.IsIndeterminate = false;
                    Progress.Value = value.GetProperty("percent").GetDouble();
                }); break;
            }
        }

        _engine.EventReceived += Received;
        _engine.Faulted += Failed;
        try
        {
            var result = await _engine.RequestAsync("openBrowserPreview", new { requestId, documentEpoch = _epoch, context = "normal" });
            if (!result.GetProperty("started").GetBoolean())
                throw new InvalidOperationException(UiLanguage.Text("MainWindow_Status_CompilePreviewAsync_2A55669135"));
            return await ready.Task.WaitAsync(token);
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            await _engine.RequestAsync("cancel", new { exportRequestId = requestId });
            throw;
        }
        finally
        {
            _engine.EventReceived -= Received;
            _engine.Faulted -= Failed;
        }
    }

    private async Task TransferAsync(bool install = false)
    {
        // 从安装码直接切换到地图码时，先等原服务关闭。
        var previous = _active;
        _transfer?.Cancel();
        using var transfer = _transfer = new CancellationTokenSource();
        var token = transfer.Token;
        var address = (string)((ComboBoxItem)Network.SelectedItem).Tag;
        var message = install ? SetupStatus : Status;
        var qr = install ? ApkQr : Qr;
        PlatformChoice.IsEnabled = false;
        NetworkPanel.Visibility = CreateApk.Visibility = Visibility.Collapsed;
        _cancel.Visibility = Visibility.Visible;
        SetupStatus.Text = UiLanguage.Text("Phone_AndroidVersion");
        Status.Text = "";
        if (!install)
        {
            CreateCode.Visibility = Visibility.Collapsed;
            Status.Text = UiLanguage.Text("Phone_Preparing");
            Progress.IsIndeterminate = true;
            Progress.Visibility = Visibility.Visible;
        }
        try
        {
            await previous;
            token.ThrowIfCancellationRequested();
            if (!install) _path ??= await PrepareAsync(token);
            token.ThrowIfCancellationRequested();
            try
            {
                var info = install
                    ? await _engine.RequestAsync("startApkShare", new { address })
                    : await _engine.RequestAsync("startPhoneShare", new { path = _path, address });
                using var stream = new MemoryStream(info.GetProperty("qr").GetBytesFromBase64());
                var image = new BitmapImage();
                await image.SetSourceAsync(stream.AsRandomAccessStream());
                token.ThrowIfCancellationRequested();
                qr.Source = image;
                if (install) SetupIcon.Visibility = Visibility.Collapsed;
                Progress.IsIndeterminate = false;
                Progress.Visibility = Visibility.Collapsed;
                await MonitorAsync(info, qr, message, token);
            }
            finally { await _engine.RequestAsync("stopPhoneShare"); }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            message.Text = install ? UiLanguage.Text("Phone_AndroidVersion") : "";
        }
        catch (Exception error) { message.Text = error.Message; }
        finally
        {
            qr.Visibility = Visibility.Collapsed;
            qr.Source = null;
            SetupIcon.Visibility = Visibility.Visible;
            if (_transfer == transfer)
            {
                _transfer = null;
                PlatformChoice.IsEnabled = true;
                NetworkPanel.Visibility = CreateApk.Visibility = CreateCode.Visibility = Visibility.Visible;
                _cancel.Visibility = Progress.Visibility = Visibility.Collapsed;
            }
        }
    }

    private async Task MonitorAsync(JsonElement info, Image qr, TextBlock message, CancellationToken token)
    {
        while (true)
        {
            token.ThrowIfCancellationRequested();
            var state = info.GetProperty("state").GetString();
            qr.Visibility = state == "waiting" ? Visibility.Visible : Visibility.Collapsed;
            if (state == "waiting")
                message.Text = UiLanguage.Format("Phone_Wait", info.GetProperty("size").GetInt64() / 1048576.0,
                    info.GetProperty("seconds").GetInt32());
            else if (state == "sending")
            {
                Progress.Visibility = Visibility.Visible;
                Progress.Value = 100.0 * info.GetProperty("bytes").GetInt64() / info.GetProperty("size").GetInt64();
                message.Text = UiLanguage.Text("Phone_Send") + $" · {Progress.Value / 100:P0}";
            }
            else
            {
                message.Text = UiLanguage.Text(state switch {
                    "sent" => "Phone_Sent", "expired" => "Phone_Expired", _ => "Phone_Failed"
                });
                break;
            }
            await Task.Delay(state == "waiting" ? 1000 : 450, token);
            info = await _engine.RequestAsync("phoneShareStatus", cancellation: token);
        }
    }
}

public sealed partial class MainWindow
{
    private async Task ShowPhoneAsync()
    {
        await FlushContextWritesAsync();
        await new PhoneWindow(this, _engine, _engineDocumentEpoch,
            city: _snapshot.GetProperty("cityInfo").GetProperty("name").GetString()).ShowAsync();
    }
}
