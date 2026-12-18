package dev.cslmodernmap.maptest;

import android.Manifest;
import android.app.*;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.*;
import android.widget.*;
import android.window.OnBackInvokedDispatcher;

import com.google.zxing.BarcodeFormat;
import com.journeyapps.barcodescanner.CameraPreview;
import com.journeyapps.barcodescanner.DecoratedBarcodeView;
import com.journeyapps.barcodescanner.DefaultDecoderFactory;

import java.io.*;
import java.net.HttpURLConnection;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.concurrent.*;

public final class ImportActivity extends Activity {
    private static final int HTML = 1, CAMERA = 2;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private TextView status;
    private View actions, cancel;
    private ProgressBar progress;
    private Dialog scanner;
    private DecoratedBarcodeView camera;
    private Future<?> job;
    private int generation;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.import_map);
        MainActivity.useLightSystemBars(getWindow());
        status = findViewById(R.id.status);
        actions = findViewById(R.id.actions);
        progress = findViewById(R.id.progress);
        cancel = findViewById(R.id.cancel);
        findViewById(R.id.scan).setOnClickListener(v -> {
            if (!getPackageManager().hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)) {
                status.setText("当前设备没有摄像头");
                return;
            }
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) scan();
            else requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA);
        });
        findViewById(R.id.openFile).setOnClickListener(v -> startActivityForResult(
            new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("text/html"), HTML));
        cancel.setOnClickListener(v -> cancelJob());
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, () -> {
                if (job != null) cancelJob();
                else finish();
            });
        }
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() {
        if (job != null) cancelJob();
        else finish();
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] granted) {
        super.onRequestPermissionsResult(code, permissions, granted);
        if (code != CAMERA) return;
        if (granted.length > 0 && granted[0] == PackageManager.PERMISSION_GRANTED) scan();
        else status.setText("扫码需要相机权限");
    }

    private void scan() {
        scanner = new Dialog(this, android.R.style.Theme_Material_NoActionBar);
        camera = new DecoratedBarcodeView(this);
        camera.getBarcodeView().setDecoderFactory(new DefaultDecoderFactory(Collections.singletonList(BarcodeFormat.QR_CODE)));
        camera.setStatusText("请扫描电脑端 CMM 的发送二维码");
        camera.getBarcodeView().addStateListener(new CameraPreview.StateListener() {
            public void previewSized() {}
            public void previewStarted() {}
            public void previewStopped() {}
            public void cameraClosed() {}
            public void cameraError(Exception e) {
                if (scanner != null) scanner.dismiss();
                status.setText("无法启动相机");
            }
        });
        scanner.setContentView(camera);
        scanner.setOnDismissListener(d -> { camera.pause(); camera = null; scanner = null; });
        scanner.show();
        camera.decodeSingle(result -> {
            scanner.dismiss();
            confirm(result.getText());
        });
        camera.resume();
    }

    @Override protected void onPause() {
        if (camera != null) camera.pause();
        super.onPause();
    }

    @Override protected void onResume() {
        super.onResume();
        if (camera != null) camera.resume();
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (result != RESULT_OK || data == null) return;
        Uri uri = data.getData();
        if (uri == null || !"content".equals(uri.getScheme())) {
            status.setText("文件来源不可用，请重新选择");
            return;
        }
        if (code == HTML) receive(uri, null);
    }

    private void confirm(String text) {
        PhoneLink link;
        try { link = new PhoneLink(text); }
        catch (IllegalArgumentException e) { status.setText("请使用 CMM 的局域网发送二维码"); return; }
        String detail = String.format("%s\n%.1f MiB  ·  %s\n\n传输未加密，请确认电脑和手机在同一可信局域网。", link.name, link.size / 1048576.0, link.host);
        new AlertDialog.Builder(this).setTitle("接收地图").setMessage(detail)
            .setNegativeButton("取消", null).setPositiveButton("接收并打开", (d, which) -> receive(null, link)).show();
    }

    private void begin(String message) {
        actions.setVisibility(View.GONE);
        progress.setVisibility(View.VISIBLE);
        cancel.setVisibility(View.VISIBLE);
        progress.setIndeterminate(true);
        status.setText(message);
    }

    private void idle(String message) {
        job = null;
        status.setText(message);
        actions.setVisibility(View.VISIBLE);
        progress.setVisibility(View.GONE);
        cancel.setVisibility(View.GONE);
    }

    private void post(int id, Runnable action) {
        runOnUiThread(() -> { if (generation == id && !isFinishing() && !isDestroyed()) action.run(); });
    }

    private void cancelJob() {
        generation++;
        if (job != null) job.cancel(true);
        idle("已取消导入");
    }

    @Override protected void onDestroy() {
        if (scanner != null) scanner.dismiss();
        generation++;
        worker.shutdownNow();
        super.onDestroy();
    }

    private void receive(Uri uri, PhoneLink link) {
        begin(link == null ? "正在读取地图…" : "正在连接电脑…");
        int id = ++generation;
        job = worker.submit(() -> {
            File temp = new File(getCacheDir(), "incoming.part");
            try {
                if (link == null) {
                    try (InputStream input = getContentResolver().openInputStream(uri)) {
                        if (input == null) throw new IOException("无法打开文件");
                        copy(input, temp, null, id);
                    }
                } else {
                    if (link.size > getFilesDir().getUsableSpace()) throw new IOException("手机储存空间不足");
                    HttpURLConnection connection = link.connect();
                    try {
                        if (connection.getResponseCode() != 200)
                            throw new IOException("二维码已失效或文件已变化，请重新扫码");
                        try (InputStream input = connection.getInputStream()) {
                            copy(input, temp, link, id);
                        }
                    } finally { connection.disconnect(); }
                }
                post(id, () -> { setResult(RESULT_OK); finish(); });
            } catch (IOException | SecurityException e) {
                if (temp.exists() && !temp.delete()) Log.w(MainActivity.TAG, "Failed to remove incomplete import");
                Log.w(MainActivity.TAG, "Map import: " + e.getClass().getSimpleName());
                post(id, () -> idle(e instanceof java.net.SocketException || e instanceof java.net.SocketTimeoutException
                    ? "连接失败，请确认电脑仍在发送、网络可达且防火墙允许连接" : "导入失败 · " + e.getMessage()));
            }
        });
    }

    private void copy(InputStream input, File file, PhoneLink link, int id) throws IOException {
        MessageDigest digest;
        try { digest = link == null ? null : MessageDigest.getInstance("SHA-256"); }
        catch (java.security.NoSuchAlgorithmException e) { throw new AssertionError(e); }
        MapFile scene = new MapFile();
        long total = 0;
        int last = -1;
        try (OutputStream output = new FileOutputStream(file)) {
            byte[] buffer = new byte[128 * 1024];
            for (int n; (n = input.read(buffer)) != -1;) {
                if (n == 0) continue;
                if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
                if (link != null && n > link.size - total) throw new IOException("地图大小与二维码不符");
                scene.scan(buffer, n, total);
                output.write(buffer, 0, n);
                total += n;
                if (link == null) continue;
                digest.update(buffer, 0, n);
                int percent = (int)(total * 100 / link.size);
                if (percent != last) {
                    last = percent;
                    post(id, () -> {
                        status.setText("正在接收地图  " + percent + "%");
                        progress.setIndeterminate(false);
                        progress.setProgress(percent);
                    });
                }
            }
        }
        if (link != null && (total != link.size || !link.sha256.equals(hex(digest.digest()))))
            throw new IOException("文件校验失败，请重新发送");
        scene.save(file);
    }

    private static String hex(byte[] bytes) {
        char[] digits = "0123456789abcdef".toCharArray();
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++) {
            int b = bytes[i] & 0xFF;
            out[i * 2] = digits[b >>> 4];
            out[i * 2 + 1] = digits[b & 0x0F];
        }
        return new String(out);
    }
}
