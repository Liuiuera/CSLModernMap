package com.liuiuera.cmm;

import android.app.*;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.*;
import android.text.*;
import android.view.*;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import android.window.OnBackInvokedDispatcher;

import java.io.*;
import java.net.HttpURLConnection;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;

public final class ImportActivity extends Activity {
    private static final boolean DISCOVERY_AVAILABLE = false;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Map<String, PhoneLink> peers = new LinkedHashMap<>();
    private final TextView[] digitSlots = new TextView[6];
    private SharedPreferences prefs;
    private EditText code;
    private TextView title, status, discovery, codeError, savedCount;
    private LinearLayout actions, statePanel, computers, savedSection, savedList;
    private FrameLayout statusBadge;
    private ImageView statusIcon;
    private Button resume, settingsBtn, primary, cancel;
    private ProgressBar progress;
    private NearbyComputers nearby;
    private volatile HttpURLConnection download;
    private Future<?> job;
    private int generation, search;
    private boolean visible, codeInvalid, updateOnly;
    private String activeMap;
    private long exitUntil;
    private Toast exitHint;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.import_map);
        MainActivity.applySystemBars(getWindow(), this);
        findViewById(R.id.root).setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        prefs = getPreferences(MODE_PRIVATE);
        activeMap = getIntent().getStringExtra("activeMap");
        actions = findViewById(R.id.actions);
        statePanel = findViewById(R.id.statePanel);
        statusBadge = findViewById(R.id.statusBadge);
        statusIcon = findViewById(R.id.statusIcon);
        code = findViewById(R.id.code);
        codeError = findViewById(R.id.codeError);
        status = findViewById(R.id.status);
        title = findViewById(R.id.title);
        discovery = findViewById(R.id.discovery);
        computers = findViewById(R.id.computers);
        savedSection = findViewById(R.id.savedSection);
        savedCount = findViewById(R.id.savedCount);
        savedList = findViewById(R.id.saved);
        progress = findViewById(R.id.progress);
        primary = findViewById(R.id.primary);
        cancel = findViewById(R.id.cancel);
        resume = findViewById(R.id.resume);
        settingsBtn = findViewById(R.id.settings);

        resume.setVisibility(activeMap != null ? View.VISIBLE : View.GONE);
        resume.setOnClickListener(v -> {
            setResult(RESULT_CANCELED);
            finish();
        });
        settingsBtn.setOnClickListener(v -> settings());
        findViewById(R.id.manual).setOnClickListener(v -> manual());
        findViewById(R.id.refresh).setOnClickListener(v -> discover(true));
        findViewById(R.id.openFile).setOnClickListener(v -> startActivityForResult(
            new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("text/html"), 1));
        cancel.setOnClickListener(v -> home());
        findViewById(R.id.cancelUpdate).setOnClickListener(v -> home());

        setupDigits();
        code.setFilters(new InputFilter[]{
            (source, start, end, dest, dstart, dend) -> source.subSequence(start, end).toString()
                .replaceAll("[^A-Za-z0-9]", "").toUpperCase(Locale.ROOT),
            new InputFilter.LengthFilter(6)
        });
        code.setOnFocusChangeListener((v, hasFocus) -> renderDigits());
        code.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable s) {
                setCodeError("");
                renderDigits();
                if (s.length() == 6) {
                    String expected = s.toString();
                    String host = PhoneLink.address(expected);
                    if (host == null) {
                        setCodeError(updateOnly ? getString(R.string.about_reconnect) : "请检查电脑上的六位连接码");
                        code.selectAll();
                        return;
                    }
                    getSystemService(InputMethodManager.class).hideSoftInputFromWindow(code.getWindowToken(), 0);
                    code.clearFocus();
                    receive(null, host, expected);
                }
            }
        });
        renderDigits();
        if (Build.VERSION.SDK_INT >= 33)
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void setupDigits() {
        LinearLayout digits = findViewById(R.id.digits);
        digits.removeAllViews();
        int gap = dp(6);
        for (int i = 0; i < digitSlots.length; i++) {
            TextView slot = new TextView(this);
            slot.setGravity(Gravity.CENTER);
            slot.setTextSize(22);
            slot.setTypeface(Typeface.DEFAULT_BOLD);
            slot.setIncludeFontPadding(false);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f);
            if (i > 0) lp.setMarginStart(gap);
            digits.addView(slot, lp);
            digitSlots[i] = slot;
        }
    }

    private void renderDigits() {
        CharSequence text = code.getText();
        int len = text == null ? 0 : text.length();
        boolean focused = code.hasFocus();
        int active = Math.min(len, 5);
        int ink = getColor(R.color.cmm_ink);
        int muted = getColor(R.color.cmm_muted);
        int accent = getColor(R.color.cmm_primary);
        int danger = getColor(R.color.cmm_danger);
        for (int i = 0; i < digitSlots.length; i++) {
            TextView slot = digitSlots[i];
            boolean filled = i < len;
            slot.setText(filled ? String.valueOf(text.charAt(i)) : "—");
            if (codeInvalid) {
                slot.setBackgroundResource(R.drawable.code_slot_error);
                slot.setTextColor(filled ? danger : muted);
            } else if (focused && i == active) {
                slot.setBackgroundResource(R.drawable.code_slot_active);
                slot.setTextColor(filled ? ink : accent);
            } else {
                slot.setBackgroundResource(R.drawable.code_slot);
                slot.setTextColor(filled ? ink : muted);
            }
        }
    }

    private void setCodeError(String message) {
        codeInvalid = !message.isEmpty();
        codeError.setText(message);
        codeError.setVisibility(codeInvalid ? View.VISIBLE : View.GONE);
        renderDigits();
    }

    private void settings() {
        String[] labels = DISCOVERY_AVAILABLE
            ? new String[]{"接收后自动打开地图", "自动查找附近电脑"} : new String[]{"接收后自动打开地图"};
        String[] keys = {"open", "discover"};
        boolean[] checked = new boolean[labels.length];
        for (int i = 0; i < labels.length; i++) checked[i] = prefs.getBoolean(keys[i], true);
        new AlertDialog.Builder(this).setTitle("接收设置")
            .setMultiChoiceItems(labels, checked, (d, i, value) -> prefs.edit().putBoolean(keys[i], value).apply())
            .setNegativeButton(R.string.about_title, (d, i) -> about())
            .setNeutralButton("手动输入电脑地址", (d, i) -> manual())
            .setPositiveButton("完成", null).setOnDismissListener(d -> discover(false)).show();
    }

    private void about() {
        View content = getLayoutInflater().inflate(R.layout.about, null);
        TextView version = content.findViewById(R.id.about_version);
        version.setText("v" + BuildConfig.VERSION_NAME);
        content.findViewById(R.id.about_notes).setOnClickListener(v -> {
            Locale locale = getResources().getConfiguration().getLocales().get(0);
            String notes = "zh".equals(locale.getLanguage()) ? BuildConfig.CMM_NOTES_ZH : BuildConfig.CMM_NOTES_EN;
            new AlertDialog.Builder(this).setTitle("CMM · " + getString(R.string.about_notes))
                .setMessage(notes).setPositiveButton(android.R.string.ok, null).show();
        });
        aboutLink(content, R.id.about_github, "https://github.com/Liuiuera/CSLModernMap");
        aboutLink(content, R.id.about_license, "https://github.com/Liuiuera/CSLModernMap/blob/main/LICENSE");
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle(R.string.about_title)
            .setView(content).setPositiveButton(android.R.string.ok, null).show();
        content.findViewById(R.id.about_updates).setOnClickListener(v -> {
            dialog.dismiss();
            String paired = prefs.getString("lastCode", "");
            String host = PhoneLink.address(paired);
            if (host == null) requestCode(false);
            else {
                updateOnly = true;
                receive(null, prefs.getString("lastEndpoint", host), paired);
            }
        });
    }

    private void requestCode(boolean retry) {
        prefs.edit().remove("lastCode").remove("lastEndpoint").apply();
        home();
        updateOnly = true;
        ((TextView)findViewById(R.id.homeTitle)).setText(R.string.about_updates);
        ((TextView)findViewById(R.id.homeHint)).setText(R.string.about_pair);
        settingsBtn.setVisibility(View.INVISIBLE);
        savedSection.setVisibility(View.GONE);
        findViewById(R.id.openFile).setVisibility(View.GONE);
        findViewById(R.id.cancelUpdate).setVisibility(View.VISIBLE);
        if (retry) setCodeError(getString(R.string.about_reconnect));
        code.requestFocus();
        code.post(() -> getSystemService(InputMethodManager.class).showSoftInput(code, 0));
    }

    private void showUpdate(PhoneLink link, Runnable after) {
        boolean available = link.androidVersionCode() > BuildConfig.VERSION_CODE && !link.androidVersion().isEmpty();
        if (!available && after != null) { after.run(); return; }
        AlertDialog.Builder dialog = new AlertDialog.Builder(this).setTitle("CMM")
            .setPositiveButton(android.R.string.ok, null);
        if (link.androidVersionCode() <= 0 || link.androidVersion().isEmpty()) {
            dialog.setMessage(R.string.about_unavailable);
        } else if (available) {
            dialog.setMessage(getString(R.string.about_available) + " · v" + BuildConfig.VERSION_NAME + " → v" + link.androidVersion());
            if (link.hasApk()) dialog.setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(R.string.about_download, (d, i) -> openLink("http://" + link.endpoint() + "/CMM.apk"));
        } else {
            dialog.setMessage(getString(R.string.about_latest) + " · v" + BuildConfig.VERSION_NAME);
        }
        if (after != null) dialog.setOnDismissListener(d -> after.run());
        dialog.show();
    }

    private void aboutLink(View content, int id, String url) {
        content.findViewById(id).setOnClickListener(v -> openLink(url));
    }

    private void openLink(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (android.content.ActivityNotFoundException e) {
            new AlertDialog.Builder(this).setMessage(url).setPositiveButton(android.R.string.ok, null).show();
        }
    }

    private void manual() {
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("192.168.0.104:6869");
        input.setSingleLine();
        int margin = dp(24);
        FrameLayout box = new FrameLayout(this);
        box.setPadding(margin, dp(4), margin, 0);
        box.addView(input);
        new AlertDialog.Builder(this).setTitle("连接电脑").setMessage("输入发送窗口中的局域网地址和端口。")
            .setView(box).setNegativeButton("取消", null)
            .setPositiveButton("连接", (d, i) -> receive(null, input.getText().toString().trim(), null)).show();
    }

    private void stopDiscovery() {
        ++search;
        if (nearby != null) nearby.close();
        nearby = null;
    }

    private void discover(boolean explicit) {
        stopDiscovery();
        peers.clear();
        computers.removeAllViews();
        boolean enabled = DISCOVERY_AVAILABLE && (explicit || prefs.getBoolean("discover", true));
        findViewById(R.id.nearby).setVisibility(enabled ? View.VISIBLE : View.GONE);
        if (!enabled || !visible || statePanel.getVisibility() == View.VISIBLE) return;
        int id = search;
        discovery.setVisibility(View.VISIBLE);
        discovery.setText("正在查找电脑…");
        nearby = new NearbyComputers(this, prefs.getString("lastHost", null), peer -> runOnUiThread(() -> {
            if (search != id) return;
            PhoneLink old = peers.put(peer.host, peer);
            if (old != null && old.code.equals(peer.code)) return;
            computers.removeAllViews();
            discovery.setVisibility(View.GONE);
            for (PhoneLink p : peers.values()) {
                LinearLayout card = new LinearLayout(this);
                card.setOrientation(LinearLayout.VERTICAL);
                card.setBackgroundResource(R.drawable.card_surface);
                card.setPadding(dp(16), dp(12), dp(16), dp(12));
                card.setClickable(true);
                card.setFocusable(true);
                card.setOnClickListener(v -> receive(null, p.endpoint(), p.code));
                TextView name = new TextView(this);
                name.setText(p.computer);
                name.setTextSize(15);
                name.setTypeface(Typeface.DEFAULT_BOLD);
                name.setTextColor(getColor(R.color.cmm_ink));
                card.addView(name);
                TextView detail = new TextView(this);
                detail.setText(p.detail(this, p.name + " · " + size(p.size)));
                detail.setTextSize(13);
                detail.setTextColor(getColor(R.color.cmm_secondary));
                detail.setPadding(0, dp(3), 0, 0);
                card.addView(detail);
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                lp.bottomMargin = dp(8);
                computers.addView(card, lp);
            }
        }), () -> runOnUiThread(() -> {
            if (search == id && peers.isEmpty()) discovery.setText("无法自动查找，请手动输入电脑地址");
        }));
        discovery.postDelayed(() -> {
            if (search != id) return;
            if (peers.isEmpty()) discovery.setText("没有找到电脑，请确认已连接同一网络");
        }, 5000);
    }

    @Override protected void onStart() {
        super.onStart();
        visible = true;
        listMaps();
        discover(false);
    }

    @Override protected void onStop() {
        visible = false;
        stopDiscovery();
        super.onStop();
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (result != RESULT_OK || data == null) return;
        Uri uri = data.getData();
        if (uri == null || !"content".equals(uri.getScheme())) {
            setCodeError("文件来源不可用，请重新选择");
            return;
        }
        receive(uri, null, null);
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() { back(); }

    private void back() {
        if (updateOnly || statePanel.getVisibility() == View.VISIBLE) {
            home();
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (now < exitUntil) {
            resetExit();
            finishAffinity();
            return;
        }
        exitUntil = now + 2000;
        exitHint = Toast.makeText(this, "再按一次退出", Toast.LENGTH_SHORT);
        exitHint.show();
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        if (event.getActionMasked() == MotionEvent.ACTION_UP) resetExit();
        return super.dispatchTouchEvent(event);
    }

    private void resetExit() {
        exitUntil = 0;
        if (exitHint != null) {
            exitHint.cancel();
            exitHint = null;
        }
    }

    @Override protected void onPause() {
        resetExit();
        super.onPause();
    }

    private void cancelJob() {
        generation++;
        if (job != null) job.cancel(true);
        job = null;
        HttpURLConnection active = download;
        if (active != null) active.disconnect();
    }

    private void showState(String mode) {
        boolean isHome = "home".equals(mode);
        actions.setVisibility(isHome ? View.VISIBLE : View.GONE);
        statePanel.setVisibility(isHome ? View.GONE : View.VISIBLE);
        settingsBtn.setVisibility(isHome ? View.VISIBLE : View.INVISIBLE);
        resume.setVisibility(isHome && activeMap != null ? View.VISIBLE : View.GONE);
        if ("transfer".equals(mode) || "saving".equals(mode)) {
            statusBadge.setBackgroundResource(R.drawable.status_circle_transfer);
            statusIcon.setImageResource(R.drawable.ic_download);
            progress.setVisibility(View.VISIBLE);
            primary.setVisibility(View.GONE);
            cancel.setVisibility("saving".equals(mode) ? View.GONE : View.VISIBLE);
            cancel.setText("取消接收");
        } else if ("received".equals(mode)) {
            statusBadge.setBackgroundResource(R.drawable.status_circle_success);
            statusIcon.setImageResource(R.drawable.ic_check);
            progress.setVisibility(View.GONE);
            primary.setVisibility(View.VISIBLE);
            cancel.setVisibility(View.VISIBLE);
            cancel.setText("接收其他地图");
        } else if ("failed".equals(mode)) {
            statusBadge.setBackgroundResource(R.drawable.status_circle_error);
            statusIcon.setImageResource(R.drawable.ic_error);
            progress.setVisibility(View.GONE);
            primary.setVisibility(View.VISIBLE);
            cancel.setVisibility(View.VISIBLE);
            cancel.setText("返回");
        }
    }

    private void home() {
        cancelJob();
        if (updateOnly) {
            updateOnly = false;
            ((TextView)findViewById(R.id.homeTitle)).setText("接收地图");
            ((TextView)findViewById(R.id.homeHint)).setText("输入电脑「发送到手机」中的连接码");
            findViewById(R.id.manual).setVisibility(View.VISIBLE);
            findViewById(R.id.openFile).setVisibility(View.VISIBLE);
            findViewById(R.id.cancelUpdate).setVisibility(View.GONE);
        }
        listMaps();
        status.setText("");
        code.setText("");
        setCodeError("");
        showState("home");
        discover(false);
    }

    @Override protected void onDestroy() {
        stopDiscovery();
        cancelJob();
        worker.shutdownNow();
        super.onDestroy();
    }

    private void post(int id, Runnable action) {
        runOnUiThread(() -> { if (generation == id && !isFinishing() && !isDestroyed()) action.run(); });
    }

    private static String size(long n) { return String.format(Locale.getDefault(), "%.1f MB", n / 1048576d); }
    private void openMap() { setResult(RESULT_OK); finish(); }

    private void openSaved(File file) {
        setResult(RESULT_OK, new Intent().putExtra("savedMap", file.getName()));
        finish();
    }

    private void listMaps() {
        if (updateOnly) return;
        savedList.removeAllViews();
        File[] maps = getFilesDir().listFiles((dir, name) ->
            name.equals("map.html") || (name.startsWith("download-") && name.endsWith(".html")));
        if (maps == null || maps.length == 0) {
            savedSection.setVisibility(View.GONE);
            return;
        }
        Arrays.sort(maps, Comparator.comparingLong(File::lastModified).reversed());
        savedSection.setVisibility(View.VISIBLE);
        savedCount.setText(maps.length + " 张");
        DateFormat date = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT);
        int ink = getColor(R.color.cmm_ink);
        int secondary = getColor(R.color.cmm_secondary);
        int muted = getColor(R.color.cmm_muted);
        int danger = getColor(R.color.cmm_danger);
        int accent = getColor(R.color.cmm_primary);

        for (File file : maps) {
            String name = file.getName();
            int dash = name.indexOf('-', "download-".length());
            String fallback = name.equals("map.html") ? "上次导入的地图"
                : name.substring(dash >= 0 ? dash + 1 : "download-".length(), name.length() - 5);
            MapFile.Summary summary = MapFile.summary(this, file, fallback);

            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.HORIZONTAL);
            card.setGravity(Gravity.CENTER_VERTICAL);
            card.setBackgroundResource(R.drawable.card_surface);
            card.setPadding(dp(16), dp(12), dp(6), dp(12));
            card.setClickable(true);
            card.setFocusable(true);
            card.setOnClickListener(v -> openSaved(file));

            LinearLayout content = new LinearLayout(this);
            content.setOrientation(LinearLayout.VERTICAL);

            LinearLayout titleRow = new LinearLayout(this);
            titleRow.setOrientation(LinearLayout.HORIZONTAL);
            titleRow.setGravity(Gravity.CENTER_VERTICAL);
            TextView cityView = new TextView(this);
            cityView.setText(summary.city);
            cityView.setTextSize(16);
            cityView.setTypeface(Typeface.DEFAULT_BOLD);
            cityView.setTextColor(ink);
            cityView.setMaxLines(2);
            cityView.setEllipsize(TextUtils.TruncateAt.END);
            boolean isActive = name.equals(activeMap);
            titleRow.addView(cityView, isActive
                ? new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                : new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            if (isActive) {
                TextView badge = new TextView(this);
                badge.setText("当前打开");
                badge.setTextSize(11);
                badge.setTypeface(Typeface.DEFAULT_BOLD);
                badge.setTextColor(accent);
                badge.setBackgroundResource(R.drawable.badge_pill);
                badge.setPadding(dp(8), dp(2), dp(8), dp(2));
                LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                blp.setMarginStart(dp(8));
                titleRow.addView(badge, blp);
            }
            content.addView(titleRow);

            if (!summary.stats.isEmpty()) {
                TextView statsView = new TextView(this);
                statsView.setText(summary.stats);
                statsView.setTextSize(13);
                statsView.setTextColor(secondary);
                statsView.setPadding(0, dp(3), 0, 0);
                content.addView(statsView);
            }

            TextView metaView = new TextView(this);
            metaView.setText(date.format(new Date(file.lastModified())) + " · " + size(file.length()));
            metaView.setTextSize(12);
            metaView.setTextColor(muted);
            metaView.setPadding(0, dp(3), 0, 0);
            content.addView(metaView);

            card.addView(content, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            Button remove = new Button(this, null, android.R.attr.borderlessButtonStyle);
            remove.setText("移除");
            remove.setAllCaps(false);
            remove.setTextColor(danger);
            remove.setMinWidth(dp(56));
            remove.setMinHeight(dp(48));
            remove.setOnClickListener(v -> new AlertDialog.Builder(this)
                .setTitle("移除本机地图")
                .setMessage("从本机移除「" + summary.city + "」？")
                .setNegativeButton("取消", null)
                .setPositiveButton("移除", (dialog, which) -> {
                    if (file.delete()) listMaps();
                    else setCodeError("无法移除地图");
                }).show());
            card.addView(remove);

            LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            clp.bottomMargin = dp(10);
            savedList.addView(card, clp);
        }
    }

    private void receive(Uri uri, String host, String expected) {
        boolean checkOnly = updateOnly;
        stopDiscovery();
        setCodeError("");
        showState("transfer");
        progress.setIndeterminate(true);
        title.setText(uri == null ? "正在连接电脑…" : "正在读取地图…");
        if (checkOnly) {
            title.setText(R.string.about_checking);
            cancel.setText(android.R.string.cancel);
        }
        status.setText("");
        int id = ++generation;
        job = worker.submit(() -> {
            File temp = null;
            try {
                if (uri != null) {
                    temp = new File(getCacheDir(), "incoming.part");
                    try (InputStream input = getContentResolver().openInputStream(uri)) {
                        if (input == null) throw new IOException("无法打开文件");
                        copy(input, temp, null, id);
                    }
                    post(id, this::openMap);
                    return;
                }
                PhoneLink link = PhoneLink.read(host);
                if (expected != null && !link.code.equals(expected)) throw new IOException("电脑已更换地图，请重新连接");
                if (Thread.currentThread().isInterrupted()) return;
                post(id, () -> {
                    prefs.edit().putString("lastCode", link.code).putString("lastHost", link.host)
                        .putString("lastEndpoint", link.endpoint()).apply();
                    if (checkOnly) { home(); showUpdate(link, null); }
                });
                if (checkOnly) return;
                if (link.size > getFilesDir().getUsableSpace()) throw new IOException("手机储存空间不足");
                post(id, () -> title.setText("正在接收 " + link.name));
                temp = File.createTempFile("download-", ".part", getCacheDir());
                HttpURLConnection connection = download = link.connect();
                try (InputStream input = connection.getInputStream()) {
                    copy(input, temp, link, id);
                } finally { connection.disconnect(); download = null; }
                // 只发布已完整接收并建好索引的文件。每次接收独立保存，同名城市也能保留不同版本。
                String city = link.name.replaceAll("[/\\\\\\p{Cc}\\p{Cf}]", "_");
                if (city.length() > 70) city = city.substring(0, 70);
                String name = temp.getName().replace(".part", "-") + city + ".html";
                File saved = new File(getFilesDir(), name);
                if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
                Files.move(temp.toPath(), saved.toPath(), StandardCopyOption.ATOMIC_MOVE);
                post(id, () -> showUpdate(link, () -> {
                    if (prefs.getBoolean("open", true)) { openSaved(saved); return; }
                    title.setText(link.name);
                    status.setText(link.detail(this, "已保存到本机 · " + size(link.size)));
                    action("received", "打开地图", () -> openSaved(saved));
                }));
            } catch (IOException | SecurityException e) {
                if (temp != null) temp.delete();
                post(id, () -> {
                    if (checkOnly) { requestCode(true); return; }
                    title.setText("接收失败");
                    status.setText(e instanceof java.net.SocketException || e instanceof java.net.SocketTimeoutException
                        ? "无法连接电脑，请检查网络和电脑上的发送窗口。" : e.getMessage());
                    action("failed", "重试", () -> receive(uri, host, expected));
                });
            }
        });
    }

    private void action(String mode, String text, Runnable run) {
        showState(mode);
        primary.setText(text);
        primary.setOnClickListener(v -> run.run());
    }

    private void copy(InputStream input, File file, PhoneLink link, int id) throws IOException {
        MapFile scene = new MapFile();
        long total = 0;
        int last = -1;
        try (OutputStream output = new FileOutputStream(file)) {
            byte[] buffer = new byte[128 * 1024];
            while (true) {
                if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
                int n;
                try { n = input.read(buffer); }
                catch (IOException e) {
                    throw new IOException(link == null ? "读取地图失败，请重新选择文件" : "接收中断，请重试", e);
                }
                if (n < 0) break;
                if (n == 0) continue;
                if (link != null && n > link.size - total) throw new IOException("地图大小已变化");
                scene.scan(buffer, n, total);
                output.write(buffer, 0, n);
                total += n;
                if (link == null) continue;
                int percent = (int)(total * 100 / link.size);
                if (percent != last) {
                    last = percent;
                    long received = total;
                    post(id, () -> {
                        status.setText(size(received) + " / " + size(link.size) + " · " + percent + "%");
                        progress.setIndeterminate(false);
                        progress.setProgress(percent);
                    });
                }
            }
        }
        if (link != null && total != link.size) throw new IOException("接收中断，请重试");
        post(id, () -> {
            showState("saving");
            title.setText("正在保存到本机…");
            progress.setIndeterminate(true);
            status.setText("");
        });
        scene.save(file);
    }
}
