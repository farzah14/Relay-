package com.relaydesktop.remote;

import android.os.SystemClock;

import org.json.JSONObject;
import org.json.JSONArray;

import java.io.ByteArrayOutputStream;
import java.util.Arrays;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

import javax.net.ssl.SSLSocket;

final class LiveStream implements AutoCloseable {
    private static final String UPGRADE = "relay-stream/1";
    private static final int MAX_JPEG = 70_500;
    private static final int MAX_H264 = 256_000;
    private static final int VIDEO_CHUNK = 4096;
    private static final int H264_CHUNK = 16_384;
    private static final int MAX_STATUS = 8192;
    private static final int MAX_INPUT = 6144;
    static final int INPUT_WINDOW = 4;

    interface Listener {
        void status(JSONObject status);
        default void rtc(JSONObject signal) {}
        void frame(byte[] jpeg, Runnable ack);
        void h264(boolean keyframe, int width, int height, byte[] annexB, Runnable ack);
        void ended(Exception failure);
    }

    private final SSLSocket socket;
    private final DataInputStream input;
    private final OutputStream output;
    private final ScheduledExecutorService writer = Executors.newSingleThreadScheduledExecutor();
    private final ArrayDeque<Consumer<JSONObject>> inputReplies = new ArrayDeque<>();
    private final AtomicBoolean closed = new AtomicBoolean();
    private volatile long lastReceived = SystemClock.elapsedRealtime();
    private volatile Listener listener;
    private boolean foreground;
    boolean rtcSupported;
    void rtc(JSONObject message) {
        byte[] bytes = message.toString().getBytes(StandardCharsets.UTF_8);
        if (rtcSupported && bytes.length <= 65536) enqueue(() -> write('W', bytes));
    }

    static LiveStream upgrade(SSLSocket socket, InputStream input, String authority, String token) throws IOException {
        return upgrade(socket,input,authority,token,false);
    }
    static LiveStream upgrade(SSLSocket socket, InputStream input, String authority, String token, boolean internet) throws IOException {
        OutputStream output = socket.getOutputStream();
        String codecs = VideoDecoder.isAvailable() ? "h264,jpeg" : "jpeg";
        String request = "POST /session/stream HTTP/1.1\r\nHost: " + authority + "\r\n"
                + "Connection: Upgrade\r\nUpgrade: " + UPGRADE + "\r\n"
                + (internet ? "X-Relay-WebRTC: 1\r\n" : "")
                + "X-Relay-Codecs: " + codecs + "\r\n"
                + "Authorization: Bearer " + token + "\r\nContent-Length: 0\r\n\r\n";
        output.write(request.getBytes(StandardCharsets.US_ASCII));
        output.flush();
        if (!readLine(input).matches("HTTP/1\\.1 101( .*)?")) {
            throw new IOException("The companion could not start the live connection.");
        }
        boolean upgraded = false;
        boolean rtcSupported = false;
        for (int count = 0; count < 32; count++) {
            String header = readLine(input);
            if (header.isEmpty()) {
                if (!upgraded) break;
                socket.setSoTimeout(0);
                LiveStream stream = new LiveStream(socket, input, output);
                stream.rtcSupported = rtcSupported;
                return stream;
            }
            if (header.equalsIgnoreCase("Upgrade: " + UPGRADE)) upgraded = true;
            if (header.equalsIgnoreCase("X-Relay-WebRTC: 1")) rtcSupported = true;
        }
        throw new IOException("The companion returned an invalid live connection.");
    }

    private LiveStream(SSLSocket socket, InputStream input, OutputStream output) {
        this.socket = socket;
        this.input = new DataInputStream(input);
        this.output = output;
    }

    synchronized void start(Listener events, boolean visible) {
        if (closed.get()) {
            events.ended(new IOException("The live connection ended before it could start."));
            return;
        }
        listener = events;
        writer.scheduleWithFixedDelay(() -> {
            if (foreground && !closed.get()) {
                if (SystemClock.elapsedRealtime() - lastReceived > 16_000) {
                    fail(new IOException("The live connection timed out."));
                } else {
                    write('P', new byte[] {1});
                }
            }
        }, 4, 4, TimeUnit.SECONDS);
        setForeground(visible);
        Thread reader = new Thread(this::read, "relay-live-reader");
        reader.setDaemon(true);
        reader.start();
    }

    void setForeground(boolean visible) {
        enqueue(() -> {
            if (visible && !foreground) lastReceived = SystemClock.elapsedRealtime();
            foreground = visible;
            write('P', new byte[] {(byte) (visible ? 1 : 0)});
        });
    }

    void requestKeyframe() {
        enqueue(() -> write('R', new byte[0]));
    }

    void fallbackToJpeg() {
        enqueue(() -> write('C', new byte[] {0}));
    }

    private Runnable ackOnce() {
        AtomicBoolean sent = new AtomicBoolean();
        return () -> {
            if (sent.compareAndSet(false, true)) enqueue(() -> write('F', new byte[0]));
        };
    }

