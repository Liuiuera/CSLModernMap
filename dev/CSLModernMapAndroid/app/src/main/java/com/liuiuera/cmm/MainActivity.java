package com.liuiuera.cmm;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.DisplayCutout;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.inputmethod.InputMethodManager;
import android.webkit.*;
import android.widget.FrameLayout;
import android.window.OnBackInvokedDispatcher;
import java.io.*;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Collections;
import java.util.Map;

public final class MainActivity extends Activity {
    static final String BASE = "https://appassets.androidplatform.net/";
    static final String TAG = "CMMMap";
    private static final int REQUEST_CMM_HOME = 2;
    private WebView web;

    private volatile File selectedMap;
    private File indexedFile;
    private Map<String, long[]> mapIndex;
    private File importedMap() { return new File(getFilesDir(), "map.html"); }
    private File incoming() { return new File(getCacheDir(), "incoming.part"); }

    private synchronized Map<String, long[]> index(File file) throws IOException {
        if (!file.equals(indexedFile)) {
            mapIndex = MapFile.index(file);
            indexedFile = file;
        }
        return mapIndex;
    }

    private synchronized void selectMap(File file) {
        selectedMap = file;
        indexedFile = null;
    }

    private void chooseMap() {
        startActivityForResult(new Intent(this, ImportActivity.class), 1);
    }

