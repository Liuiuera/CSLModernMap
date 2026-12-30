const note = (what, data = "") => console.info("CMM", what, Math.round(performance.now()), data);
let importing = location.search === "?import";
let activePrefix = importing ? "./incoming" : "./current";
const status = document.querySelector("#status");
Object.assign(status.dataset, {
  loading: "", loadPreparing: "正在准备地图…", loadFinishing: "即将完成…", loadFailed: "无法打开地图。",
});
status.setAttribute("role", "status");
status.textContent = "正在打开地图…";
status.hidden = false;
let failed = false;
async function showError(message, discard = importing) {
  if (failed) return;
  failed = true;
  status.hidden = true;
  delete status.dataset.loading;
  if (discard) {
    importing = false;
    try { await read("./discard", {method: "POST"}); }
    catch (error) { note("discardError", String(error)); }
  }
  const button = document.createElement("button");
  button.textContent = "重新选择地图";
  button.onclick = () => location.assign("./import");
  const panel = document.createElement("dialog");
  panel.className = "import-error";
  panel.append(message, document.createElement("br"), button);
  document.body.append(panel);
  panel.showModal();
}
window.webkit = {messageHandlers:{cslPreview:{postMessage(e) {
  if (["sceneLoaded","scenePresentationReady","renderError","sceneDetailError"].includes(e.type))
    note(e.type, e.message || e.performance?.totalMs);
  if (e.type === "renderError" && e.fatal) showError("无法打开地图，请重新选择地图。");
  if (!failed && importing && e.type === "scenePresentationReady") {
    importing = false;
    read("./accept", {method: "POST"}).then(() => {
      activePrefix = "./current";
      history.replaceState(null, "", "./index.html");
    }).catch(() => showError("无法保存地图，请检查储存空间。", true));
  }
}}}};
async function read(path, options) {
  const r = await fetch(path, options);
  if (!r.ok) throw Error(path + " HTTP " + r.status);
  return r;
}
note("viewport", [innerWidth,innerHeight,devicePixelRatio].join(" x "));
try {
  const [meta, w] = await Promise.all([
    read(activePrefix + "/scene.json").then(r => r.json()),
    read("./assets/maplibre-gl-csp-worker.js").then(r => r.text()),
  ]);
  note("parsed", meta.manifest.sceneId);
  if (meta.embedded) {
    window.__CSL_SCENE__ = meta;
  } else {
    if (meta.format !== 'cmm-chunks-v1') throw Error("Unsupported map format");
    window.__CSL_CHUNK_SCENE__ = meta;
    window.__CSL_CHUNK_TRANSPORT__ = {
      readJson: (chunkId, signal) =>
        read(`${activePrefix}/chunks/${encodeURIComponent(chunkId)}`, {signal}).then(r => r.json()),
      readImageUrl: chunkId =>
        `${activePrefix}/chunks/${encodeURIComponent(chunkId)}`,
      readBase64Slice: (chunkId, offset, length, signal) =>
        read(`${activePrefix}/chunks/${encodeURIComponent(chunkId)}?offset=${offset}&length=${length}`, {signal}).then(r => r.text()),
    };
  }
  window.__CSL_SCENE_WORKER_SRC__ = w;
  window.cmmOpenMap = () => {
    if (window.CMM?.openMain) window.CMM.openMain();
    else location.assign("./import");
  };
  await import("./BUNDLE");
} catch (error) {
  note("loadError", String(error));
  showError("无法打开地图，请选择 CMM 导出的完整 HTML 文件。");
}
