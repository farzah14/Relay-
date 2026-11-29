package com.relaydesktop.remote;

import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.os.Handler;
import android.os.SystemClock;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.Arrays;

/** Hardware-accelerated H.264 Annex-B decoder rendering directly to a Surface. */
final class VideoDecoder {
    interface Listener {
        void onVideoSize(int width, int height);
        void onNeedKeyframe();
        void onFailure();
    }

    private static final class AccessUnit {
        final boolean keyframe;
        final int width;
        final int height;
        final byte[] data;
        final Runnable ack;

        AccessUnit(boolean keyframe, int width, int height, byte[] data, Runnable ack) {
            this.keyframe = keyframe;
            this.width = width;
            this.height = height;
            this.data = data;
            this.ack = ack;
        }
    }

    private static Boolean avcAvailable;

    static synchronized boolean isAvailable() {
        if (avcAvailable != null) return avcAvailable;
        try {
            for (MediaCodecInfo info : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
                if (info.isEncoder()) continue;
                for (String type : info.getSupportedTypes()) {
                    if ("video/avc".equalsIgnoreCase(type)) {
                        avcAvailable = true;
                        return true;
                    }
                }
            }
        } catch (RuntimeException ignored) { }
        avcAvailable = false;
        return false;
    }

    private final Handler ui;
    private final Listener listener;
    private final Object queueLock = new Object();
    private final Object codecLock = new Object();
    private final ArrayDeque<AccessUnit> queue = new ArrayDeque<>();
    private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
    private Surface surface;
    private MediaCodec codec;
    private int configuredWidth;
    private int configuredHeight;
    private boolean waitingForKeyframe = true;
    private boolean running;
    private boolean failed;
    private boolean closed;
    private long startMs;

    VideoDecoder(Handler ui, Listener listener) {
        this.ui = ui;
        this.listener = listener;
    }

    void setSurface(Surface next) {
        boolean needKey = false;
        synchronized (queueLock) {
            surface = next;
            if (next == null) {
                drainAcksLocked();
                waitingForKeyframe = true;
            } else if (!closed && !failed) {
                waitingForKeyframe = true;
                needKey = true;
            }
            queueLock.notifyAll();
        }
        if (next == null) {
            synchronized (codecLock) {
                releaseCodecLocked();
            }
        } else if (needKey) {
            listener.onNeedKeyframe();
        }
    }

    void offer(boolean keyframe, int width, int height, byte[] annexB, Runnable ack) {
        boolean requestKey = false;
        synchronized (queueLock) {
            if (closed || failed || surface == null) {
                ack.run();
                return;
            }
            if (keyframe) {
                drainAcksLocked();
                waitingForKeyframe = false;
            } else if (waitingForKeyframe) {
                ack.run();
                return;
            } else if (queue.size() >= 6) {
                drainAcksLocked();
                waitingForKeyframe = true;
                ack.run();
                requestKey = true;
            }
            if (!requestKey) {
                queue.addLast(new AccessUnit(keyframe, width, height, annexB, ack));
                if (!running) {
                    running = true;
                    Thread worker = new Thread(this::decodeLoop, "relay-h264-decoder");
                    worker.setDaemon(true);
                    worker.start();
                }
                queueLock.notifyAll();
            }
        }
        if (requestKey) listener.onNeedKeyframe();
    }

    void clear() {
        synchronized (queueLock) {
            drainAcksLocked();
            waitingForKeyframe = true;
            queueLock.notifyAll();
        }
    }

    void close() {
        synchronized (queueLock) {
            closed = true;
            drainAcksLocked();
            surface = null;
            queueLock.notifyAll();
        }
        synchronized (codecLock) {
            releaseCodecLocked();
        }
    }

    private void drainAcksLocked() {
        while (!queue.isEmpty()) {
            queue.removeFirst().ack.run();
        }
    }

    private void decodeLoop() {
        while (true) {
            AccessUnit unit;
            Surface target;
            synchronized (queueLock) {
                while (queue.isEmpty() && !closed && !failed) {
                    try {
                        queueLock.wait(250);
                    } catch (InterruptedException ignored) { }
                    if (queue.isEmpty()) {
                        running = false;
                        return;
                    }
                }
                if (closed || failed) {
                    drainAcksLocked();
                    running = false;
                    return;
                }
                unit = queue.removeFirst();
                target = surface;
            }
            if (target == null) {
                unit.ack.run();
                continue;
            }
            try {
                synchronized (codecLock) {
                    if (closed || failed) {
                        unit.ack.run();
                        continue;
                    }
                    if (!ensureCodecLocked(unit, target)) {
                        unit.ack.run();
                        continue;
                    }
                    int inputIndex = codec.dequeueInputBuffer(10_000);
                    if (inputIndex >= 0) {
                        ByteBuffer input = codec.getInputBuffer(inputIndex);
                        if (input != null && input.capacity() >= unit.data.length) {
                            input.clear();
                            input.put(unit.data);
                            long ptsUs = (SystemClock.elapsedRealtime() - startMs) * 1000L;
                            int flags = unit.keyframe ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0;
                            codec.queueInputBuffer(inputIndex, 0, unit.data.length, ptsUs, flags);
                        } else {
                            codec.queueInputBuffer(inputIndex, 0, 0, 0, 0);
                        }
                    } else {
                        synchronized (queueLock) {
                            waitingForKeyframe = true;
                        }
                        listener.onNeedKeyframe();
                    }
                    drainOutputLocked();
                }
                unit.ack.run();
            } catch (Exception error) {
                unit.ack.run();
                failDecoder();
                return;
            }
        }
    }

