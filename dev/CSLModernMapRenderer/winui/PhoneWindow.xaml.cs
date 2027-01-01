using System.Text.Json;
using Microsoft.UI.Xaml.Automation;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;

namespace CSLModernMapWinUI;

internal sealed partial class PhoneWindow : UserControl
{
    private sealed record PhoneNetwork(string Address, int PrefixLength);

    private static IEnumerable<PhoneNetwork> PhoneAddresses()
    {
        foreach (var adapter in NetworkInterface.GetAllNetworkInterfaces()
            .Where(a => a.OperationalStatus == OperationalStatus.Up)
            .OrderByDescending(a => a.NetworkInterfaceType is NetworkInterfaceType.Ethernet or NetworkInterfaceType.Wireless80211)
            .ThenBy(a => a.NetworkInterfaceType is NetworkInterfaceType.Tunnel or NetworkInterfaceType.Loopback))
        {
            if (adapter.NetworkInterfaceType is NetworkInterfaceType.Tunnel or NetworkInterfaceType.Loopback) continue;
            var identity = (adapter.Name + " " + adapter.Description).ToLowerInvariant();
            if (identity.Contains("hyper-v") || identity.Contains("wsl") || identity.Contains("virtual")
                || identity.Contains("vmware") || identity.Contains("virtualbox") || identity.Contains("vpn")
                || identity.Contains("wireguard") || identity.Contains("tap") || identity.Contains("tunneling"))
                continue;
            foreach (var unicast in adapter.GetIPProperties().UnicastAddresses)
            {
                if (unicast.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                var ip = unicast.Address.GetAddressBytes();
                if (ip[0] == 10 || ip[0] == 192 && ip[1] == 168 || ip[0] == 172 && ip[1] is >= 16 and <= 31)
                    yield return new(unicast.Address.ToString(), unicast.PrefixLength);
            }
        }
    }

    private readonly EditorWindow _window;
    private readonly EngineClient _engine;
    private readonly int _epoch;
    private readonly Button _close;
    private CancellationTokenSource? _transfer;
    private Task _active = Task.CompletedTask;
    private readonly CancellationTokenSource _lifetime = new();
    private Task<string>? _preparing;
    private readonly string? _sourcePath;
    private string? _savedPath;
    private bool _closing, _refreshing;
    private static string Label(string name) => UiLanguage.Text("Phone_" + name);

    internal PhoneWindow(Window owner, EngineClient engine, int epoch, string? path = null, string? city = null)
    {
        InitializeComponent();
        _engine = engine;
        _epoch = epoch;
        _sourcePath = path;
        City.Text = city ?? Path.GetFileNameWithoutExtension(path) ?? "";
        _window = new(Label("Send"), "file-export", 504, 476, translucent: true, owner: owner, modal: true)
            { ActionsRightAligned = true };
        _window.SetBody(this);
        _close = _window.AddAction(Label("Close"), async () =>
        {
            if (InstallPage.Visibility == Visibility.Visible) ShowInstall(false);
            else await _window.RequestCloseAsync();
        });
        _window.CanCloseAsync = async () =>
        {
            _closing = true;
            _lifetime.Cancel();
            _transfer?.Cancel();
            await _active;
            if (_preparing is { } pending)
            {
                try { await pending; }
                catch (Exception) { } // The save or transfer action handles export errors.
            }
            _lifetime.Dispose();
            return true;
        };
        Install.Content = InstallTitle.Text = Label("Install");
        InstallGuide.Text = Label("InstallGuide");
        Install.Click += (_, _) => ShowInstall(true);
        Retry.Content = Label("Retry");
        Retry.Click += (_, _) => RefreshNetwork();
        SaveHtml.Content = Label("SaveHtml");
        SaveHtml.Click += async (_, _) => await SaveAsync();
        OpenFolder.Content = UiLanguage.Text("Preview_OpenFolder");
        OpenFolder.Click += async (_, _) =>
        {
            try { await Windows.System.Launcher.LaunchFolderPathAsync(Path.GetDirectoryName(_savedPath!)!); }
            catch (Exception error) { SaveStatus.Text = error.Message; }
        };
        Advanced.Header = Label("Network");
        AutomationProperties.SetName(Network, Label("Network"));
        var refresh = UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_AEE8874341");
        AutomationProperties.SetName(Refresh, refresh);
        ToolTipService.SetToolTip(Refresh, refresh);
        Refresh.Click += (_, _) => RefreshNetwork();
        Network.SelectionChanged += (_, _) => { if (!_refreshing) Restart(); };
        Loaded += OnLoaded;
    }

    private void OnLoaded(object sender, RoutedEventArgs args)
    {
        Loaded -= OnLoaded;
        RefreshNetwork();
    }

    internal Task ShowAsync() => _window.ShowAsync();

    private void ShowInstall(bool show)
    {
        InstallPage.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        MapPage.Visibility = show ? Visibility.Collapsed : Visibility.Visible;
        _close.Content = Label(show ? "Back" : "Close");
    }

    private void RefreshNetwork()
    {
        var selected = (Network.SelectedItem as ComboBoxItem)?.Tag;
        _refreshing = true;
        Network.Items.Clear();
        try
        {
            foreach (var network in PhoneAddresses().Distinct())
                Network.Items.Add(new ComboBoxItem { Content = network.Address, Tag = network });
#if DEBUG
            Network.Items.Add(new ComboBoxItem { Content = Label("Emulator") + " · 10.0.2.2", Tag = new PhoneNetwork("127.0.0.1", 8) });
#endif
            Network.SelectedItem = Network.Items.OfType<ComboBoxItem>().FirstOrDefault(x => Equals(x.Tag, selected));
            if (Network.SelectedIndex < 0 && Network.Items.Count > 0 &&
                ((ComboBoxItem)Network.Items[0]).Tag is not PhoneNetwork { Address: "127.0.0.1" })
                Network.SelectedIndex = 0;
        }
        catch (NetworkInformationException) { Network.Items.Clear(); }
        finally { _refreshing = false; }
        if (selected == null || !Equals(selected, (Network.SelectedItem as ComboBoxItem)?.Tag)
            || Retry.Visibility == Visibility.Visible) Restart();
    }

    private void Restart()
    {
        if (_closing) return;
        _transfer?.Cancel();
        _transfer = new CancellationTokenSource();
        _active = RunAsync(_active, _transfer, (Network.SelectedItem as ComboBoxItem)?.Tag as PhoneNetwork);
    }

    private void Preparing(string stage = "Preparing")
    {
        Stage.Text = MapStatus.Text = Label(stage);
        Progress.IsIndeterminate = true;
        Progress.Visibility = Visibility.Visible;
    }

    private Task<string> GetHtmlAsync()
    {
        if (_preparing is null || _preparing.IsFaulted || _preparing.IsCanceled)
            _preparing = PrepareAsync(_lifetime.Token);
        return _preparing;
    }

    private async Task SaveAsync()
    {
        SaveHtml.IsEnabled = false;
        SaveStatus.Text = "";
        try
        {
            var picker = new Microsoft.Windows.Storage.Pickers.FileSavePicker(_window.AppWindow.Id)
            {
                SuggestedFileName = string.Concat(City.Text.Select(c => Path.GetInvalidFileNameChars().Contains(c) ? '_' : c)),
                DefaultFileExtension = ".html",
            };
            picker.FileTypeChoices.Add("HTML", new List<string> { ".html" });
            var file = await picker.PickSaveFileAsync();
            if (file is null || _closing) return;
            SaveStatus.Text = Label("Generating");
            var path = await GetHtmlAsync();
            if (_closing) return;
            await Task.Run(() => File.Copy(path, file.Path, overwrite: true));
            _savedPath = file.Path;
            SaveStatus.Text = _savedPath;
            OpenFolder.Visibility = Visibility.Visible;
        }
        catch (OperationCanceledException) when (_closing) { }
        catch (Exception error) { if (!_closing) SaveStatus.Text = error.Message; }
        finally { SaveHtml.IsEnabled = true; }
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
                case "phonePacking": queue.TryEnqueue(() =>
                {
                    if (ready.Task.IsCompleted || token.IsCancellationRequested) return;
                    if (_transfer is not null) Preparing("Packing");
                }); break;
            }
        }

