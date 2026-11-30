package com.relaydesktop.remote;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.SurfaceTexture;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.util.Base64;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputConnectionWrapper;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.GridLayout;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Space;
import android.widget.TextView;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

import javax.net.ssl.SSLException;

import org.json.JSONArray;
import org.json.JSONObject;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = 0xff151517;
    private static final int CARD = 0xff26272a;
    private static final int LINE = 0xff4f5054;
    private static final int WHITE = 0xfff5f4f2;
    private static final int MUTED = 0xffbebcb9;
    private static final int ACCENT = 0xffff5c1a;
    private static final int GREEN = 0xff9bd9b5;
    private static final int ERROR = 0xffffaab6;
    private static final int CAMERA_PERMISSION = 1;
    private static final int SCAN_REQUEST = 2;
    private static final long INPUT_PRIORITY_MS = 160;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private final Runnable poll = this::poll;
    private ScrollView scroll;
    private LinearLayout page;
    private Attempt attempt;
    private boolean visible;
    private boolean showManual;
    private boolean useInternet;
    private boolean ending;
    private String address = "";
    private String identity = "";
    private String code = "";

    private static final class Attempt {
        final PairClient client;
        final boolean internet;
        String requestId;
        String token;
        boolean busy;
        int failures;
        int frameSequence;
        boolean screenSupported = true;
        long nextFrame;
        int streamInputs;
        ScreenView screen;
        TextureView videoScreen;
        TextureView rtcScreen;
        RtcPeer rtc;
        TextView screenStatus;
        InputPanel controls;
        RemoteLayout remote;
        FrameDecoder frames;
        VideoDecoder video;
        boolean h264Active;
        volatile LiveStream stream;

        Attempt(PairClient client, boolean internet) {
            this.client = client;
            this.internet = internet;
        }
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
        }
        showStart(null);
    }

    @Override
    public void onStart() {
        super.onStart();
        visible = true;
        if (attempt != null && attempt.stream != null) {
            attempt.stream.setForeground(true);
            if (attempt.h264Active) attempt.stream.requestKeyframe();
        } else schedule(0);
    }

    @Override
    public void onStop() {
        visible = false;
        ui.removeCallbacks(poll);
        Attempt active = attempt;
        if (active != null && active.controls != null) {
            if (active.stream != null) active.stream.setForeground(false);
            if (active.rtc != null) active.rtc.pause();
            if (active.video != null) active.video.clear();
            active.controls.pause();
        }
        super.onStop();
    }

    @Override
    public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        if (attempt != null && attempt.remote != null) {
            attempt.controls.pad.finish(false);
            attempt.remote.zoom.resetGesture();
            attempt.remote.placePanel();
        }
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (attempt != null && attempt.remote != null) {
            if (attempt.remote.panel != RemoteLayout.NONE) {
                attempt.remote.selectPanel(RemoteLayout.NONE);
                return;
            }
            if (attempt.remote.fullscreen) {
                attempt.remote.setFullscreen(false);
                return;
            }
        }
        super.onBackPressed();
    }

    @Override
    public void onDestroy() {
        ending = true;
        closeAttempt();
        network.shutdown();
        decoder.shutdown();
        super.onDestroy();
    }

    private void showStart(String error) {
        startPage(useInternet ? "Internet" : "Same Wi-Fi");
        applySystemBars(false);
        if (useInternet) {
            heading("Pair over the internet", "Copy an invitation from Relay on your computer and paste it here.");
        } else {
            heading("Pair your computer", "Run Relay on your Linux computer and connect both devices to the same Wi-Fi.");
        }
        if (error != null) {
            TextView message = text(error, 14, ERROR, false);
            message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            addWithTop(page, message, 13);
        }
        if (useInternet) {
            showInternetForm();
            return;
        }
        addButton(page, "Over the internet", false, ignored -> {
            useInternet = true;
            showStart(null);
        }, 14);

        if (!showManual) {
            LinearLayout panel = card();
            panel.addView(new PairingArt(), new LinearLayout.LayoutParams(-1, dp(141)));
            panel.addView(text("Find your QR code", 21, WHITE, true));
            paragraph(panel, "Open the Relay companion on your computer to see its pairing code.", 6);
            LinearLayout actions = footer();
            addButton(actions, "Enter details manually", false, ignored -> {
                showManual = true;
                showStart(null);
            }, 0);
            addButton(actions, "Scan QR code", true, ignored -> openScanner(), 9);
        } else {
            LinearLayout panel = card();
            panel.addView(text("Enter pairing details", 20, WHITE, true));
            EditText addressBox = field(panel, "Computer address", "192.168.1.23:8765", address,
                    InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
            EditText identityBox = field(panel, "Computer ID", "ABCD 1234 EF90 5678", identity,
                    InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            EditText codeBox = field(panel, "Pairing code", "Six digits", code, InputType.TYPE_CLASS_NUMBER);
            LinearLayout actions = footer();
            addButton(actions, "Scan QR code instead", false, ignored -> openScanner(), 0);
            addButton(actions, "Request pairing", true, ignored -> {
                address = addressBox.getText().toString();
                identity = identityBox.getText().toString();
                code = codeBox.getText().toString();
                PairClient.Details details;
                try {
                    details = new PairClient.Details(address, identity, code);
                } catch (PairClient.InvalidDetails invalid) {
                    EditText invalidInput;
                    switch (invalid.field) {
                        case ADDRESS:
                            invalidInput = addressBox;
                            break;
                        case IDENTITY:
                            invalidInput = identityBox;
                            break;
                        default:
                            invalidInput = codeBox;
                    }
                    invalidInput.requestFocus();
                    invalidInput.setError(invalid.getMessage());
                    return;
                }
                ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                        .hideSoftInputFromWindow(codeBox.getWindowToken(), 0);
                begin(details);
            }, 9);
        }
    }

    private void showInternetForm() {
        LinearLayout panel = card();
        panel.addView(text("Internet invitation", 21, WHITE, true));
        EditText invitation = field(panel, "Invitation", "Paste the invitation", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        LinearLayout actions = footer();
        addButton(actions, "Use same Wi-Fi", false, ignored -> {
            useInternet = false;
            showStart(null);
        }, 0);
        addButton(actions, "Request pairing", true, ignored -> {
            PairClient client;
            try {
                client = new PairClient(new InternetInvite(invitation.getText().toString()));
            } catch (IllegalArgumentException invalid) {
                invitation.requestFocus();
                invitation.setError(invalid.getMessage());
                return;
            } catch (Exception error) {
                showStart("Could not start an encrypted connection.");
                return;
            }
            ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                    .hideSoftInputFromWindow(invitation.getWindowToken(), 0);
            begin(client, true);
        }, 9);
    }

    private void showWaiting(boolean requested) {
        startPage("Pairing");
        if (requested) {
            heading("Check your computer", "Select Approve in the Relay window on Linux to finish pairing.");
        } else {
            heading("Connecting", "Keep the Relay companion open on your computer.");
        }
        LinearLayout panel = card();
        ProgressBar spinner = new ProgressBar(this);
        spinner.setIndeterminateTintList(ColorStateList.valueOf(ACCENT));
        panel.addView(spinner, new LinearLayout.LayoutParams(dp(34), dp(34)));
        TextView status = text(requested ? "Waiting for approval" : "Sending pairing request", 20, WHITE, true);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        addWithTop(panel, status, 12);
        addButton(footer(), "Cancel pairing", false, ignored -> reset(null), 0);
    }

    private void showConnected(Attempt active, String computer) {
        active.remote = new RemoteLayout(active, computer);
        active.frames = new FrameDecoder(decoder, ui, bitmap -> {
            if (attempt == active && !ending && active.remote.sharing) {
                active.h264Active = false;
                active.screen.setFrame(bitmap);
                active.screen.setVisibility(View.VISIBLE);
                active.remote.zoom.setFrameSize(bitmap.getWidth(), bitmap.getHeight(), false);
            } else {
                active.frames.recycle(bitmap);
            }
        });
        active.screen.setRecycler(active.frames::recycle);
        active.video = new VideoDecoder(ui, new VideoDecoder.Listener() {
            @Override public void onVideoSize(int width, int height) {
                if (attempt == active && !ending && active.remote.sharing) {
                    active.h264Active = true;
                    active.screen.setVisibility(View.GONE);
                    active.videoScreen.setVisibility(View.VISIBLE);
                    active.remote.zoom.setFrameSize(width, height, true);
                }
            }

            @Override public void onNeedKeyframe() {
                if (active.stream != null) active.stream.requestKeyframe();
            }

            @Override public void onFailure() {
                if (active.stream != null) active.stream.fallbackToJpeg();
            }
        });
        TextureView.SurfaceTextureListener surfaceListener = new TextureView.SurfaceTextureListener() {
            private Surface surface;

            @Override public void onSurfaceTextureAvailable(SurfaceTexture st, int width, int height) {
                if (surface != null) surface.release();
                surface = new Surface(st);
                active.video.setSurface(surface);
            }

            @Override public void onSurfaceTextureSizeChanged(SurfaceTexture st, int width, int height) { }

            @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture st) {
                active.video.setSurface(null);
                if (surface != null) {
                    surface.release();
                    surface = null;
                }
                return true;
            }

            @Override public void onSurfaceTextureUpdated(SurfaceTexture st) { }
        };
        active.videoScreen.setSurfaceTextureListener(surfaceListener);
        if (active.videoScreen.isAvailable()) {
            surfaceListener.onSurfaceTextureAvailable(active.videoScreen.getSurfaceTexture(),
                    active.videoScreen.getWidth(), active.videoScreen.getHeight());
        }
        setContentView(active.remote.root);
    }

    @SuppressWarnings("deprecation")
    private void applySystemBars(boolean fullscreen) {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController bars = getWindow().getDecorView().getWindowInsetsController();
            if (bars != null) {
                bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                if (fullscreen) bars.hide(WindowInsets.Type.systemBars());
                else bars.show(WindowInsets.Type.systemBars());
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(fullscreen
                    ? View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    : 0);
        }
    }

    private void showFrame(Attempt active, JSONObject reply) {
        if (!reply.optBoolean("sharing")) {
            active.frames.clear();
            if (active.video != null) active.video.clear();
        }
        showStatus(active, reply);
        String frame = reply.optString("frame");
        if (!frame.isEmpty()) {
            active.frameSequence = reply.optInt("sequence");
            active.frames.offer(() -> Base64.decode(frame, Base64.DEFAULT), () -> { });
        }
    }

    private void showStatus(Attempt active, JSONObject reply) {
        active.remote.sharing = reply.optBoolean("sharing");
        active.controls.update(reply.optJSONObject("input"), active.remote.sharing);
        if (!reply.optBoolean("sharing")) {
            active.h264Active = false;
            active.screen.setVisibility(View.GONE);
            active.screen.setFrame(null);
            if (active.video != null) active.video.clear();
            active.remote.zoom.reset();
            active.frameSequence = 0;
            active.screenStatus.setVisibility(View.VISIBLE);
            active.screenStatus.setText(active.screenSupported
                    ? "On your laptop, click Share screen in Relay Desktop."
                    : "Update Relay Desktop on your laptop to enable live viewing.");
        } else {
            active.screenStatus.setVisibility(View.GONE);
        }
        active.remote.updateControls();
    }

    private void begin(PairClient.Details details) {
        try {
            begin(new PairClient(details), false);
        } catch (Exception error) {
            showStart("Could not start an encrypted connection.");
        }
    }

    private void begin(PairClient client, boolean internet) {
        closeAttempt();
        Attempt active = new Attempt(client, internet);
        attempt = active;
        showWaiting(false);
        send(active, () -> {
            JSONObject result = client.request(Build.MODEL);
            active.requestId = result.getString("request");
            return result;
        }, ignored -> {
            showWaiting(true);
            schedule(0);
        });
    }

    private void poll() {
        Attempt active = attempt;
        if (!visible || active == null || active.busy || active.requestId == null) {
            return;
        }
        if (active.stream != null) {
            if (active.streamInputs < LiveStream.INPUT_WINDOW && !active.controls.pending.isEmpty()) {
                active.controls.send();
            }
            return;
        }
        if (active.token != null) {
            String token = active.token;
            long untilFrame = active.nextFrame - SystemClock.elapsedRealtime();
            if (!active.controls.pending.isEmpty() && untilFrame > -INPUT_PRIORITY_MS) {
                active.controls.send();
                return;
            }
            if (untilFrame > 0) {
                schedule(untilFrame);
                return;
            }
            send(active, () -> {
                if (active.screenSupported) {
                    try {
                        return active.client.screen(token, active.frameSequence);
                    } catch (PairClient.ServerError error) {
                        if (error.status != 404) throw error;
                        active.screenSupported = false;
                    }
                }
                active.client.status(token);
                return new JSONObject();
            }, reply -> {
                active.nextFrame = SystemClock.elapsedRealtime() + (reply.optBoolean("sharing") ? 360 : 1300);
                showFrame(active, reply);
                resumeConnected(active);
            });
            return;
        }

        send(active, () -> active.client.check(active.requestId), reply -> {
            switch (reply.optString("status")) {
                case "pending":
                    schedule(1000);
                    break;
                case "approved":
                    active.token = reply.optString("token");
                    if (active.token.isEmpty()) {
                        reset("The companion returned an invalid response.");
                    } else {
                        code = "";
                        showConnected(active, reply.optString("computer", "Linux computer"));
                        if (reply.optInt("stream") == 1) startLiveStream(active);
                        else schedule(0);
                    }
                    break;
                case "declined":
                    reset("Pairing was declined on the computer.");
                    break;
                default:
                    reset("The pairing request expired. Get a new code on your computer.");
            }
        });
    }

    private RtcPeer newRtcPeer(Attempt active, LiveStream stream) {
        return new RtcPeer(MainActivity.this, ui, active.rtcScreen, stream, new RtcPeer.Listener() {
                        public void size(int width, int height) {
                            if (attempt != active || ending) return;
                            active.screen.setVisibility(View.GONE);
                            active.videoScreen.setVisibility(View.GONE);
                            active.remote.zoom.setFrameSize(width, height, true);
                            active.screenStatus.setText("Direct connection");
                        }
                        public void fallback() {
                            if (attempt != active || ending) return;
                            active.screenStatus.setText("Relay connection");
                            stream.requestKeyframe();
                        }
                    });
    }

    private void startLiveStream(Attempt active) {
        active.busy = true;
        network.execute(() -> {
            try {
                LiveStream stream = active.client.stream(active.token);
                active.stream = stream;
                ui.post(() -> {
                    if (attempt != active || ending) return;
                    active.busy = false;
                    if (active.internet && stream.rtcSupported) active.rtc = newRtcPeer(active, stream);
                    stream.start(new LiveStream.Listener() {
                        @Override public void rtc(JSONObject message) {
                            ui.post(() -> {
                                if (attempt != active || ending || !active.internet || !stream.rtcSupported) return;
                                if ("offer".equals(message.optString("type")) && (active.rtc == null || active.rtc.isClosed())) active.rtc = newRtcPeer(active, stream);
                                if (active.rtc != null) active.rtc.signal(message);
                            });
                        }
                        @Override public void status(JSONObject status) {
                            if (!status.optBoolean("sharing")) {
                                ui.post(() -> { if (active.rtc != null && active.rtc.started()) active.rtc.close(); });
                                active.frames.clear();
                                if (active.video != null) active.video.clear();
                            }
                            ui.post(() -> {
                                if (attempt == active && !ending) showStatus(active, status);
                            });
                        }

                        @Override public void frame(byte[] jpeg, Runnable ack) {
                            if (active.rtc != null && active.rtc.showing) { ack.run(); return; }
                            active.frames.offer(() -> jpeg, ack);
                        }

                        @Override public void h264(boolean keyframe, int width, int height, byte[] annexB, Runnable ack) {
                            if (active.rtc != null && active.rtc.showing) { ack.run(); return; }
                            active.video.offer(keyframe, width, height, annexB, ack);
                        }

                        @Override public void ended(Exception failure) {
                            ui.post(() -> {
                                if (attempt == active && !ending) onNetworkError(active, failure);
                            });
                        }
                    }, visible);
                });
            } catch (Exception failure) {
                ui.post(() -> {
                    if (attempt == active && !ending) {
                        reset("Could not open the live connection. Pair again with Relay Desktop.");
                    }
                });
            }
        });
    }

    private void send(Attempt active, Callable<JSONObject> action, Consumer<JSONObject> success) {
        send(active, action, success, error -> onNetworkError(active, error));
    }

    private void send(Attempt active, Callable<JSONObject> action, Consumer<JSONObject> success,
                      Consumer<Exception> failure) {
        active.busy = true;
        network.execute(() -> {
            try {
                JSONObject reply = action.call();
                ui.post(() -> {
                    active.busy = false;
                    if (attempt == active && !ending) {
                        active.failures = 0;
                        success.accept(reply);
                    }
                });
            } catch (Exception error) {
                ui.post(() -> {
                    active.busy = false;
                    if (attempt == active && !ending) {
                        failure.accept(error);
                    }
                });
            }
        });
    }

    private void onNetworkError(Attempt active, Exception error) {
        if (active.screen != null) showFrame(active, new JSONObject());
        if (active.stream != null) {
            reset("The live connection ended. Pair again with Relay Desktop.");
        } else if (error instanceof PairClient.ServerError) {
            reset(error.getMessage());
        } else if (error instanceof SSLException) {
            reset(active.internet ? "The computer could not be verified. Get a new invitation from Relay."
                    : "The computer ID could not be verified. Check the ID or scan the QR code again.");
        } else if (error instanceof IOException && active.requestId != null && ++active.failures < 3) {
            schedule(1500);
        } else {
            reset(active.internet ? "Could not reach the computer. Check internet access and get a fresh invitation."
                    : "Could not reach the computer. Check Wi-Fi and keep the Linux companion open.");
        }
    }

    private void reset(String error) {
        closeAttempt();
        showStart(error);
    }

    private void closeAttempt() {
        ui.removeCallbacks(poll);
        Attempt active = attempt;
        attempt = null;
        if (active != null) {
            if (active.controls != null) active.controls.clear();
            if (active.frames != null) active.frames.clear();
            if (active.rtc != null) active.rtc.close();
            if (active.video != null) active.video.close();
            String token = active.token;
            network.execute(() -> {
                try {
                    if (active.stream != null) {
                        active.stream.close();
                    } else if (token != null && !token.isEmpty()) {
                        active.client.disconnect(token);
                    } else if (active.requestId != null) {
                        active.client.cancel(active.requestId);
                    }
                } catch (Exception unreachable) {
                    // The desktop automatically drops disconnected clients after its idle timeout.
                } finally {
                    active.client.close();
                }
            });
        }
    }

    private void schedule(long wait) {
        ui.removeCallbacks(poll);
        if (visible && attempt != null) {
            ui.postDelayed(poll, wait);
        }
    }

    private void resumeConnected(Attempt active) {
        if (active.stream != null) {
            if (!active.controls.pending.isEmpty()) schedule(0);
            return;
        }
        schedule(active.controls.pending.isEmpty()
                ? Math.max(0, active.nextFrame - SystemClock.elapsedRealtime()) : 0);
    }

    private void openScanner() {
        if (!getPackageManager().hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)) {
            showManual = true;
            showStart("Enter your pairing details manually on this device.");
        } else if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startActivityForResult(new Intent(this, ScanActivity.class), SCAN_REQUEST);
        } else {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_PERMISSION);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == CAMERA_PERMISSION) {
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
                startActivityForResult(new Intent(this, ScanActivity.class), SCAN_REQUEST);
            } else {
                showManual = true;
                showStart("Camera access is needed to scan. You can enter the details below.");
            }
        }
    }

    @Override
    public void onActivityResult(int requestCode, int result, Intent data) {
        super.onActivityResult(requestCode, result, data);
        if (requestCode == SCAN_REQUEST && data != null) {
            if (result == RESULT_OK) {
                try {
                    begin(PairClient.Details.fromQr(data.getStringExtra("code")));
                } catch (IllegalArgumentException invalid) {
                    showStart(invalid.getMessage());
                }
            } else if (data.hasExtra("error")) {
                showManual = true;
                showStart(data.getStringExtra("error"));
            }
        }
    }

    private void startPage(String badge) {
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackground(new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM, new int[]{0xff2c2e31, 0xff1b1c1e, BACKGROUND}));
        if (Build.VERSION.SDK_INT >= 30) {
            scroll.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets edges = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        page = column();
        page.setPadding(dp(22), dp(18), dp(22), dp(15));
        page.setFocusableInTouchMode(true);
        scroll.addView(page);
        setContentView(scroll);
        page.requestFocus();

        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        page.addView(bar);
        ImageView mark = new ImageView(this);
        mark.setImageResource(R.drawable.relay_mark);
        mark.setScaleType(ImageView.ScaleType.FIT_CENTER);
        mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        mark.setBackground(shape(0xff373231, 13, 0xff635047));
        bar.addView(mark, new LinearLayout.LayoutParams(dp(39), dp(39)));
        TextView brand = text("Relay", 21, WHITE, true);
        brand.setPadding(dp(10), 0, 0, 0);
        bar.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        TextView pill = text("●  " + badge, 12, badge.equals("Connected") ? GREEN : WHITE, true);
        pill.setContentDescription(badge);
        pill.setPadding(dp(11), dp(6), dp(11), dp(6));
        pill.setBackground(shape(CARD, 20, LINE));
        bar.addView(pill);
    }

    private void heading(String title, String detail) {
        TextView name = text(title, 34, WHITE, true);
        if (Build.VERSION.SDK_INT >= 28) {
            name.setAccessibilityHeading(true);
        }
        addWithTop(page, name, 31);
        paragraph(page, detail, 7);
    }

    private LinearLayout card() {
        LinearLayout panel = column();
        panel.setPadding(dp(17), dp(17), dp(17), dp(18));
        GradientDrawable surface = shape(CARD, 25, LINE);
        surface.setColors(new int[]{0xff38393c, CARD, 0xff232427});
        panel.setBackground(surface);
        addWithTop(page, panel, 23);
        return panel;
    }

    private LinearLayout footer() {
        page.addView(new Space(this), new LinearLayout.LayoutParams(1, 0, 1));
        LinearLayout actions = column();
        addWithTop(page, actions, 24);
        return actions;
    }

    private EditText field(LinearLayout parent, String label, String hint, String value, int inputType) {
        return attachField(new EditText(this), parent, label, hint, value, inputType);
    }

    private <T extends EditText> T attachField(T input, LinearLayout parent, String label, String hint, String value, int inputType) {
        TextView caption = text(label, 12, MUTED, true);
        addWithTop(parent, caption, 13);
        int fieldId = View.generateViewId();
        input.setId(fieldId);
        caption.setLabelFor(fieldId);
        input.setTextColor(WHITE);
        input.setHintTextColor(0xffa6a3a0);
        input.setTextSize(14);
        input.setSingleLine(true);
        input.setInputType(inputType);
        input.setTypeface(Typeface.MONOSPACE);
        input.setBackground(shape(BACKGROUND, 10, LINE));
        input.setPadding(dp(11), dp(8), dp(11), dp(8));
        input.setMinHeight(dp(48));
        input.setHint(hint);
        input.setText(value);
        addWithTop(parent, input, 5);
        return input;
    }

    private void addButton(LinearLayout parent, String label, boolean primary, View.OnClickListener action, int top) {
        addWithTop(parent, button(label, primary, action), top);
    }

    private Button button(String label, boolean primary, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextSize(14);
        button.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        button.setAllCaps(false);
        button.setTextColor(primary ? BACKGROUND : WHITE);
        button.setMinHeight(dp(primary ? 56 : 48));
        button.setPadding(dp(16), dp(9), dp(16), dp(9));
        GradientDrawable body = shape(primary ? ACCENT : CARD, 28, primary ? 0 : LINE);
        if (primary) {
            body.setColors(new int[]{0xffff782f, ACCENT});
        }
        button.setBackground(new RippleDrawable(
                ColorStateList.valueOf(primary ? 0x28151517 : 0x30ffffff), body, null));
        button.setOnClickListener(action);
        return button;
    }

    private void paragraph(LinearLayout parent, String value, int top) {
        TextView detail = text(value, 14, MUTED, false);
        detail.setLineSpacing(dp(4), 1f);
        addWithTop(parent, detail, top);
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(Typeface.DEFAULT, bold ? Typeface.BOLD : Typeface.NORMAL);
        return view;
    }

    private LinearLayout column() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    private void addWithTop(LinearLayout parent, View child, int margin) {
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-1, -2);
        size.topMargin = dp(margin);
        parent.addView(child, size);
    }

    private GradientDrawable shape(int color, int radius, int stroke) {
        GradientDrawable result = new GradientDrawable();
        result.setColor(color);
        result.setCornerRadius(dp(radius));
        if (stroke != 0) {
            result.setStroke(dp(1), stroke);
        }
        return result;
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    private final class RemoteLayout {
        static final int NONE = 0, TOUCHPAD = 1, KEYBOARD = 2;

        final Attempt active;
        final FrameLayout root = new FrameLayout(MainActivity.this);
        final LinearLayout body = column();
        final LinearLayout stage = column();
        final FrameLayout media = new FrameLayout(MainActivity.this);
        final LinearLayout toolbar = new LinearLayout(MainActivity.this);
        final LinearLayout actions = new LinearLayout(MainActivity.this);
        final ScrollView sheet = new ScrollView(MainActivity.this);
        final TextView connectionStatus;
        final ImageButton expand;
        final Button touchpad, keyboard, reveal, hide;
        final ScreenPointer screenPointer;
        final ScreenZoom zoom;

        int panel;
        boolean fullscreen;
        boolean chrome = true;
        boolean sharing;
        boolean ime;

        RemoteLayout(Attempt active, String computer) {
            this.active = active;
            root.setBackgroundColor(BACKGROUND);
            root.setFocusableInTouchMode(true);
            media.setBackgroundColor(0xff101012);
            active.videoScreen = new TextureView(MainActivity.this);
            media.addView(active.videoScreen, new FrameLayout.LayoutParams(-1, -1));
            active.rtcScreen = new TextureView(MainActivity.this);
            active.rtcScreen.setVisibility(View.GONE);
            media.addView(active.rtcScreen, new FrameLayout.LayoutParams(-1, -1));
            active.screen = new ScreenView(MainActivity.this);
            active.screen.setBackgroundColor(0xff101012);
            active.screen.setVisibility(View.GONE);
            media.addView(active.screen, new FrameLayout.LayoutParams(-1, -1));
            media.setContentDescription("Live screen from your computer");
            media.setOnClickListener(view -> {
                if (fullscreen) {
                    if (panel != NONE) selectPanel(NONE);
                    else {
                        chrome = !chrome;
                        updateChrome();
                    }
                }
            });
            media.setClickable(false);
            active.screenStatus = text("On your laptop, click Share screen in Relay Desktop.", 15, WHITE, false);
            active.screenStatus.setBackgroundColor(0xff101012);
            active.screenStatus.setGravity(Gravity.CENTER);
            active.screenStatus.setPadding(dp(24), dp(12), dp(24), dp(12));
            media.addView(active.screenStatus, new FrameLayout.LayoutParams(-1, -1));

            toolbar.setGravity(Gravity.CENTER_VERTICAL);
            toolbar.setPadding(dp(12), dp(4), dp(4), dp(4));
            toolbar.setBackgroundColor(BACKGROUND);
            LinearLayout title = column();
            TextView name = text(computer, 17, WHITE, true);
            name.setMaxLines(1);
            name.setEllipsize(android.text.TextUtils.TruncateAt.END);
            title.addView(name);
            connectionStatus = text("Paired", 12, MUTED, false);
            connectionStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            title.addView(connectionStatus);
            toolbar.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
            expand = toolbarIcon(R.drawable.fullscreen, R.string.fullscreen, () -> setFullscreen(!fullscreen));
            toolbar.addView(expand, new LinearLayout.LayoutParams(dp(48), dp(48)));
            ImageButton disconnect = toolbarIcon(R.drawable.disconnect, R.string.disconnect, () -> reset(null));
            LinearLayout.LayoutParams disconnectSize = new LinearLayout.LayoutParams(dp(48), dp(48));
            disconnectSize.setMarginStart(dp(4));
            toolbar.addView(disconnect, disconnectSize);

            actions.setBackgroundColor(BACKGROUND);
            actions.setPadding(dp(10), dp(5), dp(10), dp(5));
            touchpad = toolbarButton("Touchpad", () -> selectPanel(panel == TOUCHPAD ? NONE : TOUCHPAD));
            keyboard = toolbarButton("Keyboard", () -> selectPanel(panel == KEYBOARD ? NONE : KEYBOARD));
            actions.addView(touchpad, new LinearLayout.LayoutParams(0, -2, 1));
            actions.addView(keyboard, new LinearLayout.LayoutParams(0, -2, 1));
            hide = toolbarButton("Hide", () -> {
                selectPanel(NONE);
                chrome = false;
                updateChrome();
            });
            hide.setContentDescription("Hide fullscreen controls");
            actions.addView(hide, new LinearLayout.LayoutParams(0, -2, 1));
            reveal = toolbarButton("⋮", () -> {
                chrome = true;
                updateChrome();
            });
            reveal.setContentDescription("Show fullscreen controls");

            active.controls = new InputPanel(active);
            screenPointer = new ScreenPointer(this);
            zoom = new ScreenZoom(media, active.screen, active.videoScreen, (view, event) -> screenPointer.touch(event),
                    () -> screenPointer.finish(false));
            zoom.setRtcView(active.rtcScreen);
            sheet.setBackgroundColor(CARD);
            sheet.setFillViewport(false);
            sheet.addView(active.controls.container);
            sheet.setVisibility(View.GONE);
            active.controls.selectPanel(NONE);
            root.addView(body, new FrameLayout.LayoutParams(-1, -1));
            FrameLayout.LayoutParams corner = new FrameLayout.LayoutParams(dp(48), dp(48), Gravity.TOP | Gravity.END);
            corner.setMargins(dp(8), dp(8), dp(8), 0);
            root.addView(reveal, corner);
            body.addView(stage, new LinearLayout.LayoutParams(-1, 0, 1));
            placePanel();
            attachChrome();
            updateControls();

            root.addOnLayoutChangeListener((view, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) -> resizePanel());
            actions.addOnLayoutChangeListener((view, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom) -> resizePanel());
            if (Build.VERSION.SDK_INT >= 30) {
                root.setOnApplyWindowInsetsListener((view, insets) -> {
                    boolean nowIme = insets.isVisible(WindowInsets.Type.ime());
                    boolean imeClosed = ime && !nowIme;
                    ime = nowIme;
                    android.graphics.Insets edges = insets.getInsets(WindowInsets.Type.displayCutout()
                            | WindowInsets.Type.ime() | (fullscreen ? 0 : WindowInsets.Type.systemBars()));
                    view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                    updateChrome();
                    if (imeClosed && fullscreen && panel == KEYBOARD) {
                        ui.post(() -> {
                            if (attempt == active && panel == KEYBOARD && !ime) selectPanel(NONE);
                        });
                    }
                    return WindowInsets.CONSUMED;
                });
            }
        }

        Button toolbarButton(String label, Runnable action) {
            Button control = button(label, false, ignored -> action.run());
            control.setPadding(dp(8), 0, dp(8), 0);
            control.setMinWidth(dp(48));
            control.setMinimumWidth(dp(48));
            control.setTextSize(13);
            return control;
        }

        ImageButton toolbarIcon(int image, int label, Runnable action) {
            ImageButton control = new ImageButton(MainActivity.this);
            control.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
            control.setPadding(dp(12), dp(12), dp(12), dp(12));
            control.setBackground(new RippleDrawable(ColorStateList.valueOf(0x30ffffff), shape(CARD, 14, 0), null));
            control.setImageTintList(new ColorStateList(
                    new int[][] {new int[] {-android.R.attr.state_enabled}, new int[0]},
                    new int[] {0xff77777c, WHITE}));
            setIcon(control, image, label);
            control.setOnClickListener(view -> action.run());
            return control;
        }

        void setIcon(ImageButton control, int image, int label) {
            control.setImageResource(image);
            String description = getString(label);
            control.setContentDescription(description);
            control.setTooltipText(description);
        }

        boolean landscape() {
            return getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
        }

        void placePanel() {
            boolean wide = landscape();
            stage.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
            LinearLayout.LayoutParams image = wide ? new LinearLayout.LayoutParams(0, -1, 1)
                    : new LinearLayout.LayoutParams(-1, 0, 1);
            LinearLayout.LayoutParams controls = wide ? new LinearLayout.LayoutParams(dp(280), -1)
                    : new LinearLayout.LayoutParams(-1, dp(240));
            if (stage.getChildCount() == 0) {
                stage.addView(media, image);
                stage.addView(sheet, controls);
            } else {
                media.setLayoutParams(image);
                sheet.setLayoutParams(controls);
            }
            resizePanel();
        }

        void resizePanel() {
            if (panel == NONE) {
                if (stage.getPaddingBottom() != 0) stage.setPadding(0, 0, 0, 0);
                return;
            }
            boolean compact = ime;
            active.controls.setCompactKeyboard(compact, fullscreen && compact);
            ViewGroup.LayoutParams params = sheet.getLayoutParams();
            if (params == null) return;
            if (landscape()) {
                int availableWidth = root.getWidth() - root.getPaddingLeft() - root.getPaddingRight();
                int width = Math.min(dp(360), Math.round(availableWidth * (ime ? .6f : .46f)));
                if (width > 0 && params.width != width) {
                    params.width = width;
                    sheet.setLayoutParams(params);
                }
            } else {
                boolean topBarVisible = chrome && !(fullscreen && panel == KEYBOARD);
                int availableHeight = root.getHeight() - root.getPaddingTop() - root.getPaddingBottom()
                        - (chrome ? (topBarVisible ? toolbar.getHeight() : 0) + actions.getHeight() : 0);
                int minMedia = Math.min(dp(200), Math.round(availableHeight * .52f));
                int limit = ime ? Math.max(dp(56), availableHeight - minMedia) : Math.round(availableHeight * .62f);
                int maxPanel = panel == TOUCHPAD ? 340 : (compact ? (fullscreen ? 120 : 185) : 340);
                int height = Math.min(dp(maxPanel), limit);
                if (height > 0 && params.height != height) {
                    params.height = height;
                    sheet.setLayoutParams(params);
                }
            }
            int bottom = fullscreen && actions.getVisibility() == View.VISIBLE ? actions.getHeight() : 0;
            int top = fullscreen && toolbar.getVisibility() == View.VISIBLE && landscape() ? toolbar.getHeight() : 0;
            if (stage.getPaddingBottom() != bottom || stage.getPaddingTop() != top) {
                stage.setPadding(0, top, 0, bottom);
            }
        }

        void attachChrome() {
            if (toolbar.getParent() != null) ((ViewGroup) toolbar.getParent()).removeView(toolbar);
            if (actions.getParent() != null) ((ViewGroup) actions.getParent()).removeView(actions);
            if (fullscreen) {
                root.addView(toolbar, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));
                root.addView(actions, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
            } else {
                body.addView(toolbar, 0, new LinearLayout.LayoutParams(-1, -2));
                body.addView(actions, new LinearLayout.LayoutParams(-1, -2));
            }
            updateChrome();
        }

        void setFullscreen(boolean enabled) {
            zoom.resetGesture();
            fullscreen = enabled;
            chrome = !enabled || panel != NONE || !sharing;
            setIcon(expand, enabled ? R.drawable.fullscreen_exit : R.drawable.fullscreen,
                    enabled ? R.string.fullscreen_exit : R.string.fullscreen);
            media.setClickable(enabled);
            applySystemBars(fullscreen);
            attachChrome();
            root.requestApplyInsets();
            updateControls();
        }

        void updateChrome() {
            boolean landscapeKeyboard = ime && landscape() && panel == KEYBOARD;
            boolean hideFullscreenToolbar = fullscreen && panel == KEYBOARD && !landscape();
            toolbar.setVisibility(chrome && !hideFullscreenToolbar && !landscapeKeyboard ? View.VISIBLE : View.GONE);
            actions.setVisibility(chrome && !landscapeKeyboard ? View.VISIBLE : View.GONE);
            reveal.setVisibility(fullscreen && !chrome ? View.VISIBLE : View.GONE);
            hide.setVisibility(fullscreen ? View.VISIBLE : View.GONE);
            resizePanel();
        }

        void selectPanel(int selected) {
            if (selected != NONE) zoom.resetGesture();
            if (panel == TOUCHPAD && selected != TOUCHPAD) active.controls.pad.finish(false);
            if (panel == KEYBOARD && selected != KEYBOARD) {
                ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                        .hideSoftInputFromWindow(active.controls.draft.getWindowToken(), 0);
                active.controls.draft.clearFocus();
            }
            panel = selected;
            active.controls.selectPanel(selected);
            sheet.setVisibility(selected == NONE ? View.GONE : View.VISIBLE);
            if (selected != NONE) {
                chrome = true;
                sheet.scrollTo(0, 0);
            }
            touchpad.setSelected(selected == TOUCHPAD);
            keyboard.setSelected(selected == KEYBOARD);
            touchpad.setText(selected == TOUCHPAD ? "Hide touchpad" : "Touchpad");
            keyboard.setText(selected == KEYBOARD ? "Hide keyboard" : "Keyboard");
            updateChrome();
            if (selected == KEYBOARD) {
                active.controls.draft.requestFocus();
                active.controls.draft.post(() -> {
                    if (attempt == active && active.remote.panel == KEYBOARD) {
                        ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                                .showSoftInput(active.controls.draft, InputMethodManager.SHOW_IMPLICIT);
                    }
                });
            }
        }

        void updateControls() {
            expand.setEnabled(sharing);
            touchpad.setEnabled(active.controls.canPoint);
            keyboard.setEnabled(active.controls.canType);
            if ((panel == TOUCHPAD && !active.controls.canPoint) || (panel == KEYBOARD && !active.controls.canType)) {
                selectPanel(NONE);
            }
            if (!sharing && fullscreen) setFullscreen(false);
            media.setContentDescription(fullscreen && active.controls.canPoint
                    ? "Live screen with pointer control" : "Live screen from your computer");
            String message = !sharing ? "Paired" : active.controls.key.isEmpty()
                    ? active.controls.status
                    : fullscreen && active.controls.canPoint ? (active.controls.absolute
                        ? "Tap to click · Hold to drag" : "Swipe to move · Tap to click")
                    : active.controls.canPoint && active.controls.canType ? "Live · Controls enabled"
                    : active.controls.canPoint ? "Live · Touchpad enabled" : "Live · Keyboard enabled";
            if (!message.contentEquals(connectionStatus.getText())) connectionStatus.setText(message);
        }
    }

    private final class ScreenPointer {
        private final RemoteLayout remote;
        private final RectF image = new RectF();
        private final int slop = ViewConfiguration.get(MainActivity.this).getScaledTouchSlop();
        private final Runnable longPress = this::startDrag;
        private final Runnable keepalive = this::keepDragging;
        private int finger = -1;
        private float x, y;
        private boolean moved;
        private boolean holding;

        ScreenPointer(RemoteLayout remote) {
            this.remote = remote;
        }

        boolean touch(MotionEvent event) {
            InputPanel controls = remote.active.controls;
            if (!remote.fullscreen || remote.panel != RemoteLayout.NONE || !controls.canPoint
                    || !remote.zoom.copyBounds(image)) {
                finish(false);
                return false;
            }

            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    x = event.getX();
                    y = event.getY();
                    if (!image.contains(x, y)) return false;
                    finger = event.getPointerId(0);
                    moved = false;
                    ui.postDelayed(longPress, ViewConfiguration.getLongPressTimeout());
                    return true;
                case MotionEvent.ACTION_MOVE:
                    int index = event.findPointerIndex(finger);
                    if (index < 0) return finger != -1;
                    float nextX = event.getX(index), nextY = event.getY(index);
                    int dx = Math.round(nextX - x), dy = Math.round(nextY - y);
                    if (!moved && !holding && Math.hypot(dx, dy) <= slop) return true;
                    moved = true;
                    ui.removeCallbacks(longPress);
                    if (image.contains(nextX, nextY)) {
                        if (controls.absolute) controls.point("point", image, nextX, nextY);
                        else if (dx != 0 || dy != 0) controls.queue(controls.move(dx, dy));
                    }
                    x = nextX;
                    y = nextY;
                    return true;
                case MotionEvent.ACTION_UP:
                    if (finger == -1) return false;
                    x = event.getX();
                    y = event.getY();
                    finish(image.contains(x, y));
                    return true;
                case MotionEvent.ACTION_POINTER_UP:
                    if (event.getPointerId(event.getActionIndex()) == finger) finish(false);
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    finish(false);
                    return true;
                default:
                    return finger != -1;
            }
        }

        private void startDrag() {
            if (finger < 0 || moved) return;
            InputPanel controls = remote.active.controls;
            if (controls.absolute && !controls.point("point", image, x, y)) return;
            holding = controls.queue(controls.action("drag-start", null, null));
            if (holding) ui.postDelayed(keepalive, 600);
        }

        private void keepDragging() {
            if (holding) {
                InputPanel controls = remote.active.controls;
                controls.queue(controls.action("drag-keepalive", null, null));
                ui.postDelayed(keepalive, 600);
            }
        }

        void finish(boolean tap) {
            InputPanel controls = remote.active.controls;
            if (holding) controls.queue(controls.action("drag-end", null, null));
            else if (finger != -1 && tap && !moved) {
                if (controls.absolute) controls.point("tap-point", image, x, y);
                else controls.click("left");
            }
            reset();
        }

        void reset() {
            ui.removeCallbacks(longPress);
            ui.removeCallbacks(keepalive);
            finger = -1;
            holding = false;
        }
    }

    private final class InputPanel {
        final Attempt active;
        final LinearLayout container;
        final LinearLayout pointer;
        final LinearLayout keyboard;
        final TextView feedback;
        final TextView keyboardTitle;
        final TextView textMode;
        final View keyboardLabel;
        final GridLayout primaryKeys;
        final LinearLayout extraKeys;
        final Button moreKeys;
        final Map<Button, String> requiredKeys = new HashMap<>();
        final Map<Button, String> requiredShortcuts = new HashMap<>();
        final LiveInput draft;
        final Button drag;
        final Touchpad pad;
        final ArrayDeque<JSONObject> pending = new ArrayDeque<>();

        String key = "";
        String status = "";
        boolean dragArmed;
        boolean canPoint;
        boolean absolute;
        boolean canType;

        InputPanel(Attempt active) {
            this.active = active;
            container = column();
            container.setPadding(dp(12), dp(8), dp(12), dp(12));
            pointer = column();
            addWithTop(container, pointer, 12);
            pointer.addView(text("Touchpad", 16, WHITE, true));
            paragraph(pointer, "Slide to move the cursor. Tap to click.", 4);
            pad = new Touchpad();
            pad.setBackground(shape(BACKGROUND, 16, LINE));
            pad.setContentDescription("Remote touchpad. Double tap to click with TalkBack.");
            pad.setFocusable(true);
            LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(-1, dp(132));
            size.topMargin = dp(8);
            pointer.addView(pad, size);
            row(pointer, button("Left click", false, ignored -> click("left")),
                    button("Right click", false, ignored -> click("right")));
            drag = button("Drag", false, ignored -> {
                if (dragArmed) {
                    pad.finish(false);
                    setDrag(false);
                } else {
                    setDrag(true);
                    showFeedback("Slide on the touchpad to drag. Lift your finger to release.");
                }
            });
            row(pointer, drag, scrollButton(-1, "Scroll up"), scrollButton(1, "Scroll down"));

            keyboard = column();
            addWithTop(container, keyboard, 16);
            keyboardTitle = text("Keyboard", 16, WHITE, true);
            keyboard.addView(keyboardTitle);
            textMode = text("", 14, MUTED, false);
            addWithTop(keyboard, textMode, 5);
            draft = attachField(new LiveInput(), keyboard, "Text to send", "Compose text", "",
                    InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
            keyboardLabel = keyboard.getChildAt(2);
            draft.setSingleLine(false);
            draft.setMinLines(1);
            draft.setMaxLines(2);
            draft.setMinHeight(dp(42));
            extraKeys = column();
            moreKeys = keyboardButton("More", "More keyboard keys", ignored -> {
                boolean expanded = extraKeys.getVisibility() != View.VISIBLE;
                extraKeys.setVisibility(expanded ? View.VISIBLE : View.GONE);
                ((Button) ignored).setText(expanded ? "Less" : "More");
                ignored.setContentDescription(expanded ? "Fewer keyboard keys" : "More keyboard keys");
            });
            primaryKeys = keyGrid(keyboard, 5, 48,
                    keyButton("Esc", "Escape"), keyButton("Tab", "Tab"), keyButton("Del", "Delete"),
                    keyButton("⌫", "Backspace"), keyButton("Enter", "Enter"),
                    keyButton("←", "Left"), keyButton("↑", "Up"), keyButton("↓", "Down"), keyButton("→", "Right"), moreKeys);
            keyboard.addView(extraKeys);
            keyGrid(extraKeys, 4, 48, keyButton("Home", "Home"), keyButton("End", "End"),
                    keyButton("PgUp", "PageUp"), keyButton("PgDn", "PageDown"));
            keyGrid(extraKeys, 3, 80,
                    shortcutButton("Copy", "Ctrl+C", "copy"), shortcutButton("Paste", "Ctrl+V", "paste"),
                    shortcutButton("Select all", "Ctrl+A", "select-all"), shortcutButton("Undo", "Ctrl+Z", "undo"),
                    shortcutButton("Redo", "Ctrl+Shift+Z", "redo"), shortcutButton("Save", "Ctrl+S", "save"),
                    shortcutButton("Find", "Ctrl+F", "find"), shortcutButton("Address", "Ctrl+L", "address"),
                    shortcutButton("Switch", "Alt+Tab", "switch-app"), shortcutButton("Paste T.", "Ctrl+Shift+V", "paste-terminal"));
            extraKeys.setVisibility(View.GONE);

            feedback = text("", 14, WHITE, false);
            feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            feedback.setVisibility(View.GONE);
            addWithTop(container, feedback, 10);
        }

        void setCompactKeyboard(boolean compact, boolean hideArrows) {
            int headerVis = compact ? View.GONE : View.VISIBLE;
            keyboardTitle.setVisibility(headerVis);
            textMode.setVisibility(headerVis);
            keyboardLabel.setVisibility(headerVis);
            // Keep navigation and More available even when the mobile IME is open.
            ((LinearLayout.LayoutParams) keyboard.getLayoutParams()).topMargin = dp(compact ? 2 : 16);
            ((LinearLayout.LayoutParams) draft.getLayoutParams()).topMargin = dp(compact ? 0 : 5);
            container.setPadding(dp(12), dp(compact ? 4 : 8), dp(12), dp(compact ? 6 : 12));
        }

        LinearLayout row(LinearLayout parent, Button... buttons) {
            LinearLayout line = new LinearLayout(MainActivity.this);
            for (Button button : buttons) {
                LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(0, -1, 1);
                if (line.getChildCount() > 0) size.leftMargin = dp(5);
                button.setPadding(dp(4), dp(7), dp(4), dp(7));
                line.addView(button, size);
            }
            addWithTop(parent, line, 5);
            return line;
        }

        Button keyboardButton(String label, String description, View.OnClickListener action) {
            Button key = button(label, false, action);
            key.setTextSize(12);
            key.setMinHeight(0); key.setMinimumHeight(0);
            key.setMinWidth(0); key.setMinimumWidth(0);
            key.setPadding(dp(2), 0, dp(2), 0);
            key.setSingleLine(true);
            key.setFocusable(false);
            key.setContentDescription(description);
            key.setTooltipText(description);
            return key;
        }

        GridLayout keyGrid(LinearLayout parent, int maximumColumns, int minimumWidth, Button... keys) {
            GridLayout grid = new GridLayout(MainActivity.this);
            grid.setColumnCount(maximumColumns);
            for (Button key : keys) {
                FrameLayout cell = new FrameLayout(MainActivity.this);
                cell.setMinimumWidth(dp(minimumWidth));
                cell.setContentDescription(key.getContentDescription());
                cell.setOnClickListener(ignored -> { if (key.isEnabled()) key.performClick(); });
                cell.setFocusable(false);
                cell.setAccessibilityDelegate(new View.AccessibilityDelegate() {
                    @Override public void onInitializeAccessibilityNodeInfo(View host, android.view.accessibility.AccessibilityNodeInfo info) {
                        super.onInitializeAccessibilityNodeInfo(host, info);
                        info.setClassName(Button.class.getName());
                        info.setText(key.getText());
                        info.setContentDescription(key.getContentDescription());
                    }
                });
                key.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
                cell.addView(key, new FrameLayout.LayoutParams(-1, dp(36), Gravity.CENTER));
                GridLayout.LayoutParams size = new GridLayout.LayoutParams();
                size.width = 0; size.height = dp(48);
                size.columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f);
                size.setMargins(dp(2), 0, dp(2), 0);
                grid.addView(cell, size);
            }
            grid.addOnLayoutChangeListener((view, l, t, r, b, ol, ot, or, ob) -> {
                int columns = Math.max(1, Math.min(maximumColumns, (r - l) / dp(minimumWidth + 4)));
                if (columns != grid.getColumnCount()) {
                    for (int i = 0; i < grid.getChildCount(); i++) {
                        GridLayout.LayoutParams size = (GridLayout.LayoutParams) grid.getChildAt(i).getLayoutParams();
                        size.columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f);
                        size.rowSpec = GridLayout.spec(GridLayout.UNDEFINED);
                        grid.getChildAt(i).setLayoutParams(size);
                    }
                    grid.setColumnCount(columns);
                }
            });
            addWithTop(parent, grid, 4);
            return grid;
        }

        Button keyButton(String label, String name) {
            Button key = keyboardButton(label, name, ignored -> {
                if ("Enter".equals(name)) draft.submitEnter();
                else queue(action("key", "key", name));
            });
            requiredKeys.put(key, name);
            return key;
        }

        Button shortcutButton(String label, String combination, String name) {
            Button key = keyboardButton(label, label + " (" + combination + ")", ignored -> queue(action("shortcut", "name", name)));
            requiredShortcuts.put(key, name);
            return key;
        }

        boolean supported(JSONArray values, String name) {
            if (values == null) return false;
            for (int i = 0; i < values.length(); i++) if (name.equals(values.optString(i))) return true;
            return false;
        }

        void updateKeyboardCapabilities(JSONObject capabilities) {
            JSONArray keys = capabilities == null ? null : capabilities.optJSONArray("keys");
            JSONArray shortcuts = capabilities == null ? null : capabilities.optJSONArray("shortcuts");
            for (Map.Entry<Button,String> entry : requiredKeys.entrySet()) {
                String name = entry.getValue();
                boolean legacy = "Enter".equals(name) || "Backspace".equals(name) || "Escape".equals(name)
                        || "Left".equals(name) || "Right".equals(name) || "Up".equals(name) || "Down".equals(name);
                setKeyboardEnabled(entry.getKey(), canType && (keys == null ? legacy : supported(keys, name)));
            }
            for (Map.Entry<Button,String> entry : requiredShortcuts.entrySet())
                setKeyboardEnabled(entry.getKey(), canType && supported(shortcuts, entry.getValue()));
        }

        void setKeyboardEnabled(Button button, boolean enabled) {
            button.setEnabled(enabled);
            if (button.getParent() instanceof View) {
                View cell = (View) button.getParent();
                cell.setEnabled(enabled);
                cell.setAlpha(enabled ? 1f : .4f);
            }
        }

        Button scrollButton(int steps, String label) {
            return button(label, false, ignored -> queue(action("scroll", "steps", steps)));
        }

        JSONObject action(String kind, String field, Object value) {
            Map<String, Object> data = new HashMap<>();
            data.put("type", kind);
            if (field != null) data.put(field, value);
            return new JSONObject(data);
        }

        JSONObject move(int dx, int dy) {
            Map<String, Object> data = new HashMap<>();
            data.put("type", "move");
            data.put("dx", dx);
            data.put("dy", dy);
            return new JSONObject(data);
        }

        boolean point(String kind, RectF image, float x, float y) {
            Map<String, Object> data = new HashMap<>();
            data.put("type", kind);
            data.put("x", normalized(x, image.left, image.width()));
            data.put("y", normalized(y, image.top, image.height()));
            return queue(new JSONObject(data));
        }

        int normalized(float value, float origin, float length) {
            return Math.max(0, Math.min(10000, Math.round((value - origin) * 10000 / length)));
        }

        void click(String name) {
            queue(action("click", "button", name));
        }

        void showFeedback(String message) {
            feedback.setText(message);
            feedback.setVisibility(message.isEmpty() ? View.GONE : View.VISIBLE);
        }

        void setDrag(boolean armed) {
            dragArmed = armed;
            drag.setText(armed ? "Cancel drag" : "Drag");
        }

        void update(JSONObject capabilities, boolean sharing) {
            String nextKey = sharing && capabilities != null ? capabilities.optString("key") : "";
            if (!key.equals(nextKey)) {
                clear();
                showFeedback("");
                key = nextKey;
            }
            canPoint = !key.isEmpty() && capabilities.optBoolean("pointer");
            boolean nextAbsolute = canPoint && capabilities.optBoolean("absolute");
            if (absolute != nextAbsolute) {
                active.remote.screenPointer.finish(false);
                pending.removeIf(action -> "point".equals(action.optString("type"))
                        || "tap-point".equals(action.optString("type")));
            }
            absolute = nextAbsolute;
            canType = !key.isEmpty() && capabilities.optBoolean("keyboard");
            updateKeyboardCapabilities(capabilities);
            selectPanel(active.remote.panel);
            if (!sharing) return;
            if (capabilities == null) {
                status = "Update Relay Desktop on your laptop to use controls.";
                return;
            }
            String message = capabilities.optString("message");
            if (message.isEmpty()) {
                if (key.isEmpty()) {
                    message = "Click Enable controls on your laptop.";
                    if ("Wayland".equals(capabilities.optString("platform"))) {
                        message += " Approve the desktop permission dialog there.";
                    }
                } else if (!canPoint) {
                    message = "This desktop granted keyboard access. Touchpad is unavailable.";
                } else if (!canType) {
                    message = "This desktop granted pointer access. Keyboard is unavailable.";
                }
            }
            status = message;
            if (canType) {
                textMode.setText("keys".equals(capabilities.optString("text"))
                        ? "Type below to send ASCII keys directly to the focused app."
                        : "Type below to send keys directly to the focused app.");
            }
        }

        void selectPanel(int selected) {
            pointer.setVisibility(canPoint && selected == RemoteLayout.TOUCHPAD ? View.VISIBLE : View.GONE);
            keyboard.setVisibility(canType && selected == RemoteLayout.KEYBOARD ? View.VISIBLE : View.GONE);
            if (selected != RemoteLayout.KEYBOARD) {
                draft.resetComposing();
                extraKeys.setVisibility(View.GONE);
                moreKeys.setText("More");
                moreKeys.setContentDescription("More keyboard keys");
            }
        }

        void sendTextRealtime(String text) {
            if (text == null || text.isEmpty() || !canType) return;
            text = text.replace("\r\n", "\n").replace('\r', '\n').replace("\0", "");
            int start = 0;
            while (start < text.length()) {
                int nl = text.indexOf('\n', start);
                String chunk = nl >= 0 ? text.substring(start, nl) : text.substring(start);
                sendChunked(chunk);
                if (nl >= 0) {
                    queue(action("key", "key", "Enter"));
                    start = nl + 1;
                } else {
                    break;
                }
            }
        }

        private void sendChunked(String chunk) {
            int offset = 0;
            while (offset < chunk.length()) {
                int end = offset;
                int bytes = 0;
                while (end < chunk.length()) {
                    int cp = chunk.codePointAt(end);
                    int charCount = Character.charCount(cp);
                    int utf8Bytes = cp <= 0x7f ? 1 : cp <= 0x7ff ? 2 : cp <= 0xffff ? 3 : 4;
                    if (bytes + utf8Bytes > 512) break;
                    bytes += utf8Bytes;
                    end += charCount;
                }
                if (end == offset) break;
                queue(action("text", "text", chunk.substring(offset, end)));
                offset = end;
            }
        }

        boolean queue(JSONObject item) {
            if (!visible || key.isEmpty()) return false;
            String kind = item.optString("type");
            boolean motion = "move".equals(kind) || "point".equals(kind);
            boolean empty = pending.isEmpty();
            JSONObject last = pending.peekLast();
            if ("point".equals(kind) && last != null && "point".equals(last.optString("type"))) {
                pending.removeLast();
                pending.addLast(item);
                return true;
            }
            if ("move".equals(kind) && last != null && "move".equals(last.optString("type"))) {
                int dx = last.optInt("dx") + item.optInt("dx");
                int dy = last.optInt("dy") + item.optInt("dy");
                if (Math.abs(dx) <= 4096 && Math.abs(dy) <= 4096) {
                    pending.removeLast();
                    pending.addLast(move(dx, dy));
                    return true;
                }
            }
            if ("text".equals(kind) && last != null && "text".equals(last.optString("type"))) {
                String prev = last.optString("text");
                String next = item.optString("text");
                String combined = prev + next;
                if (combined.getBytes(StandardCharsets.UTF_8).length <= 40) {
                    pending.removeLast();
                    pending.addLast(action("text", "text", combined));
                    return true;
                }
            }
            if (pending.size() >= 32) {
                if ("drag-end".equals(kind)) {
                    // Always make room for a release even if the connection is slow.
                    pending.clear();
                } else {
                    if (!motion && !"drag-keepalive".equals(kind)) showFeedback("Wait for the laptop to catch up.");
                    return false;
                }
            }
            pending.addLast(item);
            if (!active.busy && (!motion || empty)) schedule(motion ? 16 : 0);
            return true;
        }

        void send() {
            JSONArray batch = new JSONArray();
            while (batch.length() < 6 && !pending.isEmpty()) {
                batch.put(pending.removeFirst());
            }
            String grant = key;
            Consumer<JSONObject> success = reply -> resumeConnected(active);
            Consumer<Exception> failure = error -> {
                if (error instanceof PairClient.ServerError) {
                    int code = ((PairClient.ServerError) error).status;
                    if (code == 400 || code == 403 || code == 503) {
                        showFeedback(error.getMessage());
                        if (code == 400 && pad.holding) {
                            pad.finish(false);
                        }
                        if (code == 400 && active.remote.screenPointer.holding) {
                            active.remote.screenPointer.finish(false);
                        }
                        if (code != 400) {
                            clear();
                            active.nextFrame = 0;
                        }
                        resumeConnected(active);
                        return;
                    }
                }
                onNetworkError(active, error);
            };
            if (active.stream != null) {
                active.streamInputs++;
                Consumer<JSONObject> completed = reply -> ui.post(() -> {
                    active.streamInputs--;
                    if (attempt != active || ending) return;
                    int result = reply.optInt("status");
                    if (result == 200) success.accept(reply);
                    else failure.accept(new PairClient.ServerError(result, reply.optString("error")));
                });
                if (active.rtc == null || !active.rtc.input(grant, batch, completed)) active.stream.input(grant, batch, completed);
                if (active.streamInputs < LiveStream.INPUT_WINDOW) resumeConnected(active);
            } else {
                MainActivity.this.send(active, () -> active.client.input(active.token, grant, batch), success, failure);
            }
        }

        void clear() {
            pending.clear();
            pad.reset();
            draft.resetComposing();
            if (active.remote != null) active.remote.screenPointer.reset();
            setDrag(false);
        }

        void pause() {
            String grant = key;
            boolean release = canPoint && !grant.isEmpty();
            clear();
            if (release && active.stream == null) {
                JSONArray events = new JSONArray(Collections.singletonList(action("drag-end", null, null)));
                network.execute(() -> {
                    try {
                        active.client.input(active.token, grant, events);
                    } catch (Exception unreachable) {
                        // The laptop releases the drag when its input lease expires.
                    }
                });
            }
        }

        private final class LiveInput extends EditText {
            private String lastSynced = "";
            private boolean syncing;

            LiveInput() {
                super(MainActivity.this);
                setLongClickable(true);
                addTextChangedListener(new TextWatcher() {
                    @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
                    @Override public void onTextChanged(CharSequence s, int start, int before, int count) { }
                    @Override public void afterTextChanged(Editable s) {
                        if (syncing) return;
                        String next = s.toString();
                        applyDiff(next);
                        if (s.length() > 400) {
                            int cut = s.length() - 200;
                            if (Character.isLowSurrogate(s.charAt(cut))) cut++;
                            syncing = true;
                            s.delete(0, cut);
                            lastSynced = s.toString();
                            syncing = false;
                        }
                    }
                });
            }

            void resetComposing() {
                lastSynced = "";
                if (getText() != null && getText().length() > 0) {
                    syncing = true;
                    getText().clear();
                    syncing = false;
                }
            }

            private void applyDiff(String next) {
                int common = 0;
                int limit = Math.min(lastSynced.length(), next.length());
                while (common < limit) {
                    int cpA = lastSynced.codePointAt(common);
                    int cpB = next.codePointAt(common);
                    if (cpA != cpB) break;
                    common += Character.charCount(cpA);
                }
                int deletes = lastSynced.codePointCount(common, lastSynced.length());
                for (int i = 0; i < deletes; i++) {
                    queue(action("key", "key", "Backspace"));
                }
                if (common < next.length()) {
                    sendTextRealtime(next.substring(common));
                }
                lastSynced = next;
            }

            private void submitEnter() {
                if (queue(action("key", "key", "Enter"))) resetComposing();
            }

            private boolean atStart() {
                return getSelectionStart() <= 0 && getSelectionEnd() <= 0;
            }

            private boolean handleSpecialKey(int keyCode) {
                switch (keyCode) {
                    case KeyEvent.KEYCODE_ENTER:
                    case KeyEvent.KEYCODE_NUMPAD_ENTER:
                        submitEnter();
                        return true;
                    case KeyEvent.KEYCODE_DEL:
                        if (atStart()) {
                            queue(action("key", "key", "Backspace"));
                            return true;
                        }
                        return false;
                    case KeyEvent.KEYCODE_ESCAPE:
                        queue(action("key", "key", "Escape"));
                        return true;
                    case KeyEvent.KEYCODE_DPAD_LEFT:
                        queue(action("key", "key", "Left"));
                        return true;
                    case KeyEvent.KEYCODE_DPAD_UP:
                        queue(action("key", "key", "Up"));
                        return true;
                    case KeyEvent.KEYCODE_DPAD_DOWN:
                        queue(action("key", "key", "Down"));
                        return true;
                    case KeyEvent.KEYCODE_DPAD_RIGHT:
                        queue(action("key", "key", "Right"));
                        return true;
                    default:
                        return false;
                }
            }

            @Override public boolean onKeyDown(int keyCode, KeyEvent event) {
                if (handleSpecialKey(keyCode)) return true;
                return super.onKeyDown(keyCode, event);
            }

            @Override public InputConnection onCreateInputConnection(EditorInfo outAttrs) {
                InputConnection base = super.onCreateInputConnection(outAttrs);
                outAttrs.imeOptions = (outAttrs.imeOptions & ~EditorInfo.IME_MASK_ACTION)
                        | EditorInfo.IME_ACTION_NONE | EditorInfo.IME_FLAG_NO_FULLSCREEN;
                if (base == null) return null;
                return new InputConnectionWrapper(base, true) {
                    @Override public boolean commitText(CharSequence text, int cursorPosition) {
                        if ("\n".contentEquals(text == null ? "" : text)
                                || "\r\n".contentEquals(text == null ? "" : text)) {
                            submitEnter();
                            return true;
                        }
                        return super.commitText(text, cursorPosition);
                    }

                    @Override public boolean performEditorAction(int actionCode) {
                        switch (actionCode) {
                            case EditorInfo.IME_ACTION_UNSPECIFIED:
                            case EditorInfo.IME_ACTION_GO:
                            case EditorInfo.IME_ACTION_SEARCH:
                            case EditorInfo.IME_ACTION_SEND:
                            case EditorInfo.IME_ACTION_NEXT:
                            case EditorInfo.IME_ACTION_DONE:
                                submitEnter();
                                return true;
                            default:
                                return super.performEditorAction(actionCode);
                        }
                    }

                    @Override public boolean deleteSurroundingText(int beforeLength, int afterLength) {
                        if (atStart() && beforeLength > 0) {
                            for (int i = 0; i < beforeLength; i++) queue(action("key", "key", "Backspace"));
                            return true;
                        }
                        return super.deleteSurroundingText(beforeLength, afterLength);
                    }

                    @Override public boolean deleteSurroundingTextInCodePoints(int beforeLength, int afterLength) {
                        if (atStart() && beforeLength > 0) {
                            for (int i = 0; i < beforeLength; i++) queue(action("key", "key", "Backspace"));
                            return true;
                        }
                        return super.deleteSurroundingTextInCodePoints(beforeLength, afterLength);
                    }

                    @Override public boolean sendKeyEvent(KeyEvent event) {
                        if (event != null && event.getAction() == KeyEvent.ACTION_DOWN
                                && handleSpecialKey(event.getKeyCode())) {
                            return true;
                        }
                        return super.sendKeyEvent(event);
                    }
                };
            }
        }

        private final class Touchpad extends View {
            final int slop = ViewConfiguration.get(MainActivity.this).getScaledTouchSlop();
            final Runnable keepalive = this::keepHolding;
            int finger = -1;
            boolean moved;
            boolean holding;
            float x, y;

            Touchpad() {
                super(MainActivity.this);
                setClickable(true);
            }

            @Override public boolean performClick() {
                super.performClick();
                click("left");
                return true;
            }

            @Override public boolean onTouchEvent(MotionEvent event) {
                if (!canPoint) return false;
                switch (event.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        getParent().requestDisallowInterceptTouchEvent(true);
                        finger = event.getPointerId(0);
                        x = event.getX();
                        y = event.getY();
                        moved = false;
                        if (dragArmed) {
                            holding = queue(action("drag-start", null, null));
                            if (holding) ui.postDelayed(keepalive, 600);
                        }
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        int index = event.findPointerIndex(finger);
                        if (index < 0) return true;
                        int dx = Math.round(event.getX(index) - x);
                        int dy = Math.round(event.getY(index) - y);
                        if (!moved && !holding && Math.hypot(dx, dy) < slop) return true;
                        moved = true;
                        x += dx;
                        y += dy;
                        if (dx != 0 || dy != 0) queue(move(dx, dy));
                        return true;
                    case MotionEvent.ACTION_UP:
                    case MotionEvent.ACTION_POINTER_UP:
                        if (event.getPointerId(event.getActionIndex()) == finger) finish(true);
                        return true;
                    case MotionEvent.ACTION_CANCEL:
                        finish(false);
                        return true;
                    default:
                        return true;
                }
            }

            void keepHolding() {
                if (holding) {
                    queue(action("drag-keepalive", null, null));
                    ui.postDelayed(keepalive, 600);
                }
            }

            void finish(boolean tap) {
                if (holding) queue(action("drag-end", null, null));
                else if (finger != -1 && tap && !moved && !dragArmed) performClick();
                if (dragArmed) {
                    setDrag(false);
                    showFeedback("");
                }
                reset();
            }

            void reset() {
                ui.removeCallbacks(keepalive);
                if (finger != -1) getParent().requestDisallowInterceptTouchEvent(false);
                finger = -1;
                holding = false;
            }
        }
    }

    private final class PairingArt extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Shader surface = new LinearGradient(
                0, 20, 0, 110, 0xff505155, 0xff27282b, Shader.TileMode.CLAMP);

        PairingArt() {
            super(MainActivity.this);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            float scale = Math.min(getWidth() / 270f, getHeight() / 141f);
            canvas.save();
            canvas.translate((getWidth() - 270 * scale) / 2, 0);
            canvas.scale(scale, scale);
            paint.setStyle(Paint.Style.FILL);
            paint.setShader(surface);
            canvas.drawRoundRect(21, 22, 112, 110, 22, 22, paint);
            canvas.drawRoundRect(165, 28, 245, 116, 22, 22, paint);
            paint.setShader(null);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(1f);
            paint.setColor(0xff67676b);
            canvas.drawRoundRect(21, 22, 112, 110, 22, 22, paint);
            canvas.drawRoundRect(165, 28, 245, 116, 22, 22, paint);
            paint.setColor(WHITE);
            paint.setStrokeWidth(2.2f);
            paint.setStrokeCap(Paint.Cap.ROUND);
            canvas.drawRoundRect(44, 47, 90, 74, 5, 5, paint);
            canvas.drawLine(67, 74, 67, 82, paint);
            canvas.drawLine(58, 82, 76, 82, paint);
            canvas.drawRoundRect(192, 50, 219, 95, 6, 6, paint);
            canvas.drawLine(202, 88, 209, 88, paint);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(ACCENT);
            canvas.drawCircle(126, 69, 2, paint);
            canvas.drawCircle(138, 69, 3, paint);
            canvas.drawCircle(150, 69, 2, paint);
            canvas.restore();
        }
    }
}
