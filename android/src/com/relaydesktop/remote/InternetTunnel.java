package com.relaydesktop.remote;

import com.neovisionaries.ws.client.WebSocket;
import com.neovisionaries.ws.client.WebSocketAdapter;
import com.neovisionaries.ws.client.WebSocketException;
import com.neovisionaries.ws.client.WebSocketFactory;
import com.neovisionaries.ws.client.WebSocketFrame;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

final class InternetTunnel implements AutoCloseable {
    private static final int TIMEOUT = 8000;
    private static final int MAX_FRAME = 32768;
    private final InternetInvite invite;
    private final SSLSocketFactory tls;
    private final CountDownLatch paired = new CountDownLatch(1);
    private volatile boolean joined;
    private volatile boolean ended;
    private WebSocket relay;
    private Socket bridge;
    private SSLSocket companion;
    private BufferedInputStream input;
    private boolean opening;

    InternetTunnel(InternetInvite invite, SSLSocketFactory tls) {
        this.invite = invite;
        this.tls = tls;
    }

    JSONObject post(String path, JSONObject body, String token) throws Exception {
        if (companion == null) {
            open();
        }
        if (ended) {
            throw new EOFException("The internet connection ended.");
        }
        byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
        String headers = "POST " + path + " HTTP/1.1\r\nHost: relay-companion\r\n"
                + "Content-Type: application/json\r\nContent-Length: " + payload.length + "\r\n"
                + (token == null ? "" : "Authorization: Bearer " + token + "\r\n") + "\r\n";
        OutputStream output = companion.getOutputStream();
        output.write(headers.getBytes(StandardCharsets.US_ASCII));
        output.write(payload);
        output.flush();

        String reply = readLine();
        if (!reply.matches("HTTP/1\\.1 [0-9]{3}( .*)?")) {
            throw new IOException("The companion returned an invalid response.");
        }
        int status = Integer.parseInt(reply.substring(9, 12));
        int length = -1;
        for (int count = 0; count < 32; count++) {
            String header = readLine();
            if (header.isEmpty()) {
                if (length < 0 || length > PairClient.responseLimit(path)) {
                    throw new IOException("The companion returned an invalid response.");
                }
                byte[] bytes = new byte[length];
                new DataInputStream(input).readFully(bytes);
                return PairClient.decodeResponse(status, bytes);
            }
            if (header.regionMatches(true, 0, "Content-Length:", 0, 15)) {
                String size = header.substring(15).trim();
                if (length >= 0 || !size.matches("[0-9]{1,5}")) {
                    throw new IOException("The companion returned an invalid response.");
                }
                length = Integer.parseInt(size);
            }
        }
        throw new IOException("The companion returned too many headers.");
    }

    private void open() throws Exception {
        if (opening || ended) {
            throw new EOFException("The internet connection ended. Get a new invitation.");
        }
        opening = true;
        InetAddress loopback = InetAddress.getByAddress(new byte[] {127, 0, 0, 1});
        Socket raw = new Socket();
        try (ServerSocket listener = new ServerSocket(0, 1, loopback)) {
            listener.setSoTimeout(TIMEOUT);
            raw.connect(new InetSocketAddress(loopback, listener.getLocalPort()), TIMEOUT);
            bridge = listener.accept();
            if (bridge.getPort() != raw.getLocalPort()) {
                throw new IOException("Could not open the private internet tunnel.");
            }
            OutputStream intoTls = bridge.getOutputStream();
            relay = new WebSocketFactory().setConnectionTimeout(TIMEOUT).setSocketTimeout(TIMEOUT)
                    .setVerifyHostname(true).createSocket(invite.endpoint);
            relay.setPingInterval(5000);
            relay.setFrameQueueSize(8);
            relay.addListener(new WebSocketAdapter() {
                @Override public void onTextMessage(WebSocket websocket, String message) {
                    if ("paired".equals(message) && !joined) {
                        joined = true;
                        paired.countDown();
                    } else {
                        endBridge();
                    }
                }

                @Override public void onBinaryMessage(WebSocket websocket, byte[] bytes) throws IOException {
                    if (!joined || bytes.length > MAX_FRAME) {
                        endBridge();
                        return;
                    }
                    intoTls.write(bytes);
                }

                @Override public void onDisconnected(WebSocket websocket, WebSocketFrame serverFrame,
                                                       WebSocketFrame clientFrame, boolean closedByServer) {
                    endBridge();
                }
            });
            try {
                relay.connect();
            } catch (WebSocketException error) {
                throw new IOException("The invitation is unavailable or the relay could not be reached.", error);
            }
            if (!paired.await(TIMEOUT, TimeUnit.MILLISECONDS) || !joined || ended) {
                throw new IOException("The computer is unavailable. Get a new invitation.");
            }
            Thread sender = new Thread(this::sendFrames, "relay-encrypted-tunnel");
            sender.setDaemon(true);
            sender.start();
            raw.setSoTimeout(TIMEOUT);
            companion = (SSLSocket) tls.createSocket(raw, "relay-companion", 443, true);
            companion.setEnabledProtocols(Arrays.stream(companion.getSupportedProtocols())
                    .filter(protocol -> protocol.equals("TLSv1.2") || protocol.equals("TLSv1.3"))
                    .toArray(String[]::new));
            companion.startHandshake();
            input = new BufferedInputStream(companion.getInputStream());
        } catch (Exception error) {
            close();
            raw.close();
            throw error;
        }
    }

    private void sendFrames() {
        byte[] bytes = new byte[MAX_FRAME];
        try {
            int count;
            while ((count = bridge.getInputStream().read(bytes)) != -1 && !ended) {
                relay.sendBinary(Arrays.copyOf(bytes, count));
            }
        } catch (IOException ignored) {
            // Closing either end releases both reads.
        } finally {
            endBridge();
            relay.disconnect();
        }
    }

    private String readLine() throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        for (int value; (value = input.read()) != -1; ) {
            if (value == '\n') {
                byte[] bytes = line.toByteArray();
                if (bytes.length == 0 || bytes[bytes.length - 1] != '\r') {
                    throw new IOException("The companion returned an invalid response.");
                }
                return new String(bytes, 0, bytes.length - 1, StandardCharsets.US_ASCII);
            }
            if (line.size() >= 4096) {
                throw new IOException("The companion response was too large.");
            }
            line.write(value);
        }
        throw new EOFException("The internet connection ended.");
    }

    private void endBridge() {
        ended = true;
        paired.countDown();
        closeSocket(bridge);
    }

    @Override public void close() {
        endBridge();
        if (relay != null) {
            relay.disconnect();
        }
        closeSocket(companion);
    }

    private static void closeSocket(Socket socket) {
        if (socket != null) {
            try {
                socket.close();
            } catch (IOException ignored) { }
        }
    }
}
