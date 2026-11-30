package com.relaydesktop.remote;

import android.content.Context;
import android.os.Handler;
import android.view.TextureView;
import android.view.View;
import android.graphics.SurfaceTexture;
import org.json.JSONObject;
import org.json.JSONArray;
import org.webrtc.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Consumer;

/** Receive-only direct media; session authorization and fallback remain on paired TLS. */
final class RtcPeer implements AutoCloseable {
    interface Listener { void size(int w, int h); void fallback(); }
    private final Handler ui;
    private final TextureView view;
    private final LiveStream stream;
    private final Listener listener;
    private final Context context;
    private final Map<Long, Consumer<JSONObject>> replies = new HashMap<>();
    private final List<IceCandidate> candidates = new ArrayList<>();
    private static boolean initialized;
    private PeerConnectionFactory factory;
    private PeerConnection pc;
    private EglBase egl;
    private EglRenderer renderer;
    private VideoTrack track;
    private DataChannel channel;
    private String generation;
    private long sequence;
    private boolean remoteSet, ready, direct;
    private volatile boolean closed;
    volatile boolean showing;
    private int width, height;
    private final Runnable timeout = () -> fail(true);

    RtcPeer(Context context, Handler ui, TextureView view, LiveStream stream, Listener listener) {
        this.context=context.getApplicationContext(); this.ui=ui; this.view=view; this.stream=stream; this.listener=listener;
    }
    void pause() { if (started()) fail(true); }
    boolean isClosed() { return closed; }
    boolean started() { return generation != null; }
    void signal(JSONObject message) {
        if (closed) return;
        try {
            String kind=message.getString("type");
            String next=message.getString("generation");
            if (!next.matches("[A-Za-z0-9_-]{32}")) throw new IllegalArgumentException();
            if (kind.equals("offer")) {
                if (pc != null) { fail(true); return; }
                generation=next;
                open(message.getJSONObject("body").getString("sdp"));
            } else if (next.equals(generation)) {
                if (kind.equals("candidate")) {
                    JSONObject body=message.getJSONObject("body");
                    IceCandidate ice=new IceCandidate(body.optString("sdpMid", "0"), body.optInt("sdpMLineIndex",0),body.getString("candidate"));
                    if (remoteSet) pc.addIceCandidate(ice);
                    else if (candidates.size()<64) candidates.add(ice);
                    else fail(true);
                } else if (kind.equals("failed")) fail(false);
            }
        } catch (Exception | LinkageError failure) { fail(true); }
    }
    private void send(String type, JSONObject body) {
        if (closed || generation==null) return;
        try { stream.rtc(new JSONObject().put("generation",generation).put("type",type).put("body",body)); }
        catch (Exception failure) { fail(false); }
    }
    private void open(String sdp) {
        synchronized (RtcPeer.class) {
            if (!initialized) {
                PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(context).createInitializationOptions());
                initialized=true;
            }
        }
        view.setAlpha(0f); view.setVisibility(View.VISIBLE);
        egl=EglBase.create();
        factory=PeerConnectionFactory.builder().setVideoDecoderFactory(new DefaultVideoDecoderFactory(egl.getEglBaseContext())).createPeerConnectionFactory();
        renderer=new EglRenderer("RelayRtc");
        renderer.init(egl.getEglBaseContext(),EglBase.CONFIG_PLAIN,new GlRectDrawer());
        renderer.addFrameListener(bitmap -> ui.post(() -> {
            if (!closed && !ready) { ready=true; send("ready",new JSONObject()); }
        }),0f);
        view.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            public void onSurfaceTextureAvailable(SurfaceTexture texture,int w,int h) { if (!closed) renderer.createEglSurface(texture); }
            public void onSurfaceTextureSizeChanged(SurfaceTexture texture,int w,int h) { }
            public boolean onSurfaceTextureDestroyed(SurfaceTexture texture) { if (!closed) renderer.releaseEglSurface(() -> {}); return true; }
            public void onSurfaceTextureUpdated(SurfaceTexture texture) { }
        });
        if (view.isAvailable()) renderer.createEglSurface(view.getSurfaceTexture());
        PeerConnection.RTCConfiguration config=new PeerConnection.RTCConfiguration(Collections.singletonList(
            PeerConnection.IceServer.builder("stun:stun.l.google.com:19302").createIceServer()));
        config.sdpSemantics=PeerConnection.SdpSemantics.UNIFIED_PLAN;
        pc=factory.createPeerConnection(config,new PeerConnection.Observer() {
            public void onSignalingChange(PeerConnection.SignalingState state) { }
            public void onIceConnectionChange(PeerConnection.IceConnectionState state) { }
            public void onConnectionChange(PeerConnection.PeerConnectionState state) {
                ui.post(() -> { if (closed) return;
                    if (state==PeerConnection.PeerConnectionState.FAILED) fail(true);
                    else if (state==PeerConnection.PeerConnectionState.DISCONNECTED) { ui.removeCallbacks(timeout); ui.postDelayed(timeout,3000); }
                    else if (state==PeerConnection.PeerConnectionState.CONNECTED && direct) ui.removeCallbacks(timeout);
                });
            }
            public void onIceConnectionReceivingChange(boolean receiving) { }
            public void onIceGatheringChange(PeerConnection.IceGatheringState state) { }
            public void onIceCandidate(IceCandidate candidate) { ui.post(() -> {
                try { send("candidate",new JSONObject().put("candidate",candidate.sdp).put("sdpMid",candidate.sdpMid).put("sdpMLineIndex",candidate.sdpMLineIndex)); }
                catch(Exception failure) { fail(true); }
            }); }
            public void onIceCandidatesRemoved(IceCandidate[] candidates) { }
            public void onAddStream(MediaStream media) { }
            public void onRemoveStream(MediaStream media) { }
            public void onRenegotiationNeeded() { }
            public void onDataChannel(DataChannel next) { ui.post(() -> attach(next)); }
            public void onAddTrack(RtpReceiver receiver, MediaStream[] streams) { ui.post(() -> {
                if (closed || !(receiver.track() instanceof VideoTrack)) return;
                track=(VideoTrack)receiver.track();
                track.addSink(frame -> {
                    if (closed) return;
                    int w=frame.getRotatedWidth(),h=frame.getRotatedHeight();
                    if (!showing || width!=w || height!=h) ui.post(() -> {
                        if (closed) return;
                        showing=true; width=w; height=h;
                        view.setAlpha(1f); view.setVisibility(View.VISIBLE); listener.size(w,h);
                    });
                    renderer.onFrame(frame);
                });
            }); }
        });
        if (pc==null) { fail(true); return; }
        pc.setRemoteDescription(new SdpObserver() {
            public void onSetSuccess() { ui.post(() -> {
                if (closed) return;
                remoteSet=true;
                for (IceCandidate ice:candidates) pc.addIceCandidate(ice);
                candidates.clear();
                pc.createAnswer(new SdpObserver() {
                    public void onCreateSuccess(SessionDescription answer) { ui.post(() -> {
                        if (closed) return;
                        pc.setLocalDescription(new SdpObserver() {
                            public void onSetSuccess() { ui.post(() -> {
                                try { send("answer",new JSONObject().put("type","answer").put("sdp",answer.description)); }
                                catch(Exception failure) { fail(true); }
                            }); }
                            public void onCreateSuccess(SessionDescription unused) { }
                            public void onCreateFailure(String error) { ui.post(() -> fail(true)); }
                            public void onSetFailure(String error) { ui.post(() -> fail(true)); }
                        },answer);
                    }); }
                    public void onSetSuccess() { }
                    public void onCreateFailure(String error) { ui.post(() -> fail(true)); }
                    public void onSetFailure(String error) { ui.post(() -> fail(true)); }
                },new MediaConstraints());
            }); }
            public void onCreateSuccess(SessionDescription unused) { }
            public void onCreateFailure(String error) { ui.post(() -> fail(true)); }
            public void onSetFailure(String error) { ui.post(() -> fail(true)); }
        },new SessionDescription(SessionDescription.Type.OFFER,sdp));
        ui.postDelayed(timeout,8000);
    }
    private void attach(DataChannel next) {
        if (closed || channel!=null) { next.close(); return; }
        if (!"relay-control".equals(next.label())) { next.close(); fail(true); return; }
        channel=next;
        channel.registerObserver(new DataChannel.Observer() {
            public void onBufferedAmountChange(long previous) { }
            public void onStateChange() { ui.post(() -> { if (!closed && channel.state()==DataChannel.State.CLOSED) fail(true); }); }
            public void onMessage(DataChannel.Buffer buffer) {
                if (buffer.binary || buffer.data.remaining()>8192) { ui.post(() -> fail(true)); return; }
                byte[] bytes=new byte[buffer.data.remaining()];buffer.data.get(bytes);
                ui.post(() -> {
                    if (closed) return;
                    try {
                        JSONObject value=new JSONObject(new String(bytes,StandardCharsets.UTF_8));
                        if ("active".equals(value.optString("type"))) { direct=true; ui.removeCallbacks(timeout); return; }
                        Consumer<JSONObject> callback=replies.remove(value.getLong("id"));
                        if (callback==null) { fail(true); return; }
                        callback.accept(value);
                    } catch(Exception failure) { fail(true); }
                });
            }
        });
    }
    boolean input(String key,JSONArray actions,Consumer<JSONObject> callback) {
        if (!direct || closed) return false;
        if (channel==null || channel.state()!=DataChannel.State.OPEN || channel.bufferedAmount()>32768 || replies.size()>=4) { fail(true); return false; }
        try {
            long id=++sequence;
            JSONObject value=new JSONObject().put("id",id).put("input",new JSONObject().put("key",key).put("actions",actions));
            replies.put(id,callback);
            if (!channel.send(new DataChannel.Buffer(ByteBuffer.wrap(value.toString().getBytes(StandardCharsets.UTF_8)),false))) { fail(true); return true; }
            ui.postDelayed(() -> { if (!closed && replies.containsKey(id)) fail(true); },3000);
        } catch(Exception failure) { fail(true); }
        return true;
    }
    private void fail(boolean notify) {
        if (closed) return;
        if (notify) send("failed",new JSONObject());
        close(); listener.fallback();
    }
    @Override public void close() {
        if (closed) return;
        closed=true; direct=false; showing=false;ui.removeCallbacks(timeout);
        view.setSurfaceTextureListener(null);
        if (channel!=null) { channel.unregisterObserver();channel.close();channel.dispose(); }
        if (pc!=null) { pc.close();pc.dispose(); }
        if (renderer!=null) renderer.release();
        if (factory!=null) factory.dispose();
        if (egl!=null) egl.release();
        for (Consumer<JSONObject> callback:new ArrayList<>(replies.values())) {
            try { callback.accept(new JSONObject().put("status",403).put("error","Direct connection ended; input was not repeated.")); }
            catch(Exception ignored) { }
        }
        replies.clear();
        view.setAlpha(1f); view.setVisibility(View.GONE);
    }
}