        _engine.EventReceived += Received;
        _engine.Faulted += Failed;
        try
        {
            var result = await _engine.RequestAsync("preparePhoneHtml", new { requestId, documentEpoch = _epoch, context = "normal", sourcePath = _sourcePath });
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

    private async Task RunAsync(Task previous, CancellationTokenSource owner, PhoneNetwork? network)
    {
        var token = owner.Token;
        try
        {
            Install.IsEnabled = network != null;
            Qr.Source = null;
            Starting.IsActive = true;
            Address.Text = "";
            ManualAddress.Visibility = Visibility.Collapsed;
            Code.Visibility = Retry.Visibility = Visibility.Collapsed;
            Details.Text = Environment.MachineName;
            Instruction.Text = Label("Hint");
            Preparing();
            await previous;
            token.ThrowIfCancellationRequested();
            if (network == null)
            {
                Advanced.IsExpanded = true;
                throw new InvalidOperationException(Label("NoNetwork"));
            }
#if DEBUG
            var welcome = await _engine.RequestAsync("openPhoneShare", new { address = network.Address, prefix = network.PrefixLength, debugApk = true });
#else
            var welcome = await _engine.RequestAsync("openPhoneShare", new { address = network.Address, prefix = network.PrefixLength });
#endif
            using var stream = new MemoryStream(welcome.GetProperty("qr").GetBytesFromBase64());
            var image = new BitmapImage();
            await image.SetSourceAsync(stream.AsRandomAccessStream());
            token.ThrowIfCancellationRequested();
            Starting.IsActive = false;
            Qr.Source = image;
            Address.Text = welcome.GetProperty("url").GetString();
            var fallback = welcome.GetProperty("fallback").GetBoolean();
            var address = welcome.GetProperty("address").GetString();
            if (_preparing?.IsCompletedSuccessfully != true)
            {
                Network.IsEnabled = Refresh.IsEnabled = false;
                Preparing("Generating");
            }
            var path = await GetHtmlAsync().WaitAsync(token);
            token.ThrowIfCancellationRequested();
            var info = await _engine.RequestAsync("startPhoneShare", new { path });
            token.ThrowIfCancellationRequested();
            City.Text = info.GetProperty("city").GetString();
            Code.Text = info.GetProperty("code").GetString()!.Insert(3, " ");
            ManualAddress.Text = string.Format(Label(fallback ? "FallbackAddress" : "ManualAddress"), address);
            ManualAddress.Visibility = Visibility.Visible;
            var size = info.GetProperty("size").GetInt64() / 1048576d;
            Details.Text = $"{Environment.MachineName}  ·  {size:N1} MB";
            Progress.IsIndeterminate = false;
            while (true)
            {
                var state = info.GetProperty("state").GetString();
                var sending = state == "sending";
                Code.Visibility = sending ? Visibility.Collapsed : Visibility.Visible;
                Progress.Visibility = sending ? Visibility.Visible : Visibility.Collapsed;
                Network.IsEnabled = Refresh.IsEnabled = !sending;
                Progress.Value = 100d * info.GetProperty("bytes").GetInt64() / info.GetProperty("size").GetInt64();
                Stage.Text = state switch
                {
                    "waiting" => Label("Waiting"),
                    "sending" => $"{Label("Send")}  {Progress.Value:F0}%",
                    "sent" => Label("Sent"),
                    "failed" => Label("Failed"),
                    _ => throw new InvalidOperationException(Label("NoNetwork"))
                };
                Instruction.Text = Label(sending ? "Hint" : fallback ? "ManualConnect" : "Connect");
                MapStatus.Text = sending ? Stage.Text : $"{City.Text}  ·  {Code.Text}";
                await Task.Delay(500, token);
                info = await _engine.RequestAsync("phoneShareStatus", cancellation: token);
                token.ThrowIfCancellationRequested();
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        catch (Exception error)
        {
            if (token.IsCancellationRequested) return;
            ShowInstall(false);
            Stage.Text = error.Message;
            Instruction.Text = "";
            Code.Visibility = Progress.Visibility = Visibility.Collapsed;
            ManualAddress.Visibility = Visibility.Collapsed;
            Retry.Visibility = Visibility.Visible;
            Install.IsEnabled = false;
        }
        finally
        {
            try { await _engine.RequestAsync("stopPhoneShare"); }
            catch (Exception error) { StartupTrace.Write(error.Message); }
            if (owner == _transfer)
            {
                _transfer = null;
                Network.IsEnabled = Refresh.IsEnabled = true;
            }
            owner.Dispose();
        }
    }
}

public sealed partial class MainWindow
{
    private async Task ShowPhoneAsync()
    {
        if (_phoneTip is not null) _phoneTip.IsOpen = false;
        await FlushContextWritesAsync();
        await new PhoneWindow(this, _engine, _engineDocumentEpoch,
            city: _snapshot.GetProperty("cityInfo").GetProperty("name").GetString()).ShowAsync();
    }
}
