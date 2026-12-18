package dev.cslmodernmap.maptest;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.DisplayCutout;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.inputmethod.InputMethodManager;
import android.webkit.*;
import android.widget.FrameLayout;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;
import java.io.*;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.Collections;

public final class MainActivity extends Activity {
    static final String BASE = "https://appassets.androidplatform.net/";
    static final String TAG = "CMMMap";
    private long exitUntil;
    private Toast exitHint;
    private WebView web;

    private File currentMap() { return new File(getFilesDir(), "map.html"); }
    private File incoming() { return new File(getCacheDir(), "incoming.part"); }

    private void chooseMap() {
        startActivityForResult(new Intent(this, ImportActivity.class), 1);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != 1) return;
        if (result == RESULT_OK) web.loadUrl(BASE + "index.html?import");
        else if (!currentMap().isFile()) finish();
    }

    private void resetExit() {
        exitUntil = 0;
        if (exitHint != null) {
            exitHint.cancel();
            exitHint = null;
        }
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        // 系统边缘返回会取消传给页面的触摸，只在页面手势完成后取消退出确认。
        if (event.getActionMasked() == MotionEvent.ACTION_UP) resetExit();
        return super.dispatchTouchEvent(event);
    }

    @Override protected void onPause() {
        resetExit();
        super.onPause();
    }

    @SuppressWarnings("deprecation")
    static void useLightSystemBars(Window window) {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                int appearance = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                controller.setSystemBarsAppearance(appearance, appearance);
            }
            return;
        }
        View decor = window.getDecorView();
        decor.setSystemUiVisibility(decor.getSystemUiVisibility()
            | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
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
            if ("true".equals(handled)) {
                resetExit();
                return;
            }
            long now = SystemClock.elapsedRealtime();
            if (now < exitUntil) {
                resetExit();
                finish();
                return;
            }
            exitUntil = now + 2000;
            exitHint = Toast.makeText(this, "再按一次退出", Toast.LENGTH_SHORT);
            exitHint.show();
        });
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout frame = new FrameLayout(this);
        web = new WebView(this);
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
                    chooseMap();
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
                                Files.move(incoming().toPath(), currentMap().toPath(),
                                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                            } else if (file.equals("discard")) {
                                Files.deleteIfExists(incoming().toPath());
                            } else return blocked();
                            return response("text/plain", new ByteArrayInputStream(new byte[0]));
                        }
                        if (!r.getMethod().equals("GET")) return blocked();
                        if (file.equals("map.json") || file.equals("incoming.json")) {
                            File html = file.equals("map.json") ? currentMap() : incoming();
                            return response("application/json", MapFile.open(html));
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
        useLightSystemBars(getWindow());
        PackageInfo pkg = WebView.getCurrentWebViewPackage();
        if (pkg != null) Log.i(TAG, "WebView " + pkg.versionName);
        if (currentMap().isFile()) web.loadUrl(BASE + "index.html");
        else if (state == null) chooseMap();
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
