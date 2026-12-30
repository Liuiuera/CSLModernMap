package com.liuiuera.cmm;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.os.ParcelFileDescriptor;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.Base64;
import android.util.Base64InputStream;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.text.NumberFormat;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.StringJoiner;
import java.util.zip.GZIPInputStream;
import org.json.JSONException;
import org.json.JSONObject;

final class MapFile {
    private static final String CITY = "<script type=\"application/json\" id=\"cmm-city\">";
    private static final String XATTR_CHUNKS = "user.cmm.chunks";
    private static final String SCENE_KEY = "__scene__";
    private static final byte[] SCENE_START = "<script type=\"application/json\" id=\"cmm-scene\">".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] CHUNK_START = "<script type=\"application/octet-stream\" data-cmm-chunk=\"".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] MODULE_START = "<script type=\"module\">".getBytes(StandardCharsets.US_ASCII);
    private static final byte[] SCRIPT_END = "</script>".getBytes(StandardCharsets.US_ASCII);

    private static final int STATE_SEEK_SCENE = 0;
    private static final int STATE_IN_SCENE = 1;
    private static final int STATE_SEEK_NEXT = 2;
    private static final int STATE_READ_CHUNK_ID = 3;
    private static final int STATE_EXPECT_GT = 4;
    private static final int STATE_IN_CHUNK = 5;
    private static final int STATE_DONE = 6;

    private int state = STATE_SEEK_SCENE;
    private int matched = 0;
    private int altMatched = 0;
    private long currentStart = -1;
    private final ByteArrayOutputStream idBuffer = new ByteArrayOutputStream(64);
    private String currentId;
    private final Map<String, long[]> entries = new LinkedHashMap<>();

    private static final byte[] LEGACY_START = "<script>window.__CSL_SCENE__=".getBytes(StandardCharsets.US_ASCII);
    private boolean legacy;

    void scan(byte[] data, int count, long position) throws IOException {
        if (state == STATE_DONE) return;
        int i = 0;
        while (i < count && state != STATE_DONE) {
            byte b = data[i];
            switch (state) {
                case STATE_SEEK_SCENE -> {
                    altMatched = b == LEGACY_START[altMatched] ? altMatched + 1 : b == '<' ? 1 : 0;
                    if (altMatched == LEGACY_START.length) {
                        legacy = true;
                        currentStart = position + i + 1;
                        matched = 0;
                        state = STATE_IN_SCENE;
                    } else if (b == SCENE_START[matched]) {
                        if (++matched == SCENE_START.length) {
                            currentStart = position + i + 1;
                            matched = 0;
                            state = STATE_IN_SCENE;
                        }
                    } else {
                        matched = (b == SCENE_START[0]) ? 1 : 0;
                    }
                    i++;
                }
                case STATE_IN_SCENE -> {
                    if (matched == 0 && b != '<') {
                        i++;
                        continue;
                    }
                    if (b == SCRIPT_END[matched]) {
                        if (++matched == SCRIPT_END.length) {
                            long end = position + i + 1 - SCRIPT_END.length;
                            // Old exports terminate the assignment with a semicolon.
                            entries.put(SCENE_KEY, new long[]{currentStart, end - currentStart - (legacy ? 1 : 0)});
                            matched = 0;
                            altMatched = 0;
                            state = legacy ? STATE_DONE : STATE_SEEK_NEXT;
                        }
                    } else {
                        matched = (b == SCRIPT_END[0]) ? 1 : 0;
                    }
                    i++;
                }
                case STATE_SEEK_NEXT -> {
                    if (b == CHUNK_START[matched]) {
                        if (++matched == CHUNK_START.length) {
                            matched = 0;
                            altMatched = 0;
                            idBuffer.reset();
                            state = STATE_READ_CHUNK_ID;
                            i++;
                            continue;
                        }
                    } else {
                        matched = (b == CHUNK_START[0]) ? 1 : 0;
                    }
                    if (b == MODULE_START[altMatched]) {
                        if (++altMatched == MODULE_START.length) {
                            state = STATE_DONE;
                        }
                    } else {
                        altMatched = (b == MODULE_START[0]) ? 1 : 0;
                    }
                    i++;
                }
                case STATE_READ_CHUNK_ID -> {
                    if (b == '"') {
                        currentId = new String(idBuffer.toByteArray(), StandardCharsets.UTF_8);
                        state = STATE_EXPECT_GT;
                    } else {
                        if (idBuffer.size() > 255) throw new IOException("Chunk id too long");
                        idBuffer.write(b);
                    }
                    i++;
                }
                case STATE_EXPECT_GT -> {
                    if (b == '>') {
                        currentStart = position + i + 1;
                        matched = 0;
                        state = STATE_IN_CHUNK;
                    } else {
                        matched = 0;
                        altMatched = 0;
                        state = STATE_SEEK_NEXT;
                    }
                    i++;
                }
                case STATE_IN_CHUNK -> {
                    if (matched == 0) {
                        while (i < count && data[i] != '<') i++;
                        if (i >= count) break;
                        b = data[i];
                    }
                    if (b == SCRIPT_END[matched]) {
                        if (++matched == SCRIPT_END.length) {
                            long end = position + i + 1 - SCRIPT_END.length;
                            if (entries.containsKey(currentId) || end <= currentStart) throw new IOException("Invalid map chunk");
                            entries.put(currentId, new long[]{currentStart, end - currentStart});
                            matched = 0;
                            altMatched = 0;
                            state = STATE_SEEK_NEXT;
                        }
                    } else {
                        matched = (b == SCRIPT_END[0]) ? 1 : 0;
                    }
                    i++;
                }
            }
        }
    }

    private byte[] encodeIndex() throws IOException {
        if (state != STATE_DONE || !entries.containsKey(SCENE_KEY)) throw new IOException("请选择 CMM 导出的完整 HTML 地图");
        ByteArrayOutputStream out = new ByteArrayOutputStream(entries.size() * 40 + 8);
        DataOutputStream dos = new DataOutputStream(out);
        dos.writeShort(entries.size());
        for (Map.Entry<String, long[]> entry : entries.entrySet()) {
            byte[] keyBytes = entry.getKey().getBytes(StandardCharsets.UTF_8);
            dos.writeShort(keyBytes.length);
            dos.write(keyBytes);
            dos.writeLong(entry.getValue()[0]);
            dos.writeLong(entry.getValue()[1]);
        }
        dos.flush();
        return out.toByteArray();
    }

    private static Map<String, long[]> decodeIndex(byte[] raw) throws IOException {
        DataInputStream dis = new DataInputStream(new ByteArrayInputStream(raw));
        int size = dis.readUnsignedShort();
        Map<String, long[]> map = new LinkedHashMap<>(size);
        for (int i = 0; i < size; i++) {
            int klen = dis.readUnsignedShort();
            byte[] kbytes = new byte[klen];
            dis.readFully(kbytes);
            long off = dis.readLong();
            long len = dis.readLong();
            map.put(new String(kbytes, StandardCharsets.UTF_8), new long[]{off, len});
        }
        return map;
    }

    byte[] save(File file) throws IOException {
        byte[] encoded = encodeIndex();
        try {
            Os.setxattr(file.getPath(), XATTR_CHUNKS, encoded, 0);
        } catch (ErrnoException e) {
            // Some filesystems limit attributes to one block. Open large maps
            // by scanning once and sharing that index for the Viewer session.
            if (e.errno != OsConstants.E2BIG && e.errno != OsConstants.ENOSPC && e.errno != OsConstants.ERANGE)
                throw new IOException("无法保存地图索引", e);
        }
        return encoded;
    }

    static Map<String, long[]> index(File file) throws IOException {
        byte[] raw = null;
        try {
            raw = Os.getxattr(file.getPath(), XATTR_CHUNKS);
        } catch (ErrnoException e) {
            if (e.errno != OsConstants.ENODATA) throw new IOException("无法读取地图索引", e);
        }
        Map<String, long[]> parsed;
        if (raw != null) {
            parsed = decodeIndex(raw);
        } else {
            MapFile scanner = new MapFile();
            try (InputStream input = new FileInputStream(file)) {
                byte[] block = new byte[128 * 1024];
                long position = 0;
                for (int n; scanner.state != STATE_DONE && (n = input.read(block)) != -1; position += n)
                    scanner.scan(block, n, position);
            }
            scanner.save(file);
            parsed = new LinkedHashMap<>(scanner.entries);
        }
        return parsed;
    }

    private static InputStream openSlice(File file, Map<String, long[]> index, String key,
                                         long offset, Long length) throws IOException {
        long[] range = index.get(key);
        if (range == null) throw new FileNotFoundException("Missing map entry: " + key);
        long size = length == null ? range[1] : length;
        if (offset < 0 || offset > range[1] || size < 0 || size > range[1] - offset)
            throw new IOException("Invalid map entry range: " + key);
        ParcelFileDescriptor fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
        return new AssetFileDescriptor(fd, range[0] + offset, size).createInputStream();
    }

    static InputStream openScene(File file, Map<String, long[]> index) throws IOException {
        return openSlice(file, index, SCENE_KEY, 0, null);
    }

    static InputStream openTile(File file, Map<String, long[]> index, String key,
                                String start, String length) throws IOException {
        try {
            return openSlice(file, index, key, Long.parseLong(start), Long.parseLong(length));
        } catch (NumberFormatException e) {
            throw new IOException("Invalid tile range: " + key, e);
        }
    }

    static InputStream openChunk(File file, Map<String, long[]> index, String chunkId, boolean gunzip) throws IOException {
        InputStream b64 = new Base64InputStream(openSlice(file, index, chunkId, 0, null), Base64.DEFAULT);
        return gunzip ? new GZIPInputStream(b64, 16384) : b64;
    }

    static String formatStats(Context context, JSONObject data) {
        if (data == null) return "";
        long population = data.isNull("population") ? -1 : data.optLong("population", -1);
        long buildings = data.isNull("buildings") ? -1 : data.optLong("buildings", -1);
        StringJoiner stats = new StringJoiner(" · ");
        Locale locale = context.getResources().getConfiguration().getLocales().get(0);
        NumberFormat numbers = NumberFormat.getIntegerInstance(locale);
        if (population >= 0) stats.add(context.getString(R.string.city_population, numbers.format(population)));
        if (buildings >= 0) stats.add(context.getString(R.string.city_buildings, numbers.format(buildings)));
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

    static Summary summary(Context context, File file, String fallback) {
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
            return new Summary(city.isEmpty() ? fallback : city, formatStats(context, data));
        } catch (IOException | JSONException e) {
            return title;
        }
    }
}
