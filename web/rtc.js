/* Direct video and controls; authenticated signaling stays inside the paired relay. */
class RelayRtc {
  constructor(current, request, label) {
    this.current = current;
    this.request = request;
    this.label = label;
    this.generation = Array.from(crypto.getRandomValues(new Uint8Array(24)), n => n.toString(16).padStart(2, '0')).join('').slice(0, 32);
    this.closed = false;
    this.direct = false;
    this.pending = [];
    this.inputChain = Promise.resolve();
    this.inputs = 0;
    this.signalChain = Promise.resolve();
  }
  api(operation, body = {}) {
    return this.request('rtc/' + operation, {key: this.current.key, generation: this.generation, ...body});
  }
  signal(type, body = {}) {
    this.signalChain = this.signalChain.then(() => this.api('signal', {signal: {generation: this.generation, type, body}}));
    return this.signalChain;
  }
  async start() {
    try {
      this.pc = new RTCPeerConnection({iceServers: [{urls: 'stun:stun.l.google.com:19302'}]});
      const pc = this.pc;
      pc.onicecandidate = event => {
        if (event.candidate && !this.closed) this.signal('candidate', event.candidate.toJSON()).catch(() => this.fallback());
      };
      pc.onconnectionstatechange = () => {
        clearTimeout(this.lost);
        if (pc.connectionState === 'failed' || pc.connectionState === 'closed') this.fallback();
        else if (pc.connectionState === 'disconnected') this.lost = setTimeout(() => this.fallback(), 3000);
      };
      const sender = pc.addTrack(this.current.stream.getVideoTracks()[0], this.current.stream);
      const settings = this.current.stream.getVideoTracks()[0].getSettings();
      const params = sender.getParameters();
      params.encodings = [{maxBitrate: 2500000, maxFramerate: 30,
        scaleResolutionDownBy: Math.max(1, (settings.width || 1280) / 1280, (settings.height || 720) / 720)}];
      params.degradationPreference = 'maintain-framerate';
      await sender.setParameters(params);
      this.channel = pc.createDataChannel('relay-control', {ordered: true});
      this.channel.onclose = () => this.fallback();
      this.channel.onerror = () => this.fallback();
      this.channel.onmessage = event => this.control(event.data);
      const offer = await pc.createOffer();
      // Queue the offer before setLocalDescription can emit candidates.
      await this.signal('offer', {type: offer.type, sdp: offer.sdp});
      await pc.setLocalDescription(offer);
      if (this.closed) return;
      this.timeout = setTimeout(() => this.fallback(), 8000);
      this.poll();
    } catch { this.fallback(); }
  }
  async poll() {
    if (this.closed) return;
    try {
      const {signals} = await this.api('events');
      for (const signal of signals) {
        if (signal.generation !== this.generation || this.closed) continue;
        if (signal.type === 'answer') {
          await this.pc.setRemoteDescription(signal.body);
          for (const candidate of this.pending.splice(0)) await this.pc.addIceCandidate(candidate);
        } else if (signal.type === 'candidate') {
          if (this.pc.remoteDescription) await this.pc.addIceCandidate(signal.body);
          else this.pending.push(signal.body);
        } else if (signal.type === 'failed') {
          this.fallback(); return;
        } else if (signal.type === 'ready') {
          this.peerReady = true;
        }
      }
      if (this.peerReady && !this.direct && this.channel.readyState === 'open' && !this.closed) {
        await this.api('active', {active: true});
        if (this.closed) return;
        this.direct = true;
        clearTimeout(this.timeout);
        this.label('Direct connection');
        this.channel.send(JSON.stringify({type: 'active'}));
      }
    } catch { this.fallback(); return; }
    if (!this.closed) this.timer = setTimeout(() => this.poll(), 250);
  }
  control(raw) {
    if (this.closed || !this.direct || this.inputs >= 4 || typeof raw !== 'string' || raw.length > 7000) {
      this.fallback(); return;
    }
    let message;
    try { message = JSON.parse(raw); } catch { this.fallback(); return; }
    this.inputs++;
    this.inputChain = this.inputChain.then(async () => {
      if (this.closed) return;
      let reply;
      try { reply = await this.api('input', {id: message.id, input: message.input}); }
      catch (error) { reply = {id: message.id, status: error.status || 503, error: error.message}; }
      if (!this.closed && this.channel.readyState === 'open') this.channel.send(JSON.stringify(reply));
    }).catch(() => this.fallback()).finally(() => this.inputs--);
  }
  fallback() {
    if (this.closed) return;
    this.api('active', {active: false}).catch(() => {});
    this.signal('failed').catch(() => {});
    this.close();
    this.label('Relay connection');
  }
  close() {
    if (this.closed) return;
    this.closed = true;
    this.direct = false;
    clearTimeout(this.timer); clearTimeout(this.timeout); clearTimeout(this.lost);
    if (this.channel) { this.channel.onclose = null; this.channel.close(); }
    if (this.pc) { this.pc.onconnectionstatechange = null; this.pc.close(); }
  }
}
