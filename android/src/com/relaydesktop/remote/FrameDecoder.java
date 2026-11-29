package com.relaydesktop.remote;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;

import java.util.ArrayDeque;
import java.util.concurrent.Executor;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** Keeps one frame awaiting decode and one decoded frame awaiting the display. */
final class FrameDecoder {
    private static final class Pending {
        final Supplier<byte[]> jpeg;
        final Runnable ack;

        Pending(Supplier<byte[]> jpeg, Runnable ack) {
            this.jpeg = jpeg;
            this.ack = ack;
        }
    }

    private final Executor worker;
    private final Handler ui;
    private final Consumer<Bitmap> display;
    private final ArrayDeque<Bitmap> pool = new ArrayDeque<>(2);
    private Pending pending;
    private Bitmap ready;
    private int generation;
    private boolean decoding;
    private boolean displayScheduled;

    FrameDecoder(Executor worker, Handler ui, Consumer<Bitmap> display) {
        this.worker = worker;
        this.ui = ui;
        this.display = display;
    }

    synchronized void offer(Supplier<byte[]> jpeg, Runnable ack) {
        if (pending != null) pending.ack.run();
        pending = new Pending(jpeg, ack);
        if (!decoding) {
            decoding = true;
            worker.execute(this::decode);
        }
    }

    synchronized void recycle(Bitmap bitmap) {
        if (bitmap != null && !bitmap.isRecycled() && bitmap.isMutable()
                && bitmap.getConfig() == Bitmap.Config.RGB_565 && pool.size() < 2) {
            pool.addLast(bitmap);
        }
    }

    synchronized void clear() {
        generation++;
        if (pending != null) {
            pending.ack.run();
            pending = null;
        }
        ready = null;
        pool.clear();
        displayScheduled = false;
    }

    private void decode() {
        while (true) {
            Pending source;
            int revision;
            Bitmap candidate;
            synchronized (this) {
                if (pending == null) {
                    decoding = false;
                    return;
                }
                source = pending;
                revision = generation;
                pending = null;
                candidate = pool.pollFirst();
            }
            Bitmap bitmap = null;
            try {
                byte[] jpeg = source.jpeg.get();
                BitmapFactory.Options options = new BitmapFactory.Options();
                options.inPreferredConfig = Bitmap.Config.RGB_565;
                options.inMutable = true;
                options.inSampleSize = 1;
                if (candidate != null && !candidate.isRecycled()) {
                    options.inBitmap = candidate;
                }
                try {
                    bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length, options);
                } catch (IllegalArgumentException mismatch) {
                    if (options.inBitmap != null) {
                        options.inBitmap = null;
                        bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length, options);
                    }
                }
            } catch (IllegalArgumentException badFrame) {
                continue;
            } finally {
                source.ack.run();
            }
            synchronized (this) {
                if (bitmap == null) continue;
                if (revision != generation) {
                    recycle(bitmap);
                    continue;
                }
                if (ready != null && ready != bitmap) recycle(ready);
                ready = bitmap;
                if (!displayScheduled) {
                    displayScheduled = true;
                    ui.post(() -> showLatest(revision));
                }
            }
        }
    }

    private void showLatest(int revision) {
        Bitmap bitmap;
        synchronized (this) {
            if (revision != generation) return;
            bitmap = ready;
            ready = null;
            displayScheduled = false;
        }
        if (bitmap != null) display.accept(bitmap);
    }
}
