package com.liuiuera.cmm;

import android.net.InetAddresses;
import android.content.Context;
import java.io.IOException;
import java.net.*;
import java.nio.charset.StandardCharsets;
import org.json.*;

final class PhoneLink {
    final String host, code, name, computer;
    final int port;
    private final JSONObject info;
    final long size;

    // Five base-31 characters index 10/8, 172.16/12 and 192.168/16 in order.
    // Compare the whole code, including the share digit, against /info.
    static String address(String code) {
        if (code.length() != 6 || code.charAt(5) < '2' || code.charAt(5) > '9') return null;
        String alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
        int n = 0;
        for (int i = 0; i < 5; i++) {
            int digit = alphabet.indexOf(code.charAt(i));
            if (digit < 0) return null;
            n = n * alphabet.length() + digit;
        }
        if (n >= 0x1110000) return null;
        String prefix = n < 0x1000000 ? "10." + (n >> 16)
                : n < 0x1100000 ? "172." + (16 + ((n >> 16) & 15)) : "192.168";
        return prefix + "." + ((n >> 8) & 255) + "." + (n & 255);
    }

    private PhoneLink(String host, int port, JSONObject info) throws JSONException, IOException {
        this.host = host;
        this.port = port;
        code = info.isNull("code") ? "" : info.optString("code", "");
        name = info.isNull("city") ? "" : info.optString("city", "").trim();
        computer = info.isNull("computer") ? "" : info.optString("computer", "").trim();
        size = info.optLong("size", 0);
        this.info = info;
        if (!host.equals(address(code)) || size <= 0 || name.isEmpty())
            throw new IOException("电脑正在准备地图，请稍后重试");
    }

    String detail(Context context, String base) {
        String stats = MapFile.formatStats(context, info);
        return stats.isEmpty() ? base : stats + "\n" + base;
    }

    static PhoneLink read(String endpoint) throws IOException {
        String[] parts = endpoint.split(":", -1);
        String host = parts[0];
        if (parts.length > 2 || (parts.length == 2 && !parts[1].matches("[0-9]{1,5}"))
                || !host.matches("[0-9.]+") || !InetAddresses.isNumericAddress(host)
                || !InetAddresses.parseNumericAddress(host).isSiteLocalAddress())
            throw new IOException("请输入电脑的局域网地址和端口");
        int port = parts.length == 2 ? Integer.parseInt(parts[1]) : 6868;
        if (port < 1 || port > 65535) throw new IOException("请输入有效的电脑端口");
        HttpURLConnection c = request(host, port, "/info");
        try (var in = c.getInputStream()) {
            byte[] buf = new byte[4096];
            int length = 0;
            while (length < buf.length) {
                int n = in.read(buf, length, buf.length - length);
                if (n < 0) break;
                length += n;
            }
            return new PhoneLink(host, port, new JSONObject(new String(buf, 0, length, StandardCharsets.UTF_8)));
        } catch (JSONException e) {
            throw new IOException("没有找到正在发送的 CMM");
        } finally { c.disconnect(); }
    }

    String endpoint() { return host + ":" + port; }

    HttpURLConnection connect() throws IOException { return request(host, port, "/map"); }

    String androidVersion() { return info.optString("androidVersion", ""); }
    int androidVersionCode() { return info.optInt("androidVersionCode", 0); }
    boolean hasApk() { return info.optLong("apkSize", 0) > 0; }

    private static HttpURLConnection request(String host, int port, String path) throws IOException {
        HttpURLConnection c = (HttpURLConnection)new URL("http", host, port, path).openConnection(Proxy.NO_PROXY);
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setConnectTimeout(3000);
        c.setReadTimeout(15000);
        return c;
    }
}
