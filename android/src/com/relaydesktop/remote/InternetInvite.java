package com.relaydesktop.remote;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

import org.json.JSONObject;

final class InternetInvite {
    static final String PREFIX = "relay-invite-v1:";
    final URI endpoint;
    final String secret;
    final byte[] pin;

    InternetInvite(String text) {
        String invalid = "Paste the full invitation copied from Relay on your computer.";
        String value = text == null ? "" : text.trim();
        if (!value.startsWith(PREFIX) || value.length() > 1600) {
            throw new IllegalArgumentException(invalid);
        }
        try {
            byte[] payload = Base64.getUrlDecoder().decode(value.substring(PREFIX.length()));
            JSONObject data = new JSONObject(new String(payload, StandardCharsets.UTF_8));
            URI relay = URI.create(data.getString("relay"));
            int port = relay.getPort();
            if (!"wss".equals(relay.getScheme()) || relay.getHost() == null || relay.getRawUserInfo() != null
                    || relay.getRawQuery() != null || relay.getRawFragment() != null
                    || !relay.getRawPath().isEmpty() || port == 0 || port > 65535) {
                throw new IllegalArgumentException(invalid);
            }
            String room = data.getString("room");
            secret = data.getString("secret");
            String fingerprint = data.getString("fingerprint");
            if (!room.matches("[A-Za-z0-9_-]{43}") || !secret.matches("[A-Za-z0-9_-]{43}")
                    || !fingerprint.matches("[0-9A-Fa-f]{64}")) {
                throw new IllegalArgumentException(invalid);
            }
            pin = PairClient.fingerprintBytes(fingerprint);
            endpoint = URI.create(relay + "/v1/join/" + room);
        } catch (Exception error) {
            throw new IllegalArgumentException(invalid, error);
        }
    }
}
