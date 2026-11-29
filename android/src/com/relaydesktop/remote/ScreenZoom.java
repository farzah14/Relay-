package com.relaydesktop.remote;

import android.graphics.Matrix;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.widget.ImageView;

/** Keeps zoom centered on the shared image even when Relay changes its JPEG size. */
final class ScreenZoom implements View.OnTouchListener {
    private final ImageView screen;
    private final View.OnTouchListener pointer;
    private final Runnable cancelPointer;
    private final int touchSlop;
    private final Matrix matrix = new Matrix();
    private final RectF bounds = new RectF();
    private float zoom = 1;
    private float centerX = .5f, centerY = .5f;
    private boolean multiTouch, pointerActive;
    private float downX, downY;
    private float lastSpan, lastFocusX, lastFocusY;

    ScreenZoom(ImageView screen, View.OnTouchListener pointer, Runnable cancelPointer) {
        this.screen = screen;
        this.pointer = pointer;
        this.cancelPointer = cancelPointer;
        touchSlop = ViewConfiguration.get(screen.getContext()).getScaledTouchSlop();
        screen.setScaleType(ImageView.ScaleType.MATRIX);
        screen.setOnTouchListener(this);
        screen.addOnLayoutChangeListener((view, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) ->
                update());
    }

    void reset() {
        resetGesture();
        zoom = 1;
        centerX = centerY = .5f;
        update();
    }

    void resetGesture() {
        if (pointerActive) cancelPointer.run();
        multiTouch = pointerActive = false;
        lastSpan = 0;
    }

    private int viewportWidth() {
        return screen.getWidth() - screen.getPaddingLeft() - screen.getPaddingRight();
    }

    private int viewportHeight() {
        return screen.getHeight() - screen.getPaddingTop() - screen.getPaddingBottom();
    }

    private float fitScale() {
        Drawable image = screen.getDrawable();
        if (image == null || image.getIntrinsicWidth() < 1 || image.getIntrinsicHeight() < 1
                || viewportWidth() < 1 || viewportHeight() < 1) return 0;
        return Math.min(viewportWidth() / (float) image.getIntrinsicWidth(),
                viewportHeight() / (float) image.getIntrinsicHeight());
    }

    void update() {
        float scale = fitScale() * zoom;
        if (scale == 0) {
            bounds.setEmpty();
            return;
        }
        Drawable image = screen.getDrawable();
        float width = image.getIntrinsicWidth() * scale;
        float height = image.getIntrinsicHeight() * scale;
        float left = offset(width, viewportWidth(), centerX);
        float top = offset(height, viewportHeight(), centerY);
        bounds.set(left, top, left + width, top + height);
        matrix.setScale(scale, scale);
        matrix.postTranslate(left, top);
        screen.setImageMatrix(matrix);
    }

    private static float offset(float image, int viewport, float center) {
        if (image <= viewport) return (viewport - image) / 2f;
        return Math.max(viewport - image, Math.min(0, viewport / 2f - center * image));
    }

    private void pinch(MotionEvent event) {
        float focusX = (event.getX(0) + event.getX(1)) / 2f - screen.getPaddingLeft();
        float focusY = (event.getY(0) + event.getY(1)) / 2f - screen.getPaddingTop();
        float span = (float) Math.hypot(event.getX(1) - event.getX(0), event.getY(1) - event.getY(0));
        if (lastSpan > 0 && span > 0 && !bounds.isEmpty()) {
            float next = Math.max(1, Math.min(4, zoom * span / lastSpan));
            float width = bounds.width() * next / zoom;
            float height = bounds.height() * next / zoom;
            float anchorX = (lastFocusX - bounds.left) / bounds.width();
            float anchorY = (lastFocusY - bounds.top) / bounds.height();
            centerX = anchorX + (viewportWidth() / 2f - focusX) / width;
            centerY = anchorY + (viewportHeight() / 2f - focusY) / height;
            zoom = next;
            update();
            // Keep the center as it was actually drawn after clamping to the edges.
            centerX = (viewportWidth() / 2f - bounds.left) / bounds.width();
            centerY = (viewportHeight() / 2f - bounds.top) / bounds.height();
        }
        lastSpan = span;
        lastFocusX = focusX;
        lastFocusY = focusY;
    }

    @Override public boolean onTouch(View view, MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                resetGesture();
                if (bounds.isEmpty()) return false;
                downX = event.getX();
                downY = event.getY();
                pointerActive = pointer.onTouch(view, event);
                return true;
            case MotionEvent.ACTION_POINTER_DOWN:
                if (pointerActive) cancelPointer.run();
                pointerActive = false;
                multiTouch = true;
                lastSpan = 0;
                if (event.getPointerCount() == 2) pinch(event);
                return true;
            case MotionEvent.ACTION_MOVE:
                if (multiTouch && event.getPointerCount() == 2) pinch(event);
                else if (pointerActive) pointer.onTouch(view, event);
                return true;
            case MotionEvent.ACTION_POINTER_UP:
                lastSpan = 0;
                return true;
            case MotionEvent.ACTION_UP:
                if (pointerActive) pointer.onTouch(view, event);
                else if (!multiTouch && view.isClickable()
                        && Math.hypot(event.getX() - downX, event.getY() - downY) <= touchSlop) view.performClick();
                pointerActive = false;
                resetGesture();
                return true;
            case MotionEvent.ACTION_CANCEL:
                resetGesture();
                return true;
            default:
                return true;
        }
    }
}
