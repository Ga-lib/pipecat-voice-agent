const $ = (id) => document.getElementById(id);
const SPEAKER_RATE = 24000;
const KEEP_AWAKE_MS = 4 * 60 * 1000;
const START_DELAY = 0.08; // Seconds of audio kept ready, so small network delays are not heard.
const ENDINGS = {
  ended: ['Conversation ended.', false],
  idle: ['The conversation ended because it was quiet for two minutes.', false],
  limit: ['Time is up for this conversation. You can start another one.', false],
  failed: ['The agent stopped. The Gemini key may be wrong or its free quota used up.', true],
};

let demoOffered = false;
let session = null; // The running conversation

function show(text, { error = false, state } = {}) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
  if (state) $('stage').dataset.state = state;
}

function setLevel(id, level, strength) {
  $(id).style.transform = `scale(${1 + Math.min(level * 3, 1) * strength})`;
}

function loudness(samples, scale) {
  let sum = 0;
  for (const sample of samples) sum += (sample / scale) ** 2;
  return Math.sqrt(sum / samples.length);
}

async function openMicrophone() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('This browser cannot use a microphone here.');
  try {
    return await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (error) {
    if (error.name === 'NotAllowedError') throw new Error('Microphone access is blocked. Allow it in the browser and try again.');
    throw new Error('No working microphone was found.');
  }
}

/** Plays the agent's audio chunks one after another. */
class Speaker {
  constructor(context) {
    this.context = context;
    this.meter = new AnalyserNode(context, { fftSize: 512 });
    this.meter.connect(context.destination);
    this.playing = new Set();
    this.nextStart = 0;
  }

  play(data) {
    const samples = new Int16Array(data);
    if (!samples.length) return;
    const buffer = this.context.createBuffer(1, samples.length, SPEAKER_RATE);
    buffer.getChannelData(0).set(Float32Array.from(samples, (sample) => sample / 32768));
    const source = new AudioBufferSourceNode(this.context, { buffer });
    source.connect(this.meter);
    const now = this.context.currentTime;
    if (this.nextStart < now) this.nextStart = now + START_DELAY;
    source.start(this.nextStart);
    this.nextStart += buffer.duration;
    this.playing.add(source);
    source.onended = () => this.playing.delete(source);
  }

  /** The user started talking: drop everything that is still waiting to play. */
  interrupt() {
    this.playing.forEach((source) => source.stop());
    this.playing.clear();
    this.nextStart = 0;
  }

  level() {
    const samples = new Float32Array(this.meter.fftSize);
    this.meter.getFloatTimeDomainData(samples);
    return loudness(samples, 1);
  }
}

function connect(credentials) {
  const socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/talk`);
  socket.binaryType = 'arraybuffer';
  const { timeZone: timezone } = Intl.DateTimeFormat().resolvedOptions();
  socket.addEventListener('open', () => socket.send(JSON.stringify({ ...credentials, timezone })));
  return socket;
}

function tick() {
  const left = Math.max(0, Math.round((session.endsAt - Date.now()) / 1000));
  $('timer').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left`;
}

function goLive(expiresIn) {
  session.live = true;
  session.endsAt = Date.now() + expiresIn * 1000;
  $('password').value = '';
  $('signin').hidden = $('try-demo').hidden = true;
  $('controls').hidden = $('timer').hidden = false;
  $('stop').focus();
  session.timers = [
    setInterval(tick, 1000),
    setInterval(() => setLevel('agent-ring', session.speaker.level(), 0.55), 80),
    // A free server falls asleep without web traffic, which would end the conversation.
    setInterval(() => fetch('/health').catch(() => {}), KEEP_AWAKE_MS),
  ];
  tick();
  show('Connected. The agent will greet you.', { state: 'live' });
}

function finish(text, error = false) {
  const current = session;
  session = null;
  if (current) {
    current.timers.forEach(clearInterval);
    current.stream.getTracks().forEach((track) => track.stop());
    current.socket?.close();
    current.context.close().catch(() => {});
  }
  setLevel('agent-ring', 0, 0);
  setLevel('user-ring', 0, 0);
  $('signin').hidden = false;
  $('try-demo').hidden = !demoOffered;
  $('start').disabled = $('try-demo').disabled = false;
  $('controls').hidden = $('timer').hidden = true;
  $('mute').setAttribute('aria-pressed', 'false');
  $('mute').textContent = 'Mute';
  show(text, { error, state: 'idle' });
}

function handleMessage(current, { data }) {
  if (session !== current) return;
  if (data instanceof ArrayBuffer) {
    current.speaker.play(data);
    return;
  }
  const message = JSON.parse(data);
  if (message.type === 'ready') goLive(message.expires_in);
  if (message.type === 'interrupt') current.speaker.interrupt();
  if (message.type === 'error') finish(message.detail, true);
  if (message.type === 'ended') finish(...(ENDINGS[message.reason] || ENDINGS.ended));
}

function sendAudio(current, { data }) {
  if (!current.live || current.muted || current.socket.readyState !== WebSocket.OPEN) return;
  current.socket.send(data);
  setLevel('user-ring', loudness(new Int16Array(data), 32768), 0.9);
}

async function begin(credentials) {
  show('Waiting for your microphone…', { state: 'connecting' });
  // Created during the click, because browsers only allow sound after one.
  const context = new AudioContext();
  let stream;
  try {
    stream = await openMicrophone();
    await context.audioWorklet.addModule('/static/capture.js');
    await context.resume();
  } catch (error) {
    stream?.getTracks().forEach((track) => track.stop());
    context.close().catch(() => {});
    throw error;
  }
  const current = { context, stream, speaker: new Speaker(context), live: false, muted: false, timers: [] };
  session = current;
  const capture = new AudioWorkletNode(context, 'capture', { numberOfOutputs: 0 });
  capture.port.onmessage = (event) => sendAudio(current, event);
  new MediaStreamAudioSourceNode(context, { mediaStream: stream }).connect(capture);

  show('Connecting. A sleeping server can take a minute to wake up.');
  current.socket = connect(credentials);
  current.socket.addEventListener('message', (event) => handleMessage(current, event));
  current.socket.addEventListener('close', () => {
    if (session === current) finish(current.live ? 'The connection was lost.' : 'Could not connect to the server. Try again.', true);
  });
}

fetch('/health').then((response) => response.json()).then(({ demo }) => {
  demoOffered = demo;
  $('try-demo').hidden = !demo || Boolean(session);
}).catch(() => {});

$('signin').addEventListener('submit', (event) => {
  event.preventDefault();
  start({ password: $('password').value });
});

$('try-demo').addEventListener('click', () => start({ demo: true }));

async function start(credentials) {
  if (session) return;
  $('start').disabled = $('try-demo').disabled = true;
  try {
    await begin(credentials);
  } catch (error) {
    finish(error.message || 'Could not start the conversation.', true);
  }
}

$('stop').addEventListener('click', () => finish('Conversation ended.'));

$('mute').addEventListener('click', () => {
  if (!session) return;
  session.muted = !session.muted;
  $('mute').setAttribute('aria-pressed', String(session.muted));
  $('mute').textContent = session.muted ? 'Unmute' : 'Mute';
  show(session.muted ? 'You are muted.' : 'Listening', { state: session.muted ? 'muted' : 'live' });
  if (session.muted) setLevel('user-ring', 0, 0);
});
