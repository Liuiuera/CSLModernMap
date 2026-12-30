using Colossal.UI.Binding;
using Game;
using Game.SceneFlow;
using Game.UI;
using UnityEngine.Scripting;

namespace CSLModernMap.Systems
{
    public sealed partial class WhatsNew : UISystemBase
    {
        private const string Group = "CSLModernMap";
        // 版本号必须与日志匹配，避免补丁版重复显示旧内容。
        internal const string MessageKey = "CSLModernMap.UI.WhatsNew." + Mod.ModVersion;
        private static bool s_CheckedThisSession;
        private static ValueBinding<string> s_Version;

        internal static bool HasNotes =>
            GameManager.instance.localizationManager.activeDictionary.TryGetValue(MessageKey, out var text)
            && !string.IsNullOrWhiteSpace(text);

        [Preserve]
        protected override void OnCreate()
        {
            base.OnCreate();
            s_Version = new ValueBinding<string>(Group, "whatsNew", "");
            AddBinding(s_Version);
            AddBinding(new TriggerBinding<bool>(Group, "closeWhatsNew", Close));
        }

        protected override void OnDestroy()
        {
            s_Version = null;
            base.OnDestroy();
        }

        [Preserve]
        protected override void OnUpdate()
        {
            base.OnUpdate();
            if (s_CheckedThisSession) return;
            var game = GameManager.instance;
            if (game.gameMode != GameMode.Game || game.state != GameManager.State.WorldReady ||
                game.userInterface?.overlayBindings?.currentlyActiveScreen != OverlayScreen.None ||
                MapExportUISystem.IsExportBusy) return;

            s_CheckedThisSession = true;
            if (Mod.Settings.ShowUpdateNotes && Mod.Settings.LastReadVersion != Mod.ModVersion)
                Show();
        }

        internal static void Show()
        {
            if (!HasNotes || MapExportUISystem.IsExportBusy) return;
            s_CheckedThisSession = true;
            s_Version.Update(Mod.ModVersion);
        }

        private static void Close(bool acknowledged)
        {
            if (s_Version.value == "") return;
            s_Version.Update("");
            var settings = Mod.Settings;
            if (!acknowledged || settings.LastReadVersion == Mod.ModVersion) return;
            settings.LastReadVersion = Mod.ModVersion;
            settings.ApplyAndSave();
        }
    }
}