    void input(String key, JSONArray actions, Consumer<JSONObject> reply) {
        Map<String, Object> body = new HashMap<>();
        body.put("key", key);
        body.put("actions", actions);
        byte[] bytes = new JSONObject(body).toString().getBytes(StandardCharsets.UTF_8);
        enqueue(() -> {
            synchronized (inputReplies) {
                if (bytes.length > MAX_INPUT || inputReplies.size() >= INPUT_WINDOW) {
                    fail(new IOException("Could not queue live input."));
                    return;
                }
                inputReplies.addLast(reply);
            }
            write('I', bytes);
        });
    }

    private void enqueue(Runnable task) {
        try {
            writer.execute(task);
        } catch (RejectedExecutionException ignored) {
            // Closing the stream also shuts down its writer.
        }
    }

    private void write(int kind, byte[] payload) {
        if (closed.get()) return;
        try {
            byte[] packet = ByteBuffer.allocate(5 + payload.length)
                    .put((byte) kind).putInt(payload.length).put(payload).array();
            output.write(packet);
            output.flush();
        } catch (IOException failure) {
            fail(failure);
        }
    }

    private void read() {
        byte[] jpeg = new byte[MAX_JPEG];
        byte[] h264 = null;
        int jpegLength = 0;
        int h264Length = 0;
        boolean sharing = false;
        try {
            while (!closed.get()) {
                int kind = input.readUnsignedByte();
                int length = input.readInt();
                lastReceived = SystemClock.elapsedRealtime();
                if (kind == 'P' && length == 0) continue;
                boolean jpegPacket = kind == 'F' || kind == 'V';
                boolean h264Packet = kind == 'H' || kind == 'E';
                int limit = jpegPacket ? VIDEO_CHUNK : h264Packet ? H264_CHUNK
                        : kind == 'W' && rtcSupported ? 65536 : (kind == 'S' || kind == 'A') ? MAX_STATUS : 0;
                if (length < 1 || length > limit) throw new IOException("Invalid live message.");
                if (jpegPacket) {
                    if (jpegLength + length > MAX_JPEG) throw new IOException("The live frame was too large.");
                    input.readFully(jpeg, jpegLength, length);
                    lastReceived = SystemClock.elapsedRealtime();
                    jpegLength += length;
                    if (kind == 'F') {
                        if (sharing) listener.frame(Arrays.copyOf(jpeg, jpegLength), ackOnce());
                        else enqueue(() -> write('F', new byte[0]));
                        jpegLength = 0;
                    }
                } else if (h264Packet) {
                    if (h264 == null) h264 = new byte[MAX_H264];
                    if (h264Length + length > MAX_H264) throw new IOException("The H.264 frame was too large.");
                    input.readFully(h264, h264Length, length);
                    lastReceived = SystemClock.elapsedRealtime();
                    h264Length += length;
                    if (kind == 'E') {
                        if (sharing && h264Length > 5) {
                            boolean keyframe = (h264[0] & 1) != 0;
                            int width = ((h264[1] & 0xff) << 8) | (h264[2] & 0xff);
                            int height = ((h264[3] & 0xff) << 8) | (h264[4] & 0xff);
                            listener.h264(keyframe, width, height,
                                    Arrays.copyOfRange(h264, 5, h264Length), ackOnce());
                        } else {
                            enqueue(() -> write('F', new byte[0]));
                        }
                        h264Length = 0;
                    }
                } else {
                    byte[] payload = new byte[length];
                    input.readFully(payload);
                    lastReceived = SystemClock.elapsedRealtime();
                    JSONObject value = new JSONObject(new String(payload, StandardCharsets.UTF_8));
                    if (kind == 'W') { listener.rtc(value); }
                    else if (kind == 'S') {
                        sharing = value.optBoolean("sharing");
                        if (!sharing) {
                            jpegLength = 0;
                            h264Length = 0;
                        }
                        listener.status(value);
                    } else {
                        Consumer<JSONObject> reply;
                        synchronized (inputReplies) {
                            reply = inputReplies.pollFirst();
                        }
                        if (reply == null) throw new IOException("Unexpected input response.");
                        reply.accept(value);
                    }
                }
            }
        } catch (Exception failure) {
            fail(failure);
        }
    }

    private synchronized void fail(Exception failure) {
        if (shutdown() && listener != null) listener.ended(failure);
    }

    @Override public synchronized void close() {
        shutdown();
    }

    private boolean shutdown() {
        if (!closed.compareAndSet(false, true)) return false;
        writer.shutdownNow();
        try {
            socket.close();
        } catch (IOException ignored) { }
        return true;
    }

    static String readLine(InputStream input) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        for (int value; (value = input.read()) != -1; ) {
            if (value == '\n') {
                byte[] bytes = line.toByteArray();
                if (bytes.length == 0 || bytes[bytes.length - 1] != '\r') {
                    throw new IOException("The companion returned an invalid response.");
                }
                return new String(bytes, 0, bytes.length - 1, StandardCharsets.US_ASCII);
            }
            if (line.size() >= 4096) throw new IOException("The companion response was too large.");
            line.write(value);
        }
        throw new EOFException("The companion connection ended.");
    }
}
