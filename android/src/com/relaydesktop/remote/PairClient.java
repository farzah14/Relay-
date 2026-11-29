package com.relaydesktop.remote;

import android.net.Uri;

import java.io.ByteArrayOutputStream;
import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.Proxy;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Arrays;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

import org.json.JSONArray;
import org.json.JSONObject;

final class PairClient implements AutoCloseable {
    static int responseLimit(String path) {
        return "/screen/frame".equals(path) ? 96_000 : 8192;
    }
    enum Field { ADDRESS, IDENTITY, CODE }

    static final class InvalidDetails extends IllegalArgumentException {
        private static final long serialVersionUID = 1L;
        final Field field;

        InvalidDetails(Field field, String message) {
            super(message);
            this.field = field;
        }
    }

    static final class Details {
        final String address;
        final String code;
        final byte[] pin;

        Details(String address, String identity, String code) {
            this.address = normalizeAddress(address);
            this.code = code == null ? "" : code.trim();
            if (!this.code.matches("[0-9]{6}")) {
                throw new InvalidDetails(Field.CODE, "Enter the six-digit pairing code.");
            }
            String hex = identity == null ? "" : identity.replaceAll("[\\s:-]", "");
            if (!hex.matches("(?:[0-9A-Fa-f]{16}|[0-9A-Fa-f]{64})")) {
                throw new InvalidDetails(Field.IDENTITY, "Enter the computer ID shown in Relay.");
            }
            pin = fingerprintBytes(hex);
        }

        static Details fromQr(String text) {
            if (text == null || text.length() > 1024) {
                throw new IllegalArgumentException("Scan the QR code shown in Relay Desktop.");
            }
            Uri uri = Uri.parse(text.trim());
            if (!"relay".equals(uri.getScheme()) || !"pair".equals(uri.getHost())) {
                throw new IllegalArgumentException("Scan the QR code shown in Relay Desktop.");
            }
            return new Details(uri.getQueryParameter("address"), uri.getQueryParameter("fingerprint"),
                    uri.getQueryParameter("code"));
        }