    private void openCmmHome() {
        Intent intent = new Intent(this, ImportActivity.class);
        if (selectedMap != null) intent.putExtra("activeMap", selectedMap.getName());
        startActivityForResult(intent, REQUEST_CMM_HOME);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != 1 && request != REQUEST_CMM_HOME) return;
        if (result != RESULT_OK) {
            if (request == 1 && selectedMap == null) finish();
            return;
        }
        String saved = data == null ? null : data.getStringExtra("savedMap");
        selectMap(saved == null ? importedMap() : new File(getFilesDir(), saved));
        web.loadUrl(BASE + (saved == null ? "index.html?import" : "index.html"));
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        if (selectedMap != null) state.putString("savedMap", selectedMap.getName());
    }

    @SuppressWarnings("deprecation")
    static void applySystemBars(Window window, Context context) {
        boolean night = (context.getResources().getConfiguration().uiMode
            & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                controller.setSystemBarsAppearance(night ? 0 : mask, mask);
            }
            return;
        }
        View decor = window.getDecorView();
        int flags = decor.getSystemUiVisibility();
        int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        decor.setSystemUiVisibility(night ? (flags & ~light) : (flags | light));
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() {
        onMapBack(web);
    }

    private void onMapBack(WebView web) {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsets root = web.getRootWindowInsets();
            if (root != null && root.isVisible(WindowInsets.Type.ime())) {
                WindowInsetsController controller = web.getWindowInsetsController();
                if (controller != null) controller.hide(WindowInsets.Type.ime());
                return;
            }
        } else {
            InputMethodManager imm = getSystemService(InputMethodManager.class);
            if (imm != null && imm.hideSoftInputFromWindow(web.getWindowToken(), 0)) return;
        }
        web.evaluateJavascript("window.cmmBack?.() === true", handled -> {
            if (isFinishing() || isDestroyed() || !hasWindowFocus()) return;
            if ("true".equals(handled)) return;
            // Viewer has no panel left to consume. The first Android back from
            // a map always returns to the CMM home screen. ImportActivity owns
            // the subsequent two-press exit behavior while it is visible.
            openCmmHome();
        });
    }

    private final class CmmBridge {
        @JavascriptInterface public void openMain() {
            runOnUiThread(MainActivity.this::openCmmHome);
        }
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout frame = new FrameLayout(this);
        web = new WebView(this);
        web.addJavascriptInterface(new CmmBridge(), "CMM");
        frame.addView(web);
        frame.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                v.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            }
            return applyLegacyInsets(v, insets);
        });
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setBlockNetworkLoads(true);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onConsoleMessage(ConsoleMessage m) {
                String s = m.message();
                Log.i(TAG, m.messageLevel() + " " + s.substring(0, Math.min(s.length(), 520)));
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                if (r.isForMainFrame() && r.hasGesture() && (BASE + "import").equals(r.getUrl().toString()))
                    openCmmHome();
                return true;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                String url = r.getUrl().toString();
                if (url.startsWith(BASE)) {
                    String file = url.substring(BASE.length());
                    try {
                        // Viewer 成功载入后才替换上次地图。
                        if (r.getMethod().equals("POST")) {
                            if (file.equals("accept")) {
                                synchronized (MainActivity.this) {
                                    Files.move(incoming().toPath(), importedMap().toPath(),
                                        StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                                    if (incoming().equals(indexedFile)) indexedFile = importedMap();
                                }
                            } else if (file.equals("discard")) {
                                Files.deleteIfExists(incoming().toPath());
                            } else return blocked();
                            return response("text/plain", new ByteArrayInputStream(new byte[0]));
                        }
                        if (!r.getMethod().equals("GET")) return blocked();
                        if (file.equals("current/scene.json") || file.equals("incoming/scene.json")) {
                            File html = file.startsWith("incoming/") && incoming().isFile() ? incoming() : selectedMap;
                            return response("application/json", MapFile.openScene(html, index(html)));
                        }
                        if (file.startsWith("current/chunks/") || file.startsWith("incoming/chunks/")) {
                            boolean fromIncoming = file.startsWith("incoming/");
                            synchronized (MainActivity.this) {
                                File html = fromIncoming && incoming().isFile() ? incoming() : selectedMap;
                                String chunk = r.getUrl().getLastPathSegment();
                                var index = index(html);
                                if (chunk.startsWith("tile:")) {
                                    return response("text/plain", MapFile.openTile(html, index, chunk,
                                        r.getUrl().getQueryParameter("offset"), r.getUrl().getQueryParameter("length")));
                                }
                                boolean isImage = chunk.startsWith("image:") || chunk.startsWith("paired-image:");
                                String mime = isImage ? "image/png" : "application/json";
                                return response(mime, MapFile.openChunk(html, index, chunk, !isImage));
                            }
                        }
                        if (file.equals("index.html?import")) file = "index.html";
                        if (file.equals("index.html") || file.equals("boot.js") || file.equals("preview-errors.js")
                                || file.equals("assets/phone.js") || file.equals("assets/phone.css") || file.equals("assets/maplibre-gl-csp-worker.js")) {
                            String type = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" : "text/html";
                            return response(type, getAssets().open(file));
                        }
                    } catch (IOException e) {
                        Log.e(TAG, "Local asset failed: " + file, e);
                    }
                }
                return blocked();
            }
            private WebResourceResponse blocked() {
                return new WebResourceResponse("text/plain","UTF-8",404,"Not Found",null,null);
            }
        });
        setContentView(frame);
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, () -> onMapBack(web));
        }
        applySystemBars(getWindow(), this);
        PackageInfo pkg = WebView.getCurrentWebViewPackage();
        if (pkg != null) Log.i(TAG, "WebView " + pkg.versionName);
        if (state == null) {
            chooseMap();
        } else if (state.containsKey("savedMap")) {
            selectedMap = new File(getFilesDir(), state.getString("savedMap"));
            if (selectedMap.isFile()) web.loadUrl(BASE + "index.html");
            else chooseMap();
        }
    }
    @SuppressWarnings("deprecation")
    private static WindowInsets applyLegacyInsets(View view, WindowInsets insets) {
        DisplayCutout cutout = insets.getDisplayCutout();
        int left = Math.max(insets.getSystemWindowInsetLeft(), cutout == null ? 0 : cutout.getSafeInsetLeft());
        int top = Math.max(insets.getSystemWindowInsetTop(), cutout == null ? 0 : cutout.getSafeInsetTop());
        int right = Math.max(insets.getSystemWindowInsetRight(), cutout == null ? 0 : cutout.getSafeInsetRight());
        int bottom = Math.max(insets.getSystemWindowInsetBottom(), cutout == null ? 0 : cutout.getSafeInsetBottom());
        view.setPadding(left, top, right, bottom);
        return insets.consumeSystemWindowInsets();
    }
    private WebResourceResponse response(String mime, InputStream stream) {
        return new WebResourceResponse(mime, "UTF-8", 200, "OK", Collections.singletonMap("Cache-Control", "no-store"), stream);
    }
}
