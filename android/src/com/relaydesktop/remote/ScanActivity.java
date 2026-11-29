package com.relaydesktop.remote;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Camera;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

@SuppressWarnings("deprecation")
public final class ScanActivity extends Activity implements SurfaceHolder.Callback {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private FrameLayout viewfinder;
    private SurfaceView preview;
    private Camera camera;
    private boolean running;
    private boolean surfaceReady;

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
        TextView title = new TextView(this);
        title.setText("Scan the QR code on your computer");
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
            if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            } else if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO)) {
                parameters.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO);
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
            int rotation = info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT
                    ? (360 - info.orientation) % 360 : info.orientation;
            camera.setDisplayOrientation(rotation);
            fitPreview(selected, rotation);
            camera.setPreviewDisplay(preview.getHolder());
            camera.startPreview();
            scanNext(camera, selected.width, selected.height);
        } catch (RuntimeException | IOException error) {
            releaseCamera();
            setResult(RESULT_CANCELED, new Intent().putExtra("error", "The camera could not start. Enter the pairing details manually."));
            finish();
        }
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
        source.setOneShotPreviewCallback((image, origin) -> {
            if (image == null || origin != camera || !running) {
                return;
            }
            decoder.execute(() -> {
                String result = decode(image, width, height);
                ui.post(() -> {
                    if (source != camera || !running || isFinishing()) {
                        return;
                    }
                    if (result == null) {
                        ui.postDelayed(() -> scanNext(source, width, height), 110);
                    } else {
                        setResult(RESULT_OK, new Intent().putExtra("code", result));
                        finish();
                    }
                });
            });
        });
    }

    private String decode(byte[] image, int width, int height) {
        if (image.length < width * height) {
            return null;
        }
        try {
            PlanarYUVLuminanceSource luminance =
                    new PlanarYUVLuminanceSource(image, width, height, 0, 0, width, height, false);
            String text = new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(luminance))).getText();
            if (text.length() < 1024) {
                Uri uri = Uri.parse(text);
                if ("relay".equals(uri.getScheme()) && "pair".equals(uri.getHost())) {
                    return text;
                }
            }
        } catch (ReaderException unreadable) {
            return null;
        }
        return null;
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
