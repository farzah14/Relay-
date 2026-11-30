package com.relaydesktop.remote;

import android.graphics.Matrix;
import android.graphics.RectF;
import android.view.MotionEvent;
import android.view.TextureView;
import android.view.View;
import android.view.ViewConfiguration;

/** Keeps zoom centered on the shared image across JPEG and H.264 renderers. */
final class ScreenZoom implements View.OnTouchListener {
    private final View container;
    private final ScreenView jpegView;
    private final TextureView videoView;
    private TextureView rtcView;
    void setRtcView(TextureView view) { rtcView = view; }
    private final View.OnTouchListener pointer;
    private final Runnable cancelPointer;
    private final int touchSlop;
    private final Matrix matrix = new Matrix();
    private final RectF bounds = new RectF();
    private int frameWidth;
    private int frameHeight;
    private boolean videoActive;
    private float zoom = 1;
    private float centerX = .5f, centerY = .5f;
    private boolean multiTouch, pointerActive;
    private float downX, downY;
    private float lastSpan, lastFocusX, lastFocusY;

    ScreenZoom(View container, ScreenView jpegView, TextureView videoView,
               View.OnTouchListener pointer, Runnable cancelPointer) {
        this.container = container;
        this.jpegView = jpegView;
        this.videoView = videoView;
        this.pointer = pointer;
        this.cancelPointer = cancelPointer;
        touchSlop = ViewConfiguration.get(container.getContext()).getScaledTouchSlop();
        container.setOnTouchListener(this);
        container.addOnLayoutChangeListener((view, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) ->
                update());
    }

    void setFrameSize(int width, int height, boolean video) {
        frameWidth = width;
        frameHeight = height;
        videoActive = video;
        update();
    }

    boolean copyBounds(RectF out) {
        if (bounds.isEmpty()) {
            out.setEmpty();
            return false;
        }
        out.set(bounds);
        out.offset(container.getPaddingLeft(), container.getPaddingTop());
        return true;
    }

    void reset() {
        resetGesture();
        frameWidth = 0;
        frameHeight = 0;
        videoActive = false;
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
        return container.getWidth() - container.getPaddingLeft() - container.getPaddingRight();
    }

    private int viewportHeight() {
        return container.getHeight() - container.getPaddingTop() - container.getPaddingBottom();
    }

    private float fitScale() {
        if (frameWidth < 1 || frameHeight < 1 || viewportWidth() < 1 || viewportHeight() < 1) return 0;
        return Math.min(viewportWidth() / (float) frameWidth, viewportHeight() / (float) frameHeight);
    }

    void update() {
        float scale = fitScale() * zoom;
        int vw = viewportWidth();
        int vh = viewportHeight();
        if (scale == 0 || vw < 1 || vh < 1) {
            bounds.setEmpty();
            return;
        }
        float width = frameWidth * scale;
        float height = frameHeight * scale;
        float left = offset(width, vw, centerX);
        float top = offset(height, vh, centerY);
        bounds.set(left, top, left + width, top + height);
        if (videoActive) {
            matrix.setScale(width / vw, height / vh);
            matrix.postTranslate(left, top);
            videoView.setTransform(matrix);
            if (rtcView != null) rtcView.setTransform(matrix);
        } else {
            matrix.setScale(scale, scale);
            matrix.postTranslate(left, top);
            jpegView.setFrameMatrix(matrix);
        }
    }

    private static float offset(float image, int viewport, float center) {
        if (image <= viewport) return (viewport - image) / 2f;
        return Math.max(viewport - image, Math.min(0, viewport / 2f - center * image));
    }

    private void pinch(MotionEvent event) {
        float focusX = (event.getX(0) + event.getX(1)) / 2f - container.getPaddingLeft();
        float focusY = (event.getY(0) + event.getY(1)) / 2f - container.getPaddingTop();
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
