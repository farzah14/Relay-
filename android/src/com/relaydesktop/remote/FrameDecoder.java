package com.relaydesktop.remote;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;

import java.util.concurrent.Executor;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** Keeps one frame awaiting decode and one decoded frame awaiting the display. */
final class FrameDecoder {
    private final Executor worker;
    private final Handler ui;
    private final Consumer<Bitmap> display;
    private Supplier<byte[]> pending;
    private Bitmap ready;
    private int generation;
    private boolean decoding;
    private boolean displayScheduled;

    FrameDecoder(Executor worker, Handler ui, Consumer<Bitmap> display) {
        this.worker = worker;
        this.ui = ui;
        this.display = display;
    }

    synchronized void offer(Supplier<byte[]> jpeg) {
        pending = jpeg;
        if (!decoding) {
            decoding = true;
            worker.execute(this::decode);
        }
    }

    synchronized void clear() {
        generation++;
        pending = null;
        ready = null;
        displayScheduled = false;
    }

    private void decode() {
        while (true) {
            Supplier<byte[]> source;
            int revision;
            synchronized (this) {
                if (pending == null) {
                    decoding = false;
                    return;
                }
                source = pending;
                revision = generation;
                pending = null;
            }
            Bitmap bitmap;
            try {
                byte[] jpeg = source.get();
                bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
            } catch (IllegalArgumentException badFrame) {
                continue;
            }
            synchronized (this) {
                if (bitmap == null || revision != generation) continue;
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
