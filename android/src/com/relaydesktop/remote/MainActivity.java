package com.relaydesktop.remote;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Space;
import android.widget.TextView;

import java.io.IOException;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

import javax.net.ssl.SSLException;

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

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService network = Executors.newSingleThreadExecutor();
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
        ImageView screen;
        TextView screenStatus;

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
        schedule(0);
    }

    @Override
    public void onStop() {
        visible = false;
        ui.removeCallbacks(poll);
        super.onStop();
    }

    @Override
    public void onDestroy() {
        ending = true;
        closeAttempt();
        network.shutdown();
        super.onDestroy();
    }

    private void showStart(String error) {
        startPage(useInternet ? "Internet" : "Same Wi-Fi");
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
        startPage("Connected");
        heading("Live screen", computer);
        LinearLayout panel = card();
        active.screenStatus = text("On your laptop, click Share screen in Relay Desktop.", 14, WHITE, true);
        panel.addView(active.screenStatus);
        active.screen = new ImageView(this);
        active.screen.setScaleType(ImageView.ScaleType.FIT_CENTER);
        active.screen.setBackgroundColor(BACKGROUND);
        active.screen.setContentDescription("Live screen from your computer");
        active.screen.setVisibility(View.GONE);
        LinearLayout.LayoutParams imageSize = new LinearLayout.LayoutParams(-1, dp(248));
        imageSize.topMargin = dp(10);
        panel.addView(active.screen, imageSize);
        addButton(footer(), "Disconnect", false, ignored -> reset(null), 0);
    }

    private void showFrame(Attempt active, JSONObject reply) {
        if (!reply.optBoolean("sharing")) {
            active.screen.setVisibility(View.GONE);
            active.screen.setImageDrawable(null);
            active.frameSequence = 0;
            active.screenStatus.setText(active.screenSupported
                    ? "On your laptop, click Share screen in Relay Desktop."
                    : "Update Relay Desktop on your laptop to enable live viewing.");
            return;
        }
        String frame = reply.optString("frame");
        if (!frame.isEmpty()) {
            byte[] jpeg = Base64.decode(frame, Base64.DEFAULT);
            Bitmap image = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.length);
            if (image == null) return;
            active.screen.setImageBitmap(image);
            active.screen.setVisibility(View.VISIBLE);
            active.frameSequence = reply.optInt("sequence");
        }
        active.screenStatus.setText("Screen sharing is on");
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
        if (active.token != null) {
            String token = active.token;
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
                showFrame(active, reply);
                schedule(reply.optBoolean("sharing") ? 360 : 1300);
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
                        schedule(1000);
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

    private void send(Attempt active, Callable<JSONObject> action, Consumer<JSONObject> success) {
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
                        onNetworkError(active, error);
                    }
                });
            }
        });
    }

    private void onNetworkError(Attempt active, Exception error) {
        if (active.screen != null) showFrame(active, new JSONObject());
        if (error instanceof PairClient.ServerError) {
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
            String token = active.token;
            network.execute(() -> {
                try {
                    if (token != null && !token.isEmpty()) {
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
                Uri qr = Uri.parse(data.getStringExtra("code"));
                try {
                    begin(new PairClient.Details(
                            qr.getQueryParameter("address"), qr.getQueryParameter("fingerprint"), qr.getQueryParameter("code")));
                } catch (PairClient.InvalidDetails invalid) {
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
        TextView caption = text(label, 12, MUTED, true);
        addWithTop(parent, caption, 13);
        EditText input = new EditText(this);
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
        addWithTop(parent, button, top);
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
