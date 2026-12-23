const $ = (id) => document.getElementById(id);
const KEEP_AWAKE_MS = 4 * 60 * 1000;
const AGENT_JOIN_MS = 45 * 1000;

let password = '';
let session = null; // { call, room, endsAt, microphone, timers }

function show(text, { error = false, state } = {}) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
  if (state) $('stage').dataset.state = state;
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: { 'Content-Type': 'application/json', 'X-App-Password': password },
    });
  } catch {
    throw new Error('Could not reach the server. Check your connection and try again.');
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `The request failed (${response.status}).`);
  }
  return data;
}

async function openMicrophone() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('This browser cannot use a microphone here.');
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    return stream.getAudioTracks()[0];
  } catch (error) {
    if (error.name === 'NotAllowedError') throw new Error('Microphone access is blocked. Allow it in the browser and try again.');
    throw new Error('No working microphone was found.');
  }
}

function setLevel(id, level, strength) {
  $(id).style.transform = `scale(${1 + Math.min(level, 1) * strength})`;
}

function tick() {
  const left = Math.max(0, Math.round((session.endsAt - Date.now()) / 1000));
  $('timer').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left`;
}

function playAgent({ participant, track }) {
  if (participant?.local || track.kind !== 'audio') return;
  $('agent-audio').srcObject = new MediaStream([track]);
  $('agent-audio').play().catch(() => show('Click anywhere to hear the agent.'));
  document.addEventListener('click', () => $('agent-audio').play().catch(() => {}), { once: true });
}

function agentJoined({ participant }) {
  if (participant.local || !session) return;
  clearTimeout(session.timers.join);
  show('Connected. Say hello.', { state: 'live' });
}

/** The agent left on its own. Ask the server why, then clean up. */
async function agentGone(fallback) {
  const current = session;
  if (!current) return;
  let failed = false;
  try {
    failed = (await api(`/api/session/${encodeURIComponent(current.room)}`)).status === 'failed';
  } catch { /* The fallback text is good enough. */ }
  if (session !== current) return;
  await finish(failed ? 'The agent stopped. The Gemini key may be wrong or its free quota used up.' : fallback, failed);
}

async function finish(message, error = false) {
  const current = session;
  session = null;
  if (current) {
    clearTimeout(current.timers.join);
    clearInterval(current.timers.clock);
    clearInterval(current.timers.awake);
    current.microphone.stop();
    try {
      await current.call?.leave();
      await current.call?.destroy();
    } catch { /* Already closed. */ }
    if (current.room) {
      api(`/api/session/${encodeURIComponent(current.room)}/end`, { method: 'POST', keepalive: true }).catch(() => {});
    }
  }
  $('agent-audio').srcObject = null;
  setLevel('agent-ring', 0, 0);
  setLevel('user-ring', 0, 0);
  $('signin').hidden = false;
  $('start').disabled = false;
  $('controls').hidden = $('timer').hidden = true;
  $('mute').setAttribute('aria-pressed', 'false');
  $('mute').textContent = 'Mute';
  show(message, { error, state: 'idle' });
}

async function begin() {
  show('Waiting for your microphone…', { state: 'connecting' });
  const current = { microphone: await openMicrophone(), timers: {} };
  session = current;
  show('Preparing a private room. A sleeping server can take a minute to wake up.');
  const data = await api('/api/session', { method: 'POST', body: JSON.stringify({ display_name: 'Guest' }) });
  current.room = data.room_name;
  current.endsAt = Date.now() + data.expires_in * 1000;

  if (!window.Daily) throw new Error('The voice library did not load. Reload the page and try again.');
  const call = window.Daily.createCallObject({
    audioSource: current.microphone, videoSource: false, dailyConfig: { avoidEval: true },
  });
  current.call = call;
  call.on('participant-joined', agentJoined);
  call.on('track-started', playAgent);
  call.on('participant-left', () => agentGone('The conversation ended.'));
  call.on('left-meeting', () => agentGone('The conversation ended.'));
  call.on('error', () => agentGone('The voice connection was lost.'));
  call.on('local-audio-level', ({ audioLevel }) => setLevel('user-ring', audioLevel, 0.9));
  call.on('remote-participants-audio-level', ({ participantsAudioLevel }) => {
    setLevel('agent-ring', Math.max(0, ...Object.values(participantsAudioLevel)), 0.55);
  });
  await call.join({ url: data.room_url, token: data.token });
  if (session !== current) return;

  $('signin').hidden = true;
  $('controls').hidden = $('timer').hidden = false;
  $('stop').focus();
  current.timers.clock = setInterval(tick, 1000);
  // A free server falls asleep without web traffic, which would end the call.
  current.timers.awake = setInterval(() => fetch('/health').catch(() => {}), KEEP_AWAKE_MS);
  tick();
  const agent = Object.values(call.participants()).find((participant) => !participant.local);
  if (agent) {
    agentJoined({ participant: agent });
  } else {
    show('Waiting for the agent…');
    current.timers.join = setTimeout(() => agentGone('The agent did not join. Try again.'), AGENT_JOIN_MS);
  }
  call.startLocalAudioLevelObserver(100).catch(() => {});
  call.startRemoteParticipantsAudioLevelObserver(100).catch(() => {});
}

$('signin').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (session) return;
  password = $('password').value;
  $('start').disabled = true;
  try {
    await begin();
  } catch (error) {
    await finish(error.message || 'Could not start the conversation.', true);
  }
});

$('stop').addEventListener('click', () => finish('Conversation ended.'));

$('mute').addEventListener('click', () => {
  if (!session?.call) return;
  const muted = $('mute').getAttribute('aria-pressed') !== 'true';
  session.call.setLocalAudio(!muted);
  $('mute').setAttribute('aria-pressed', String(muted));
  $('mute').textContent = muted ? 'Unmute' : 'Mute';
  show(muted ? 'You are muted.' : 'Listening', { state: muted ? 'muted' : 'live' });
  if (muted) setLevel('user-ring', 0, 0);
});

// Closing the tab ends the session right away instead of waiting for the time limit.
window.addEventListener('pagehide', () => {
  if (session?.room) {
    api(`/api/session/${encodeURIComponent(session.room)}/end`, { method: 'POST', keepalive: true }).catch(() => {});
  }
});
