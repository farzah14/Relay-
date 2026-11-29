package com.relaydesktop.remote;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.view.View;

import java.util.function.Consumer;

/** Renders decoded desktop Bitmaps with a transform matrix without triggering layout passes. */
final class ScreenView extends View {
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final Matrix matrix = new Matrix();
    private Bitmap frame;
    private Consumer<Bitmap> recycler;

    ScreenView(Context context) {
        super(context);
    }

    void setRecycler(Consumer<Bitmap> recycler) {
        this.recycler = recycler;
    }

    void setFrame(Bitmap next) {
        Bitmap old = frame;
        frame = next;
        if (old != null && old != next && recycler != null) {
            recycler.accept(old);
        }
        invalidate();
    }

    void setFrameMatrix(Matrix next) {
        matrix.set(next);
        invalidate();
    }

    int getFrameWidth() {
        return frame != null ? frame.getWidth() : 0;
    }

    int getFrameHeight() {
        return frame != null ? frame.getHeight() : 0;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        if (frame != null && !frame.isRecycled()) {
            canvas.drawBitmap(frame, matrix, paint);
        }
    }
}