    private boolean ensureCodecLocked(AccessUnit unit, Surface target) throws Exception {
        if (codec != null && configuredWidth == unit.width && configuredHeight == unit.height) {
            return true;
        }
        if (!unit.keyframe) {
            synchronized (queueLock) {
                waitingForKeyframe = true;
            }
            listener.onNeedKeyframe();
            return false;
        }
        releaseCodecLocked();
        MediaFormat format = MediaFormat.createVideoFormat("video/avc", unit.width, unit.height);
        byte[][] csd = extractCsd(unit.data);
        if (csd[0] != null) format.setByteBuffer("csd-0", ByteBuffer.wrap(csd[0]));
        if (csd[1] != null) format.setByteBuffer("csd-1", ByteBuffer.wrap(csd[1]));
        if (Build.VERSION.SDK_INT >= 30) format.setInteger(MediaFormat.KEY_LOW_LATENCY, 1);
        format.setInteger(MediaFormat.KEY_PRIORITY, 0);
        format.setInteger(MediaFormat.KEY_OPERATING_RATE, Short.MAX_VALUE);
        MediaCodec next = MediaCodec.createDecoderByType("video/avc");
        next.configure(format, target, null, 0);
        next.start();
        codec = next;
        configuredWidth = unit.width;
        configuredHeight = unit.height;
        startMs = SystemClock.elapsedRealtime();
        final int w = unit.width;
        final int h = unit.height;
        ui.post(() -> listener.onVideoSize(w, h));
        return true;
    }

    private void drainOutputLocked() {
        int latestIndex = -1;
        while (true) {
            int outIndex = codec.dequeueOutputBuffer(info, 0);
            if (outIndex >= 0) {
                if (latestIndex >= 0) codec.releaseOutputBuffer(latestIndex, false);
                latestIndex = outIndex;
            } else if (outIndex == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                MediaFormat changed = codec.getOutputFormat();
                int w = changed.getInteger(MediaFormat.KEY_WIDTH);
                int h = changed.getInteger(MediaFormat.KEY_HEIGHT);
                if (w > 0 && h > 0) ui.post(() -> listener.onVideoSize(w, h));
            } else {
                break;
            }
        }
        if (latestIndex >= 0) {
            codec.releaseOutputBuffer(latestIndex, true);
        }
    }

    private void releaseCodecLocked() {
        if (codec != null) {
            try { codec.stop(); } catch (Exception ignored) { }
            try { codec.release(); } catch (Exception ignored) { }
            codec = null;
        }
        configuredWidth = configuredHeight = 0;
    }

    private void failDecoder() {
        boolean notify = false;
        synchronized (queueLock) {
            if (!failed && !closed) {
                failed = true;
                notify = true;
            }
            drainAcksLocked();
            queueLock.notifyAll();
        }
        synchronized (codecLock) {
            releaseCodecLocked();
        }
        if (notify) ui.post(listener::onFailure);
    }

    private static byte[][] extractCsd(byte[] data) {
        byte[] sps = null;
        byte[] pps = null;
        int pos = findStartCode(data, 0);
        while (pos >= 0) {
            int scLen = (pos + 2 < data.length && data[pos + 2] == 1) ? 3 : 4;
            int nalStart = pos + scLen;
            int next = findStartCode(data, nalStart);
            int nalEnd = next >= 0 ? next : data.length;
            if (nalStart < nalEnd) {
                int nalType = data[nalStart] & 0x1f;
                if (nalType == 7 && sps == null) sps = Arrays.copyOfRange(data, pos, nalEnd);
                else if (nalType == 8 && pps == null) pps = Arrays.copyOfRange(data, pos, nalEnd);
            }
            pos = next;
        }
        return new byte[][] { sps, pps };
    }

    private static int findStartCode(byte[] data, int from) {
        for (int i = from; i <= data.length - 3; i++) {
            if (data[i] == 0 && data[i + 1] == 0) {
                if (data[i + 2] == 1) return i;
                if (i + 3 < data.length && data[i + 2] == 0 && data[i + 3] == 1) return i;
            }
        }
        return -1;
    }
}
