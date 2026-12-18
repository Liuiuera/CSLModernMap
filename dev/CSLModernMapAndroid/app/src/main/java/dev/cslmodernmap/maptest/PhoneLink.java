package dev.cslmodernmap.maptest;

import android.net.InetAddresses;
import android.net.Uri;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;

final class PhoneLink {
    final String name, host, sha256;
    final int port;
    final long size;
    private final String token;

    PhoneLink(String text) {
        if (text.length() > 1800) throw new IllegalArgumentException();
        Uri uri = Uri.parse(text);
        host = uri.getHost();
        port = uri.getPort();
        if (!"cmm".equals(uri.getScheme()) || host == null || !host.matches("[0-9.]+")
                || !InetAddresses.parseNumericAddress(host).isSiteLocalAddress()
                || port < 1 || port > 65535 || !"/map".equals(uri.getPath())
                || uri.getUserInfo() != null || uri.getFragment() != null)
            throw new IllegalArgumentException();
        name = uri.getQueryParameter("name");
        sha256 = uri.getQueryParameter("sha256");
        token = uri.getQueryParameter("token");
        size = Long.parseLong(uri.getQueryParameter("size"));
        if (name == null || name.trim().isEmpty() || name.length() > 160 || name.chars().anyMatch(Character::isISOControl)
                || size <= 0 || sha256 == null || !sha256.matches("[0-9a-f]{64}")
                || token == null || !token.matches("[A-Za-z0-9_-]{32}"))
            throw new IllegalArgumentException();
    }

    HttpURLConnection connect() throws IOException {
        HttpURLConnection connection = (HttpURLConnection)new URL("http", host, port, "/map").openConnection(Proxy.NO_PROXY);
        connection.setInstanceFollowRedirects(false);
        connection.setRequestProperty("Authorization", "Bearer " + token);
        connection.setUseCaches(false);
        connection.setConnectTimeout(6000);
        connection.setReadTimeout(15000);
        return connection;
    }
}
