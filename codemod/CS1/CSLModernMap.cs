using System;
using System.Collections.Generic;
using System.Resources;
using AlgernonCommons;
using AlgernonCommons.Notifications;
using AlgernonCommons.XML;
using ColossalFramework.Globalization;
using CSLModernMap.Config;
using ICities;

namespace CSLModernMap
{
    public class CSLModernMap : OptionsMod<global::CSLModernMap.UI.CSLModernMapOptionsPanel>, IUserMod
    {
        public const string MOD_VERSION = "6.7.5";

        // Content Manager cannot initialize AlgernonCommons while enumerating plugins.
        private static readonly ResourceManager ChineseMetadata = new ResourceManager(
            "CSLModernMap.Resources.ModMetadataChinese", typeof(CSLModernMap).Assembly);
        private static readonly ResourceManager EnglishMetadata = new ResourceManager(
            "CSLModernMap.Resources.ModMetadataEnglish", typeof(CSLModernMap).Assembly);
        private static readonly ResourceManager UpdateNotes = new ResourceManager(
            "CSLModernMap.Resources.UpdateNotes", typeof(CSLModernMap).Assembly);
        private static readonly Dictionary<string, ResourceManager> MetadataCatalogs =
            new Dictionary<string, ResourceManager>(StringComparer.OrdinalIgnoreCase)
            {
                { "zh", ChineseMetadata },
                { "en", EnglishMetadata },
                { "fr", new ResourceManager("CSLModernMap.Resources.ModMetadatafr", typeof(CSLModernMap).Assembly) },
                { "de", new ResourceManager("CSLModernMap.Resources.ModMetadatade", typeof(CSLModernMap).Assembly) },
                { "es", new ResourceManager("CSLModernMap.Resources.ModMetadataes", typeof(CSLModernMap).Assembly) },
                { "pl", new ResourceManager("CSLModernMap.Resources.ModMetadatapl", typeof(CSLModernMap).Assembly) },
                { "pt", new ResourceManager("CSLModernMap.Resources.ModMetadataptBR", typeof(CSLModernMap).Assembly) },
                { "ru", new ResourceManager("CSLModernMap.Resources.ModMetadataru", typeof(CSLModernMap).Assembly) },
                { "ko", new ResourceManager("CSLModernMap.Resources.ModMetadatako", typeof(CSLModernMap).Assembly) },
                { "ja", new ResourceManager("CSLModernMap.Resources.ModMetadataja", typeof(CSLModernMap).Assembly) },
            };

        private static ResourceManager MetadataCatalog(string language)
        {
            string code = language.Split('-', '_')[0];
            return MetadataCatalogs.TryGetValue(code, out var catalog) ? catalog : EnglishMetadata;
        }

        private static string Metadata(string key) =>
            MetadataCatalog(GameLanguage).GetString(key);


        /// <summary>
        /// Content Manager 会在 PluginManager 枚举 Mod 时读取 Name/Description；这里绝不能
        /// 初始化完整翻译系统，否则会重入 PluginManager。LocaleManager 未就绪或读取失败时
        /// 安全回退英文。
        /// </summary>
        private static string GameLanguage
        {
            get
            {
                try
                {
                    return LocaleManager.exists
                        && LocaleManager.instance != null
                        && !string.IsNullOrEmpty(LocaleManager.instance.language)
                        ? LocaleManager.instance.language : "en";
                }
                catch
                {
                    return "en";
                }
            }
        }

        /// <summary>模组基础显示名（AlgernonCommons 用于通知标题与日志）。</summary>
        public override string BaseName => Metadata("DisplayName");

        /// <summary>模组完整显示名（保持原有格式，不采用 ModBase 的自动版本号拼接）。</summary>
        public override string Name => BaseName + " v" + MOD_VERSION;

        public string Description => Metadata("Description");

        // Version of the latest published notice.
        private static readonly Version LatestNoticeVersion = new Version("6.7.5");

        internal override void ShowUpdateNotice()
        {
            if (WhatsNew.LastNotifiedVersion >= LatestNoticeVersion) return;
            try
            {
                NotificationBase.ShowNotification<ListNotification>(dialog =>
                {
                    dialog.Title = BaseName + " v" + LatestNoticeVersion;
                    dialog.AddParas(UpdateNotes.GetString("Changes675"));
                    dialog.CloseButton.text = AlgernonCommons.Translation.Translations.Translate("UPDATE_ACKNOWLEDGE");
                    dialog.CloseButton.eventClick += (component, click) =>
                    {
                        WhatsNew.LastNotifiedVersion = LatestNoticeVersion;
                        SaveSettings();
                    };
                });
            }
            catch (Exception error) { Logging.LogException(error, "exception showing update notice"); }
        }

        public override void LoadSettings()
        {
            WhatsNew.LastNotifiedVersion = new Version(0, 0);
            XMLFileUtils.Load<CSLModernMapConfig>(CSLModernMapConfig.SettingsFileName);
            UI.ExportActions.RegisterExportDirectory();
        }

        public override void SaveSettings() => XMLFileUtils.Save<CSLModernMapConfig>(CSLModernMapConfig.SettingsFileName);
    }
}
