using System;
using System.IO;
using System.Xml.Serialization;
using AlgernonCommons.Notifications;
using AlgernonCommons.XML;

namespace CSLModernMap.Config
{
    /// <summary>
    /// CSLModernMap 模组配置，序列化为 CSLModernMapConfig.xml（游戏工作目录相对路径，
    /// 与旧版同位置同名，保证现有用户设置无缝兼容）。
    ///
    /// 继承 AlgernonCommons.XML.SettingsXMLBase 后，设置文件自动携带
    /// Language / WhatsNewVersion / DetailedLogging 三个标准字段；
    /// 其中 WhatsNewVersion 供 WhatsNew 更新通知体系记录「不再显示」的版本号。
    ///
    /// 约定（AlgernonCommons 模式）：XML 文件类只是序列化载体——
    /// XMLFileUtils.Save 内部用 new TFile() 现造实例再序列化，属性 getter
    /// 必须读取全局状态；因此本模组自身的设置项存放在静态字段里。
    /// </summary>
    public class CSLModernMapConfig : SettingsXMLBase
    {
        /// <summary>设置文件名（相对游戏工作目录）。沿用旧版路径，避免丢配置。</summary>
        public const string SettingsFileName = "CSLModernMapConfig.xml";

        // 设置全局状态（静态字段初始值即默认值；构造函数不得改动这些值）。
        private static string s_mapOutputPath = string.Empty;

        /// <summary>地图文件输出路径（空 = 游戏工作目录下的 CSLModernMap 文件夹）。</summary>
        [XmlElement("MapOutputPath")]
        public string MapOutputPath
        {
            get => s_mapOutputPath;
            set => s_mapOutputPath = value ?? string.Empty;
        }

        private static bool s_satelliteEnabled;
        [XmlElement("SatelliteEnabled")]
        public bool SatelliteEnabled { get => s_satelliteEnabled; set => s_satelliteEnabled = value; }

        /// <summary>输出目录（绝对路径）。</summary>
        public string GetOutputDirPath()
        {
            return Path.GetFullPath(string.IsNullOrEmpty(s_mapOutputPath) ? "CSLModernMap" : s_mapOutputPath);
        }

        /// <summary>
        /// 兼容旧调用点的加载入口。设置已在模组 OnEnabled → LoadSettings 时由
        /// XMLFileUtils.Load 读入全局状态，这里直接返回绑定全局状态的实例视图，行为不变。
        /// </summary>
        public static CSLModernMapConfig LoadOrDefault()
        {
            return new CSLModernMapConfig();
        }

        /// <summary>保存当前设置（保留旧接口，兼容历史调用点）。</summary>
        public void Save()
        {
            XMLFileUtils.Save<CSLModernMapConfig>(SettingsFileName);
        }

        // Read the legacy field during normal XML loading; only WhatsNewVersion is written.
        [XmlElement("LastSeenVersion")]
        public string LegacyLastSeenVersion
        {
            get => null;
            set
            {
                if (WhatsNew.LastNotifiedVersionString == "0.0")
                    WhatsNew.LastNotifiedVersionString = value?.Trim();
            }
        }
    }
}