        private static String normalizeAddress(String input) {
            String message = "Enter your computer’s private IPv4 address, for example 192.168.1.23:8765.";
            String value = input == null ? "" : input.trim();
            if (!value.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}(:[0-9]{1,5})?")) {
                throw new InvalidDetails(Field.ADDRESS, message);
            }
            String[] parts = value.split(":");
            String[] fields = parts[0].split("\\.");
            int[] octets = new int[4];
            for (int index = 0; index < octets.length; index++) {
                octets[index] = Integer.parseInt(fields[index]);
                if (octets[index] > 255 || !fields[index].equals(Integer.toString(octets[index]))) {
                    throw new InvalidDetails(Field.ADDRESS, message);
                }
            }
            boolean local = octets[0] == 10
                    || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                    || (octets[0] == 192 && octets[1] == 168)
                    || (octets[0] == 169 && octets[1] == 254);
            int port = parts.length == 2 ? Integer.parseInt(parts[1]) : 8765;
            if (!local || port < 1 || port > 65535) {
                throw new InvalidDetails(Field.ADDRESS, message);
            }
            return parts[0] + ":" + port;
        }
    }

    static final class ServerError extends IOException {
        private static final long serialVersionUID = 1L;
        final int status;

        ServerError(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private final Details details;
    private final SSLSocketFactory tls;
    private final InternetTunnel internet;
    private final String invitationSecret;

    PairClient(Details details) throws GeneralSecurityException {
        this.details = details;
        tls = pinnedTls(details.pin);
        internet = null;
        invitationSecret = null;
    }

    PairClient(InternetInvite invite) throws GeneralSecurityException {
        details = null;
        tls = pinnedTls(invite.pin);
        internet = new InternetTunnel(invite, tls);
        invitationSecret = invite.secret;
    }

    static byte[] fingerprintBytes(String hex) {
        byte[] pin = new byte[hex.length() / 2];
        for (int index = 0; index < pin.length; index++) {
            pin[index] = (byte) Integer.parseInt(hex.substring(index * 2, index * 2 + 2), 16);
        }
        return pin;
    }

    private static SSLSocketFactory pinnedTls(byte[] pin) throws GeneralSecurityException {
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{new PinnedTrust(pin)}, null);
        return context.getSocketFactory();
    }

    JSONObject request(String deviceName) throws Exception {
        JSONObject body = new JSONObject().put("device", deviceName);
        if (internet == null) {
            body.put("code", details.code);
        } else {
            body.put("invite", invitationSecret);
        }
        return post("/pair/request", body, null);
    }

    JSONObject check(String requestId) throws Exception {
        return post("/pair/check", new JSONObject().put("request", requestId), null);
    }

    void cancel(String requestId) throws Exception {
        post("/pair/cancel", new JSONObject().put("request", requestId), null);
    }

    void status(String token) throws Exception {
        post("/session/status", new JSONObject(), token);
    }

    JSONObject screen(String token, int after) throws Exception {
        return post("/screen/frame", new JSONObject().put("after", after).put("input", 1), token);
    }

    JSONObject input(String token, String key, JSONArray actions) throws Exception {
        return post("/input/events", new JSONObject().put("key", key).put("actions", actions), token);
    }

    LiveStream stream(String token) throws IOException {
        if (internet != null) return internet.stream(token);
        URI address = URI.create("https://" + details.address);
        Socket raw = new Socket(Proxy.NO_PROXY);
        try {
            raw.connect(new InetSocketAddress(address.getHost(), address.getPort()), 4000);
            raw.setTcpNoDelay(true);
            SSLSocket socket = (SSLSocket) tls.createSocket(raw, address.getHost(), address.getPort(), true);
            SSLParameters parameters = socket.getSSLParameters();
            parameters.setEndpointIdentificationAlgorithm("HTTPS");
            socket.setSSLParameters(parameters);
            socket.setSoTimeout(4000);
            socket.startHandshake();
            return LiveStream.upgrade(socket, new BufferedInputStream(socket.getInputStream(), 32768), details.address, token);
        } catch (IOException failure) {
            try {
                raw.close();
            } catch (IOException ignored) { }
            throw failure;
        }
    }

    void disconnect(String token) throws Exception {
        post("/session/disconnect", new JSONObject(), token);
    }

    private JSONObject post(String path, JSONObject body, String token) throws Exception {
        if (internet != null) {
            return internet.post(path, body, token);
        }
        URL url = URI.create("https://" + details.address + path).toURL();
        HttpsURLConnection connection = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        try {
            byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
            connection.setSSLSocketFactory(tls);
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(4000);
            connection.setReadTimeout(4000);
            connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("Connection", "close");
            if (token != null) {
                connection.setRequestProperty("Authorization", "Bearer " + token);
            }
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(payload.length);
            try (java.io.OutputStream output = connection.getOutputStream()) {
                output.write(payload);
            }

            int status = connection.getResponseCode();
            boolean success = status == 200;
            InputStream incoming = success ? connection.getInputStream() : connection.getErrorStream();
            if (incoming == null) {
                throw new ServerError(status, "The companion could not complete the request.");
            }
            try (InputStream input = incoming; ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[1024];
                for (int count; (count = input.read(buffer)) != -1; ) {
                    if (bytes.size() + count > responseLimit(path)) {
                        throw new IOException("The companion returned an invalid response.");
                    }
                    bytes.write(buffer, 0, count);
                }
                return decodeResponse(status, bytes.toByteArray());
            }
        } finally {
            connection.disconnect();
        }
    }

    static JSONObject decodeResponse(int status, byte[] bytes) throws Exception {
        JSONObject result = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
        if (status != 200) {
            throw new ServerError(status, result.optString("error", "The request was declined."));
        }
        return result;
    }

    @Override public void close() {
        if (internet != null) {
            internet.close();
        }
    }

    private static final class PinnedTrust implements X509TrustManager {
        private final byte[] pin;

        PinnedTrust(byte[] pin) {
            this.pin = pin;
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
            if (chain == null || chain.length == 0) {
                throw new CertificateException("The companion did not supply a certificate.");
            }
            chain[0].checkValidity();
            byte[] fingerprint;
            try {
                fingerprint = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
            } catch (GeneralSecurityException error) {
                throw new CertificateException(error);
            }
            if (!MessageDigest.isEqual(pin, Arrays.copyOf(fingerprint, pin.length))) {
                throw new CertificateException("The computer ID does not match the companion.");
            }
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
            throw new CertificateException("Client certificates are unavailable.");
        }

        @Override
        public X509Certificate[] getAcceptedIssuers() {
            return new X509Certificate[0];
        }
    }
}
