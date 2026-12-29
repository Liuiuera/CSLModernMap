const note = (what, data = "") => console.info("CMM", what, Math.round(performance.now()), data);
let importing = location.search === "?import";
async function showError(message, discard = importing) {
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
  if (e.type === "renderError" && e.fatal) showError(e.message);
  if (importing && e.type === "sceneLoaded") {
    importing = false;
    read("./accept", {method: "POST"}).then(() => history.replaceState(null, "", "./index.html"))
      .catch(() => showError("无法保存地图，请检查储存空间。", true));
  }
}}}};
async function read(path, options) {
  const r=await fetch(path, options);
  if (!r.ok) throw Error(path+" HTTP "+r.status);
  return r;
}
note("viewport", [innerWidth,innerHeight,devicePixelRatio].join(" x "));
try {
  const [s,w] = await Promise.all([read(importing ? "./incoming.json" : "./map.json").then(r=>r.json()),read("./assets/maplibre-gl-csp-worker.js").then(r=>r.text())]);
  note("parsed", s.manifest.sceneId);
  window.__CSL_SCENE__=s;
  window.__CSL_SCENE_WORKER_SRC__=w;
  // Android uses the native host so the CMM home screen is placed on the
  // activity stack. The URL fallback keeps the same entry usable in the
  // standalone Android preview and local layout harness.
  window.cmmOpenMap = () => {
    if (window.CMM?.openMain) window.CMM.openMain();
    else location.assign("./import");
  };
  await import("./BUNDLE");
} catch (error) {
  note("loadError", String(error));
  showError("无法打开地图，请选择 CMM 导出的完整 HTML 文件。");
}
