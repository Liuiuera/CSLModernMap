using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;

namespace CSLModernMapWinUI;

internal sealed partial class ExportWindow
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

    private async Task SendPhoneAsync()
    {
        if (_latestResultPath is not { } path || _latestResultFormat != "HTML" || _busy) return;
        try
        {
            var addresses = PhoneAddresses().Distinct().ToList();
            var network = new ComboBox { HorizontalAlignment = HorizontalAlignment.Stretch };
            foreach (var address in addresses) network.Items.Add(address);
#if DEBUG
            addresses.Add(IPAddress.Loopback.ToString());
            network.Items.Add(UiLanguage.Text("Phone_Emulator") + " · 10.0.2.2");
#endif
            if (addresses.Count == 0)
            {
                ShowFailure(new InvalidOperationException(UiLanguage.Text("Phone_NoNetwork")));
                return;
            }
            network.SelectedIndex = 0;
            var qr = new Image { Width = 248, Height = 248, Visibility = Visibility.Collapsed };
            var progress = new ProgressBar { Maximum = 1, Visibility = Visibility.Collapsed };
            var status = new TextBlock { TextWrapping = TextWrapping.Wrap };
            var start = new Button { Content = UiLanguage.Text("Phone_Create"), HorizontalAlignment = HorizontalAlignment.Stretch };
            var dialog = new ContentDialog {
                XamlRoot = XamlRoot, Title = UiLanguage.Text("Phone_Send"), CloseButtonText = UiLanguage.Text("Phone_Close"),
                Content = new StackPanel { Spacing = 10, Children = {
                    new TextBlock { Text = Path.GetFileName(path), FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap },
                    new TextBlock { Text = UiLanguage.Text("Phone_Hint"), TextWrapping = TextWrapping.Wrap },
                    network, qr, progress, status, start
                }}
            };
            using var closed = new CancellationTokenSource();
            Task active = Task.CompletedTask;
            start.Click += (_, _) => active = TransferAsync();
            try { await dialog.ShowAsync(); }
            finally { closed.Cancel(); await active; }

            async Task TransferAsync()
            {
                network.IsEnabled = start.IsEnabled = false;
                var address = addresses[network.SelectedIndex];
                status.Text = UiLanguage.Text("Phone_Preparing");
                progress.IsIndeterminate = true;
                progress.Visibility = Visibility.Visible;
                start.Visibility = Visibility.Collapsed;
                try
                {
                    var info = await _engine.RequestAsync("startPhoneShare", new { path, address });
                    using var stream = new MemoryStream(info.GetProperty("qr").GetBytesFromBase64());
                    var image = new BitmapImage();
                    await image.SetSourceAsync(stream.AsRandomAccessStream());
                    qr.Source = image;
                    progress.IsIndeterminate = false;
                    progress.Visibility = Visibility.Collapsed;
                    while (!closed.IsCancellationRequested)
                    {
                        var state = info.GetProperty("state").GetString();
                        qr.Visibility = Visible(state == "waiting");
                        if (state == "waiting")
                            status.Text = UiLanguage.Format("Phone_Wait", info.GetProperty("size").GetInt64() / 1048576.0,
                                info.GetProperty("seconds").GetInt32());
                        else if (state == "sending")
                        {
                            progress.Visibility = Visibility.Visible;
                            progress.Value = (double)info.GetProperty("bytes").GetInt64() / info.GetProperty("size").GetInt64();
                            status.Text = UiLanguage.Text("Phone_Send") + $" · {progress.Value:P0}";
                        }
                        else
                        {
                            status.Text = UiLanguage.Text(state switch {
                                "sent" => "Phone_Sent", "expired" => "Phone_Expired", _ => "Phone_Failed"
                            });
                            break;
                        }
                        await Task.Delay(state == "waiting" ? 1000 : 450, closed.Token);
                        info = await _engine.RequestAsync("phoneShareStatus", cancellation: closed.Token);
                    }
                }
                catch (OperationCanceledException) when (closed.IsCancellationRequested) { }
                catch (Exception error) { status.Text = error.Message; }
                finally
                {
                    await _engine.RequestAsync("stopPhoneShare", new { });
                    qr.Visibility = progress.Visibility = Visibility.Collapsed;
                    qr.Source = null;
                    network.IsEnabled = start.IsEnabled = true;
                    start.Visibility = Visibility.Visible;
                }
            }
        }
        catch (Exception error) { ShowFailure(error); }
    }
}
