package com.liuiuera.cmm;

import android.content.res.AssetFileDescriptor;
import android.os.ParcelFileDescriptor;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import java.io.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.StringJoiner;
import org.json.JSONException;
import org.json.JSONObject;

final class MapFile {
    private static final String CITY = "<script type=\"application/json\" id=\"cmm-city\">";
    private static final String RANGE = "user.cmm.scene";
    private static final byte[] START = "<script>window.__CSL_SCENE__=".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] END = ";</script>".getBytes(StandardCharsets.US_ASCII);
    private long offset, length = -1;
    private int matched;

    // 两个标记的首字节都只出现一次，跨块时只需保留已匹配的长度。
    void scan(byte[] data, int count, long position) {
        if (length >= 0) return;
        byte[] marker = offset == 0 ? START : END;
        for (int i = 0; i < count; i++) {
            if (data[i] != marker[matched]) {
                matched = data[i] == marker[0] ? 1 : 0;
                continue;
            }
            if (++matched != marker.length) continue;
            if (marker == END) {
                length = position + i + 1 - END.length - offset;
                return;
            }
            offset = position + i + 1;
            marker = END;
            matched = 0;
        }
    }

    // 索引随私有文件原子移动，不改变 HTML 内容，也不会与上一次导入的地图混用。
    byte[] save(File file) throws IOException {
        if (length <= 0) throw new IOException("请选择 CMM 导出的完整 HTML 地图");
        byte[] range = ByteBuffer.allocate(16).putLong(offset).putLong(length).array();
        try {
            Os.setxattr(file.getPath(), RANGE, range, 0);
        } catch (ErrnoException e) {
            throw new IOException("无法保存地图索引", e);
        }
        return range;
    }

    private static byte[] range(File file) throws IOException {
        try {
            return Os.getxattr(file.getPath(), RANGE);
        } catch (ErrnoException e) {
            if (e.errno != OsConstants.ENODATA) throw new IOException("无法读取地图索引", e);
        }
        // 升级前已保存在应用内的地图，首次打开时补建索引。
        MapFile scene = new MapFile();
        try (InputStream input = new FileInputStream(file)) {
            byte[] block = new byte[128 * 1024];
            long position = 0;
            for (int n; scene.length < 0 && (n = input.read(block)) != -1; position += n)
                scene.scan(block, n, position);
        }
        return scene.save(file);
    }

    static String formatStats(JSONObject data) {
        if (data == null) return "";
        long population = data.isNull("population") ? -1 : data.optLong("population", -1);
        long buildings = data.isNull("buildings") ? -1 : data.optLong("buildings", -1);
        StringJoiner stats = new StringJoiner(" · ");
        if (population >= 0) stats.add(String.format(Locale.CHINA, "人口 %,d", population));
        if (buildings >= 0) stats.add(String.format(Locale.CHINA, "建筑 %,d", buildings));
        return stats.toString();
    }

    static final class Summary {
        final String city;
        final String stats;

        Summary(String city, String stats) {
            this.city = city;
            this.stats = stats;
        }

        String withSize(String detail) {
            return stats.isEmpty() ? detail : stats + "\n" + detail;
        }
    }

    static Summary summary(File file, String fallback) {
        Summary title = new Summary(fallback, "");
        try (InputStream in = new FileInputStream(file)) {
            byte[] head = new byte[8192];
            int count = 0;
            while (count < head.length) {
                int n = in.read(head, count, head.length - count);
                if (n < 0) break;
                count += n;
            }
            if (count <= 0) return title;
            String text = new String(head, 0, count, StandardCharsets.UTF_8);
            int start = text.indexOf(CITY);
            if (start < 0) return title;
            int end = text.indexOf("</script>", start);
            if (end < 0) return title;
            JSONObject data = new JSONObject(text.substring(start + CITY.length(), end));
            String city = data.isNull("city") ? "" : data.optString("city", "").trim();
            return new Summary(city.isEmpty() ? fallback : city, formatStats(data));
        } catch (IOException | JSONException e) {
            return title;
        }
    }

    static InputStream open(File file) throws IOException {
        ByteBuffer range = ByteBuffer.wrap(range(file));
        ParcelFileDescriptor fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
        return new AssetFileDescriptor(fd, range.getLong(), range.getLong()).createInputStream();
    }
}
