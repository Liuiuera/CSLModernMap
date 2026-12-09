using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Graphics;

namespace CSLModernMapWinUI;

internal sealed class StartupGamePrompt
{
    private readonly Window _window = new() { Title = "CSLModernMap" };
    private readonly DispatcherTimer _timer = new() { Interval = TimeSpan.FromSeconds(2) };
    private readonly TaskCompletionSource<bool> _decision = new(TaskCreationOptions.RunContinuationsAsynchronously);

    internal bool IsClosed { get; private set; }

    internal Task<bool> WaitAsync()
    {
        var status = new TextBlock
        {
            Text = UiLanguage.Text("StartupGame_Waiting"),
            TextWrapping = TextWrapping.Wrap,
        };
        var proceed = new Button { Content = UiLanguage.Text("StartupGame_OpenNow") };
        var cancel = new Button { Content = UiLanguage.Text("StartupGame_Cancel") };
        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8, Children = { proceed, cancel } };
        var panel = new StackPanel { Padding = new Thickness(24), Spacing = 16, VerticalAlignment = VerticalAlignment.Center,
            Children = { status, actions } };
        var root = new ScrollViewer { Content = panel };

        void Finish(bool start)
        {
            if (!_decision.TrySetResult(start)) return;
            _timer.Stop();
            if (start)
            {
                status.Text = UiLanguage.Text("MainWindow_xaml_InitializeAsync_656C56EE98");
                actions.Visibility = Visibility.Collapsed;
            }
            else if (!IsClosed) _window.Close();
        }

        void CheckGame()
        {
            if (!GameProcess.IsRunning()) Finish(true);
        }

        _timer.Tick += (_, _) => CheckGame();
        proceed.Click += (_, _) => Finish(true);
        cancel.Click += (_, _) => Finish(false);
        _window.Closed += (_, _) =>
        {
            IsClosed = true;
            Finish(false);
        };

        async void ShowAdvice(object sender, RoutedEventArgs args)
        {
            root.Loaded -= ShowAdvice;
            try
            {
                var scale = root.XamlRoot.RasterizationScale;
                var appWindow = _window.AppWindow;
                var workArea = DisplayArea.GetFromWindowId(appWindow.Id, DisplayAreaFallback.Primary).WorkArea;
                appWindow.Resize(new SizeInt32(
                    (int)Math.Min(540 * scale, workArea.Width), (int)Math.Min(320 * scale, workArea.Height)));
                var advice = new ContentDialog
                {
                    XamlRoot = root.XamlRoot,
                    Title = UiLanguage.Text("StartupGame_Title"),
                    Content = new TextBlock { Text = UiLanguage.Text("StartupGame_Advice"), TextWrapping = TextWrapping.Wrap },
                    PrimaryButtonText = UiLanguage.Text("StartupGame_Continue"),
                    CloseButtonText = UiLanguage.Text("StartupGame_Defer"),
                    DefaultButton = ContentDialogButton.Close,
                };
                void DeferOnClose(AppWindow sender, AppWindowClosingEventArgs closing)
                {
                    closing.Cancel = true;
                    advice.Hide();
                }

                appWindow.Closing += DeferOnClose;
                ContentDialogResult choice;
                try { choice = await advice.ShowAsync(); }
                finally { appWindow.Closing -= DeferOnClose; }

                if (IsClosed || _decision.Task.IsCompleted) return;
                if (choice == ContentDialogResult.Primary) Finish(true);
                else
                {
                    _timer.Start();
                    CheckGame();
                }
            }
            catch (Exception error)
            {
                StartupTrace.Write("Startup game advice skipped: " + error);
                if (!IsClosed) Finish(true);
            }
        }

        root.Loaded += ShowAdvice;
        _window.Content = root;
        _window.Activate();
        return _decision.Task;
    }

    internal void Close() => _window.Close();
}
