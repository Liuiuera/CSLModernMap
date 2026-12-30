/*!
 * Cities: Skylines II UI Module
 *
 * Id: CSLModernMapCs2
 * Author: CMM
 * Version: 1.0.0
 * Dependencies:
 */
export const hasCSS = true;

export default function register(registry) {
    const { createElement: h, Fragment, useContext, useEffect } = window.React;
    const { Button, DialogContext, DialogStack, Scrollable } = window["cs2/ui"];
    const { AutoNavigationScope, BackConsumer } = window["cs2/input"];
    const { useLocalization } = window["cs2/l10n"];
    const { bindValue, useValue, trigger } = window["cs2/api"];
    const Backdrop = registry.get("game-ui/common/panel/panel-backdrop.tsx", "PanelBackdrop");
    const versionBinding = bindValue("CSLModernMap", "whatsNew", "");
    const prefix = "CSLModernMap.UI.WhatsNew.";

    // 设置页也能从主菜单或编辑器打开。游戏只挂载当前界面的宿主。
    const withHost = Screen => props => h(Fragment, null, h(Screen, props), h(Host));
    registry.extend("game-ui/game/components/game-ui.tsx", "GameUI", withHost);
    registry.extend("game-ui/menu/components/menu-ui.tsx", "MenuUI", withHost);
    registry.extend("game-ui/editor/components/editor-ui.tsx", "EditorUI", withHost);

    function Host() {
        const version = useValue(versionBinding);
        const stack = useContext(DialogStack);
        const { translate } = useLocalization();
        useEffect(() => {
            if (!version) return;
            const text = translate(prefix + version);
            if (!text) {
                console.error("[CMM] Missing update notes", version);
                trigger("CSLModernMap", "closeWhatsNew", false);
                return;
            }
            stack.showDialog(h(WhatsNew, { version, text }));
        }, [stack, version, translate]);
        return null;
    }

    function WhatsNew({ version, text }) {
        const dialog = useContext(DialogContext);
        const { translate } = useLocalization();

        // 首段为标题，版本号由模组提供，正文用空行分段。
        const [heading, ...sections] = text.trim().split(/\r?\n\s*\r?\n/);
        const close = acknowledged => {
            dialog.onClose();
            trigger("CSLModernMap", "closeWhatsNew", acknowledged);
        };
        const later = () => close(false);
        const header = h("div", { className: "cmm-title" }, heading);
        const body = h(Scrollable, { className: "cmm-body" },
            h("div", { className: "cmm-version" }, "v" + version),
            sections.map((section, key) => h("div", { className: "cmm-section", key }, section)));
        const actions = h("div", { className: "cmm-actions" },
            h(Button, { theme: {}, className: "cmm-button", onSelect: later }, translate(prefix + "Later")),
            h(Button, { theme: {}, className: "cmm-button cmm-confirm", onSelect: () => close(true) },
                translate(prefix + "OK")));
        return h(Backdrop, null,
            h(BackConsumer, { onAction: later },
                h(AutoNavigationScope, null,
                    h("div", { className: "cmm-whats-new" }, header, body, actions))));
    }
}
