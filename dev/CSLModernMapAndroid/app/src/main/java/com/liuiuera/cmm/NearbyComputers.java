package com.liuiuera.cmm;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.util.Log;

import java.io.IOException;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Consumer;

// Only listen while the receive screen is visible. Never enumerate the subnet.
final class NearbyComputers implements AutoCloseable {
    private static final int PORT = 6868;
    private final Consumer<PhoneLink> found;
    private final String previous;
    private final WifiManager.MulticastLock lock;
    private volatile MulticastSocket socket;
    private volatile boolean stopped;

    NearbyComputers(Context context, String previous, Consumer<PhoneLink> found, Runnable unavailable) {
        this.previous = previous;
        this.found = found;
        WifiManager wifi = context.getApplicationContext().getSystemService(WifiManager.class);
        lock = wifi == null ? null : wifi.createMulticastLock("CMM");
        new Thread(() -> {
            try { listen(); }
            catch (IOException | SecurityException e) {
                if (!stopped) {
                    Log.w(MainActivity.TAG, "LAN discovery unavailable", e);
                    unavailable.run();
                }
            } finally { if (lock != null && lock.isHeld()) lock.release(); }
        }, "CMM-discovery").start();
    }

    private void listen() throws IOException {
        var interfaces = new ArrayList<NetworkInterface>();
        boolean remembered = false;
        for (NetworkInterface nic : Collections.list(NetworkInterface.getNetworkInterfaces())) {
            if (!nic.isUp() || nic.isLoopback() || nic.isPointToPoint() || nic.isVirtual()) continue;
            for (InterfaceAddress address : nic.getInterfaceAddresses()) {
                if (!(address.getAddress() instanceof Inet4Address) || !address.getAddress().isSiteLocalAddress()) continue;
                if (!interfaces.contains(nic)) interfaces.add(nic);
                if (previous != null && sameSubnet(address)) remembered = true;
            }
        }
        if (remembered) new Thread(() -> check(previous, ""), "CMM-direct").start();

        if (lock != null) {
            try { lock.acquire(); }
            catch (SecurityException e) { Log.w(MainActivity.TAG, "Wi-Fi multicast filtering enabled", e); }
        }
        try (var listener = new MulticastSocket(PORT)) {
            socket = listener;
            if (stopped) return;
            InetSocketAddress group = new InetSocketAddress("239.255.68.68", PORT);
            for (NetworkInterface nic : interfaces) {
                try { listener.joinGroup(group, nic); }
                catch (IOException | SecurityException e) {
                    Log.w(MainActivity.TAG, "Cannot join CMM group on " + nic.getName(), e);
                }
            }
            // The wildcard socket can still receive subnet broadcasts without multicast membership.
            var seen = new HashMap<String, String>();
            byte[] buffer = new byte[32];
            while (!stopped) {
                var packet = new DatagramPacket(buffer, buffer.length);
                listener.receive(packet);
                String msg = new String(buffer, 0, packet.getLength(), StandardCharsets.US_ASCII);
                if (!msg.startsWith("CMM/1 ")) continue;
                String host = packet.getAddress().getHostAddress();
                String code = msg.substring(6);
                if (host.equals(PhoneLink.address(code)) && !code.equals(seen.get(host)) && check(host, code))
                    seen.put(host, code);
            }
        }
    }

    private boolean sameSubnet(InterfaceAddress local) {
        byte[] address = local.getAddress().getAddress();
        byte[] target = android.net.InetAddresses.parseNumericAddress(previous).getAddress();
        int prefix = local.getNetworkPrefixLength();
        if (prefix <= 0 || prefix > 30 || Arrays.equals(address, target)) return false;
        int mask = -1 << (32 - prefix);
        int ip = java.nio.ByteBuffer.wrap(target).getInt();
        return (ip & mask) == (java.nio.ByteBuffer.wrap(address).getInt() & mask)
                && (ip & ~mask) != 0 && (ip & ~mask) != ~mask;
    }

    private boolean check(String host, String expected) {
        try {
            PhoneLink link = PhoneLink.read(host);
            if (stopped || (!expected.isEmpty() && !link.code.equals(expected))) return false;
            found.accept(link);
            return true;
        } catch (IOException | SecurityException ignored) {
            return false; // A stale address or an export still being prepared.
        }
    }

    @Override public void close() {
        stopped = true;
        MulticastSocket listener = socket;
        if (listener != null) listener.close();
    }
}
