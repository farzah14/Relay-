// Run: node web/test-auto-connect.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(__dirname + '/app.js', 'utf8');
const tick = async () => { await new Promise(setImmediate); await new Promise(setImmediate); };

function dashboard() {
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, { hidden: false, disabled: false, textContent: '',
      getAttribute: () => '', setAttribute() {}, removeAttribute() {} });
    return elements.get(id);
  };
  let resolveCapture, rejectCapture;
  const capture = new Promise((resolve, reject) => { resolveCapture = resolve; rejectCapture = reject; });
  const calls = [];
  let activation = false;
  let stopped = 0;
  const track = { readyState: 'live', stop() { stopped++; }, addEventListener() {} };
  const stream = { getVideoTracks: () => [track], getTracks: () => [track] };
  const state = { computer: 'Test laptop', pending: { id: 'session-1', device: 'Phone', connection: 'Internet' },
    sessionId: null, connected: null, invite: { state: 'idle', seconds: 0 },
    compatibility: { sessionType: 'wayland', sessionLabel: 'Wayland', controls: 'available',
      pointer: true, keyboard: true, clipboard: true, lanAvailable: true, problems: [],
      summary: 'Wayland session ready for screen sharing and remote controls.' },
    input: { state: 'disabled', platform: 'Wayland' }, inputClient: true, inputReady: false };
  const context = vm.createContext({ console, URL, setTimeout: () => {}, clearTimeout() {},
    location: { hash: '' }, sessionStorage: { getItem: () => null },
    document: { getElementById: element, querySelectorAll: () => [] },
    MediaStreamTrackProcessor: class {},
    navigator: { mediaDevices: { getDisplayMedia() {
      assert.equal(activation, true, 'Capture must start during Approve click');
      calls.push('capture'); return capture;
    } } },
    fetch: async (url, options) => {
      const name = url.slice('/api/'.length);
      calls.push(name);
      if (name === 'approve') {
        state.pending = null; state.sessionId = 'session-1'; state.connected = 'Phone';
      }
      if (name === 'input/enable') state.input.state = 'enabled';
      if (name === 'input/disable') state.input.state = 'disabled';
      return { ok: true, json: async () => name === 'state' ? structuredClone(state)
        : name === 'screen/start' ? { key: 'screen-key', codec: 'jpeg' } : {} };
    },
  });
  vm.runInContext(source, context);
  context.fixture = structuredClone(state);
  vm.runInContext('latest = fixture; sendFrames = () => {};', context);
  return { state, calls, context, stream, element, resolveCapture, rejectCapture,
    stopped: () => stopped,
    approve() { activation = true; const result = element('approve').onclick(); activation = false; return result; },
    refresh: () => vm.runInContext('refresh()', context),
  };
}

(async () => {
  {
    const d = dashboard(); const pending = d.approve();
    assert(d.calls.includes('capture'));
    d.resolveCapture(d.stream); await pending;
    assert.equal(d.calls.filter(x => x === 'screen/start').length, 1);
    assert.equal(d.calls.includes('input/enable'), false, 'Wait for first live frame');
    d.state.inputReady = true; await d.refresh(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 1);
    await d.element('disable-input').onclick(); await d.refresh(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 1, 'Manual disable must stick');
  }
  {
    const d = dashboard();
    d.state.compatibility.sessionType = 'windows';
    d.state.input.platform = 'Windows';
    await d.refresh();
    const pending = d.approve(); d.resolveCapture(d.stream); await pending;
    d.state.inputReady = true; await d.refresh(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 0, 'Windows requires explicit control consent');
    assert(d.element('input-status').textContent.includes('active Windows app'));
    await d.element('enable-input').onclick(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 1);
    await d.element('disable-input').onclick(); await d.refresh(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 1, 'Disable must remain effective');
  }
  {
    const d = dashboard(); const pending = d.approve();
    d.rejectCapture(new Error('Cancelled')); await pending; await tick();
    assert.equal(d.state.connected, 'Phone');
    assert.equal(d.calls.includes('screen/start'), false);
    assert.equal(d.calls.includes('input/enable'), false);
    assert.equal(d.element('start-screen').disabled, false);
  }
  {
    const d = dashboard(); const pending = d.approve(); await tick();
    d.state.sessionId = null; d.state.connected = null; await d.refresh();
    d.resolveCapture(d.stream); await pending;
    assert.equal(d.calls.includes('screen/start'), false, 'Expired session must not capture');
    assert(d.stopped() > 0, 'Stop capture acquired after disconnect');
  }
  {
    const d = dashboard(); const pending = d.approve(); d.resolveCapture(d.stream); await pending;
    d.state.inputClient = false; d.state.inputReady = true; await d.refresh(); await tick();
    assert.equal(d.calls.includes('input/enable'), false, 'Old phone remains view-only');
    d.state.inputClient = true;
    await d.refresh(); await tick();
    // A portal denial/revocation must not trigger repeated automatic retries.
    d.state.input = { state: 'disabled', message: 'Permission declined' };
    await d.refresh(); await d.refresh(); await tick();
    assert.equal(d.calls.filter(x => x === 'input/enable').length, 1);
  }
  {
    // View-only compatibility before pairing suppresses automatic control requests.
    const d = dashboard();
    d.state.compatibility = {
      sessionType: 'x11', sessionLabel: 'X11', controls: 'unavailable',
      pointer: false, keyboard: false, clipboard: false, lanAvailable: true,
      problems: [{ code: 'x11_no_xtest', title: 'XTest extension unavailable', detail: 'No XTest.' }],
      summary: 'Remote controls are unavailable in this X11 session.',
    };
    d.state.input = { state: 'unavailable', message: 'No XTest.' };
    await d.refresh();
    assert.equal(d.element('compatibility').hidden, false);
    assert.equal(d.element('compat-controls').textContent, 'View-only');
    assert(d.element('compat-problems').textContent.includes('XTest extension unavailable'));
    const pending = d.approve(); d.resolveCapture(d.stream); await pending;
    d.state.inputReady = true; await d.refresh(); await tick();
    assert.equal(d.calls.includes('input/enable'), false, 'Unavailable controls must suppress automatic input/enable');
    assert.equal(d.element('enable-input').hidden, true);
  }
  {
    // Browser screen-sharing errors stay distinct from remote-control permission errors.
    const d = dashboard();
    const err = new Error('Permission denied'); err.name = 'NotAllowedError';
    const pending = d.approve(); d.rejectCapture(err); await pending; await tick();
    assert(d.element('screen-status').textContent.includes('Browser screen sharing'));
    assert(d.element('screen-status').textContent.includes('Remote-control permission is separate'));
  }
  console.log('PASS: approval capture, readiness, manual disable, cancellation, disconnect race, old phone, unavailable view-only, separated errors, and no permission retry loop');
})().catch(error => { console.error(error); process.exitCode = 1; });
