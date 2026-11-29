package com.relaydesktop.remote;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Camera;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

@SuppressWarnings("deprecation")
public final class ScanActivity extends Activity implements SurfaceHolder.Callback {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private final QrImageDecoder qrDecoder = new QrImageDecoder();
    private FrameLayout viewfinder;
    private TextView title;
    private SurfaceView preview;
    private Camera camera;
    private boolean running;
    private boolean surfaceReady;
    private boolean autoFocus;
    private long lastFocus;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
        }

        viewfinder = new FrameLayout(this);
        viewfinder.setBackgroundColor(0xff151517);
        preview = new SurfaceView(this);
        viewfinder.addView(preview, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
        preview.getHolder().addCallback(this);
        viewfinder.addView(new ScanFrame(), new FrameLayout.LayoutParams(-1, -1));

        FrameLayout controls = new FrameLayout(this);
        viewfinder.addView(controls, new FrameLayout.LayoutParams(-1, -1));
        if (Build.VERSION.SDK_INT >= 30) {
            controls.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets edges = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        title = new TextView(this);
        title.setText("Center the Relay QR code in the frame");
        title.setTextColor(0xfff5f4f2);
        title.setTextSize(17);
        title.setGravity(Gravity.CENTER);
        title.setBackgroundColor(0xe6151517);
        title.setMinHeight(dp(60));
        title.setPadding(dp(16), dp(10), dp(16), dp(10));
        FrameLayout.LayoutParams top = new FrameLayout.LayoutParams(-1, -2, Gravity.TOP);
        controls.addView(title, top);

        Button cancel = new Button(this);
        cancel.setText("Cancel");
        cancel.setAllCaps(false);
        cancel.setTextColor(0xfff5f4f2);
        cancel.setMinHeight(dp(48));
        GradientDrawable cancelSurface = new GradientDrawable();
        cancelSurface.setColor(0xff26272a);
        cancelSurface.setStroke(dp(1), 0xff57585b);
        cancelSurface.setCornerRadius(dp(26));
        cancel.setBackground(cancelSurface);
        cancel.setOnClickListener(ignored -> finish());
        FrameLayout.LayoutParams bottom = new FrameLayout.LayoutParams(dp(132), -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        bottom.bottomMargin = dp(24);
        controls.addView(cancel, bottom);
        setContentView(viewfinder);
    }

    @Override
    public void onResume() {
        super.onResume();
        running = true;
        startCamera();
    }

    @Override
    public void onPause() {
        running = false;
        releaseCamera();
        super.onPause();
    }

    @Override
    public void onDestroy() {
        decoder.shutdown();
        super.onDestroy();
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        surfaceReady = true;
        startCamera();
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        surfaceReady = false;
        releaseCamera();
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {}

    private void startCamera() {
        if (!running || !surfaceReady || camera != null) {
            return;
        }
        try {
            int cameraId = cameraId();
            Camera.CameraInfo info = new Camera.CameraInfo();
            Camera.getCameraInfo(cameraId, info);
            camera = Camera.open(cameraId);
            Camera.Parameters parameters = camera.getParameters();
            List<String> focus = parameters.getSupportedFocusModes();
            autoFocus = false;
            lastFocus = 0;
            if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            } else if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO);
            } else if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_AUTO)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_AUTO);
                autoFocus = true;
            }
            Camera.Size selected = parameters.getPreviewSize();
            for (Camera.Size size : parameters.getSupportedPreviewSizes()) {
                if (Math.abs(size.width - 1280) + Math.abs(size.height - 720)
                        < Math.abs(selected.width - 1280) + Math.abs(selected.height - 720)) {
                    selected = size;
                }
            }
            parameters.setPreviewSize(selected.width, selected.height);
            parameters.setPreviewFormat(android.graphics.ImageFormat.NV21);
            camera.setParameters(parameters);
            int degrees = getWindowManager().getDefaultDisplay().getRotation() * 90;
            int rotation = info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT
                    ? (720 - info.orientation - degrees) % 360 : (info.orientation - degrees + 360) % 360;
            camera.setDisplayOrientation(rotation);
            Camera.Size actual = camera.getParameters().getPreviewSize();
            fitPreview(actual, rotation);
            Camera active = camera;
            viewfinder.post(() -> {
                if (camera == active) fitPreview(actual, rotation);
            });
            camera.setErrorCallback((error, origin) -> {
                if (origin == camera) cameraFailed();
            });
            camera.setPreviewDisplay(preview.getHolder());
            camera.startPreview();
            scanNext(camera, actual.width, actual.height);
        } catch (RuntimeException | IOException error) {
            cameraFailed();
        }
    }

    private void cameraFailed() {
        releaseCamera();
        setResult(RESULT_CANCELED, new Intent().putExtra("error",
                "The camera is unavailable. Enter the pairing details manually."));
        finish();
    }

    private int cameraId() {
        Camera.CameraInfo info = new Camera.CameraInfo();
        for (int index = 0; index < Camera.getNumberOfCameras(); index++) {
            Camera.getCameraInfo(index, info);
            if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) {
                return index;
            }
        }
        return 0;
    }

    private void fitPreview(Camera.Size size, int rotation) {
        int width = rotation % 180 == 0 ? size.width : size.height;
        int height = rotation % 180 == 0 ? size.height : size.width;
        float scale = Math.max(viewfinder.getWidth() / (float) width, viewfinder.getHeight() / (float) height);
        if (scale > 0) {
            preview.setLayoutParams(new FrameLayout.LayoutParams(
                    Math.round(width * scale), Math.round(height * scale), Gravity.CENTER));
        }
    }

    private void scanNext(Camera source, int width, int height) {
        if (source != camera || !running || isFinishing()) {
            return;
        }
        if (autoFocus && (lastFocus == 0 || SystemClock.elapsedRealtime() - lastFocus > 1400)) {
            lastFocus = SystemClock.elapsedRealtime();
            try {
                source.autoFocus(null);
            } catch (RuntimeException unavailable) {
                // Keep scanning while the driver is busy adjusting focus.
            }
        }
        source.setOneShotPreviewCallback((image, origin) -> {
            if (origin != camera || !running) return;
            if (image == null || image.length < (long) width * height) {
                ui.postDelayed(() -> scanNext(source, width, height), 100);
                return;
            }
            decoder.execute(() -> {
                String result = qrDecoder.decode(image, width, height);
                ui.post(() -> {
                    if (source != camera || !running || isFinishing()) {
                        return;
                    }
                    if (result != null) {
                        try {
                            PairClient.Details.fromQr(result);
                            setResult(RESULT_OK, new Intent().putExtra("code", result));
                            finish();
                            return;
                        } catch (IllegalArgumentException invalid) {
                            title.setText("Use the QR code shown in Relay Desktop");
                        }
                    }
                    ui.postDelayed(() -> scanNext(source, width, height), 75);
                });
            });
        });
    }

    private void releaseCamera() {
        Camera active = camera;
        camera = null;
        if (active != null) {
            active.release();
        }
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    private final class ScanFrame extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path mask = new Path();
        private final Path corner = new Path();

        ScanFrame() {
            super(ScanActivity.this);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float half = Math.min(getWidth(), getHeight()) * 0.34f;
            float cx = getWidth() / 2f;
            float cy = getHeight() / 2f;
            float radius = dp(20);
            mask.reset();
            mask.setFillType(Path.FillType.EVEN_ODD);
            mask.addRect(0, 0, getWidth(), getHeight(), Path.Direction.CW);
            mask.addRoundRect(cx - half, cy - half, cx + half, cy + half, radius, radius, Path.Direction.CW);
            paint.setColor(0x75151517);
            paint.setStyle(Paint.Style.FILL);
            canvas.drawPath(mask, paint);

            paint.setColor(0xffff6b28);
            paint.setStrokeWidth(dp(3));
            paint.setStrokeCap(Paint.Cap.ROUND);
            paint.setStyle(Paint.Style.STROKE);
            corner.reset();
            corner.moveTo(cx - half, cy - half + dp(40));
            corner.lineTo(cx - half, cy - half + radius);
            corner.quadTo(cx - half, cy - half, cx - half + radius, cy - half);
            corner.lineTo(cx - half + dp(40), cy - half);
            canvas.save();
            for (int index = 0; index < 4; index++) {
                canvas.drawPath(corner, paint);
                canvas.rotate(90, cx, cy);
            }
            canvas.restore();
        }
    }
}
