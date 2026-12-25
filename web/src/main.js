import {
  Invitation,
  Inviter,
  Registerer,
  SessionState,
  UserAgent,
  Web,
} from "sip.js";
import "./style.css";

const host = window.location.hostname;
const tokenKey = "voice-desk-session";
const app = document.querySelector("#app");
const defaultSessionDescriptionHandlerFactory = Web.defaultSessionDescriptionHandlerFactory();
const state = {
  token: sessionStorage.getItem(tokenKey),
  userAgent: null,
  registerer: null,
  session: null,
  recordings: [],
  selectedId: null,
  recordingUrl: null,
  muted: false,
  callStartedAt: null,
  callTimer: null,
  outboundTarget: null,
  shouldHandoff: false,
};

function createSessionDescriptionHandler(session, options) {
  const handler = defaultSessionDescriptionHandlerFactory(session, options);
  if (session.data?.receiveOnlyAudio) {
    const peerConnection = handler.peerConnection;
    if (!peerConnection) throw new Error("WebRTC peer connection is unavailable.");
    peerConnection.addTransceiver("audio", { direction: "recvonly" });
  }
  return handler;
}

app.innerHTML = `
  <div class="shell">
    <aside class="sidebar">
      <a class="brand" href="/" aria-label="Voice Desk home">
        <span class="brand-mark"><span></span><span></span><span></span><span></span></span>
        <span><strong>voice<span>desk</span></strong><small>ASTERISK AI LAB</small></span>
      </a>
      <div class="nav-label">WORKSPACE</div>
      <button class="nav-item active" data-view="dialer"><span class="nav-icon">◉</span>Phone desk</button>
      <button class="nav-item" data-view="recordings"><span class="nav-icon">▤</span>Call recordings<span class="nav-count" id="recording-count">0</span></button>
      <div class="sidebar-bottom">
        <div class="sidebar-note"><span class="secure-dot"></span><span><strong>Private by design</strong><small>Calls stay on your network</small></span></div>
        <button class="logout-button" id="logout-button">Sign out</button>
      </div>
    </aside>

    <main class="main">
      <header class="topbar">
        <div class="breadcrumb">WORKSPACE <span>/</span> <strong id="breadcrumb-current">PHONE DESK</strong></div>
        <div class="topbar-right">
          <span class="system-status"><i></i><span id="system-status-text">Local system</span></span>
          <button class="user-avatar" id="logout-avatar" aria-label="Sign out">A</button>
        </div>
      </header>

      <section class="page-heading">
        <div><p class="eyebrow">ASTERISK AI LAB <span class="heading-line"></span></p><h1 id="page-title">Phone desk</h1><p class="heading-copy" id="page-subtitle">A quiet, secure place to make and review calls.</p></div>
        <div class="sip-badge" id="sip-badge"><span class="sip-light"></span><span id="sip-status">Phone offline</span></div>
      </section>

      <section class="workspace-grid" id="dialer-view">
        <div class="phone-column">
          <article class="card dialer-card">
            <div class="card-heading"><div><span class="section-kicker">YOUR LINE</span><h2>Make a call</h2></div><span class="extension-label">EXT <strong>1003</strong></span></div>
            <form id="phone-form" autocomplete="off">
              <label class="sr-only" for="destination">Number or extension</label>
              <div class="number-display"><div class="number-icon">⌕</div><input id="destination" inputmode="tel" maxlength="20" placeholder="Enter a number or extension" aria-label="Number or extension"><button class="clear-number" type="button" id="clear-number" aria-label="Clear number">×</button></div>
              <div class="quick-dial"><span>QUICK DIAL</span><button type="button" data-dial="2000"><b class="quick-icon ai-icon">✳</b><span>AI assistant<small>2000</small></span><i>↗</i></button><button type="button" data-dial="1999"><b class="quick-icon echo-icon">≈</b><span>Echo test<small>1999</small></span><i>↗</i></button><button type="button" data-dial="1002"><b class="quick-icon agent-icon">02</b><span>Agent line<small>1002</small></span><i>↗</i></button></div>
              <div class="keypad" aria-label="Dial keypad">
                <button type="button" data-key="1">1<small>&nbsp;</small></button><button type="button" data-key="2">2<small>ABC</small></button><button type="button" data-key="3">3<small>DEF</small></button>
                <button type="button" data-key="4">4<small>GHI</small></button><button type="button" data-key="5">5<small>JKL</small></button><button type="button" data-key="6">6<small>MNO</small></button>
                <button type="button" data-key="7">7<small>PQRS</small></button><button type="button" data-key="8">8<small>TUV</small></button><button type="button" data-key="9">9<small>WXYZ</small></button>
                <button type="button" data-key="*">*</button><button type="button" data-key="0">0<small>+</small></button><button type="button" data-key="#">#</button>
              </div>
              <div class="call-actions"><button class="call-button" id="call-button" type="submit"><span>↗</span>Connect phone first</button><button class="hangup-button" id="hangup-button" type="button" aria-label="End call" disabled>×</button></div>
            </form>
            <div class="call-message" id="call-message" role="status" aria-live="polite">Connect your browser phone to enable calling.</div>
            <div class="incoming-call hidden" id="incoming-call"><div><span class="incoming-pulse"></span><strong>Incoming call</strong><small id="incoming-from">Unknown caller</small></div><button id="answer-button">Answer</button><button id="reject-button" class="reject-button">Decline</button></div>
          </article>

          <article class="card connection-card">
            <div class="connection-symbol"><span></span><span></span><span></span></div>
            <div class="connection-copy"><span class="section-kicker">BROWSER PHONE</span><strong id="connection-title">Ready when you are</strong><small id="connection-description">Register a secure WebRTC line to call from this browser.</small></div>
            <div class="connection-actions"><button class="connection-button" id="connect-button">Connect line <span>→</span></button><button class="settings-toggle" id="phone-settings-toggle" aria-label="Phone settings" title="Phone settings">⚙</button></div>
          </article>
          <div class="phone-settings" id="phone-settings">
            <label for="sip-username">SIP extension</label><input id="sip-username" autocomplete="username" value="1003">
            <label for="sip-password">SIP password</label><input id="sip-password" type="password" autocomplete="current-password">
            <small>Calls handed to the AI assistant do not need a microphone.</small>
          </div>
          <div class="call-controls hidden" id="active-call-controls"><span class="active-call-indicator"></span><span id="active-call-label">Call in progress</span><span class="call-duration" id="call-duration">00:00</span><button id="mute-button" class="mute-button">Mute mic</button></div>
        </div>

        <div class="records-column" id="records-column">
          <article class="card recordings-card">
            <div class="card-heading recordings-heading"><div><span class="section-kicker">YOUR CALLS</span><h2>Recordings <span class="heading-count" id="heading-count">0</span></h2></div><button class="refresh-button" id="refresh-button" title="Refresh recordings" aria-label="Refresh recordings">↻</button></div>
            <label class="search-box"><span>⌕</span><input id="recording-search" type="search" placeholder="Search transcripts"><kbd>⌘ K</kbd></label>
            <div class="recording-list" id="recording-list"><div class="empty-state"><span class="empty-wave">〰</span><strong>No calls yet</strong><p>Your completed calls and transcripts will appear here.</p></div></div>
          </article>
          <article class="card transcript-card" id="transcript-card">
            <div class="transcript-empty"><span class="transcript-icon">▤</span><strong>Select a recording</strong><p>Call audio and its transcript will appear here.</p></div>
            <div class="transcript-content hidden" id="transcript-content">
              <div class="transcript-top"><div><span class="section-kicker">CALL DETAILS</span><h2 id="transcript-title">Call recording</h2></div><button class="download-button" id="download-button">↓ <span>Download</span></button></div>
              <div class="recording-meta"><span id="recording-date">—</span><span class="meta-dot">·</span><span id="recording-duration">—</span><span class="language-tag" id="recording-language"></span></div>
              <audio id="recording-audio" controls preload="none"></audio>
              <div class="transcript-divider"><span>TRANSCRIPT</span><span class="transcript-state" id="transcript-state">Waiting</span></div>
              <div class="transcript-text" id="transcript-text">Transcript is being prepared after the call.</div>
            </div>
          </article>
        </div>
      </section>

      <section class="recordings-page hidden" id="recordings-view">
        <div class="records-page-column" id="records-page-column"></div>
      </section>
      <footer class="footer"><span>VOICE DESK <span class="footer-dot">·</span> LOCAL &amp; PRIVATE</span><span>English + हिंदी <span class="footer-dot">·</span> CPU powered</span></footer>
    </main>
  </div>
  <audio id="remote-audio" autoplay playsinline></audio>
  <div class="modal-backdrop" id="login-modal">
    <form class="login-card" id="login-form">
      <div class="login-mark"><span class="brand-mark"><span></span><span></span><span></span><span></span></span></div>
      <span class="section-kicker">ASTERISK AI LAB</span><h1>Welcome to Voice Desk</h1><p>Sign in to access your private call recordings and transcripts.</p>
      <label for="dashboard-username">Username</label><input id="dashboard-username" name="username" autocomplete="username" value="admin" required>
      <label for="dashboard-password">Password</label><input id="dashboard-password" name="password" type="password" autocomplete="current-password" required>
      <button class="login-button" type="submit">Sign in <span>→</span></button>
      <div class="login-error" id="login-error" role="alert"></div>
      <small>Your call data is stored locally on this Asterisk server.</small>
    </form>
  </div>
  <div class="toast" id="toast" role="status" aria-live="polite"></div>
`;

const $ = (selector) => document.querySelector(selector);
const destination = $("#destination");
const remoteAudio = $("#remote-audio");

function setMessage(message, error = false) {
  $("#call-message").textContent = message;
  $("#call-message").classList.toggle("error-text", error);
}

function callErrorMessage(error, fallback) {
  if (
    error?.name === "NotFoundError" ||
    error?.name === "DevicesNotFoundError" ||
    /requested device not found/i.test(error?.message || "")
  ) {
    return "No microphone is available to this browser. Connect or enable one, allow microphone access for this site, then retry.";
  }
  if (error?.name === "NotAllowedError" || error?.name === "PermissionDeniedError") {
    return "Microphone access is blocked. Allow it for this HTTPS site, then retry.";
  }
  return error?.message || fallback;
}

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("visible");
  window.setTimeout(() => element.classList.remove("visible"), 3000);
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && state.token) {
    clearSession();
    throw new Error("Your sign-in expired. Please sign in again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${response.status})`);
  }
  if (response.status === 204) return null;
  return response;
}

function showLogin() {
  $("#login-modal").classList.remove("hidden");
  $("#dashboard-password").focus();
}

function clearSession() {
  void disconnectPhone();
  state.token = null;
  sessionStorage.removeItem(tokenKey);
  sessionStorage.removeItem("sip-password");
  state.recordings = [];
  state.selectedId = null;
  if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
  state.recordingUrl = null;
  $("#recording-audio").removeAttribute("src");
  renderRecordings();
  showEmptyTranscript();
  showLogin();
}

async function signIn(event) {
  event.preventDefault();
  const error = $("#login-error");
  error.textContent = "";
  const button = event.currentTarget.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("#dashboard-username").value,
        password: $("#dashboard-password").value,
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Unable to sign in");
    state.token = result.token;
    sessionStorage.setItem(tokenKey, state.token);
    $("#login-modal").classList.add("hidden");
    await loadRecordings();
  } catch (reason) {
    error.textContent = reason.message;
  } finally {
    button.disabled = false;
  }
}

function setSipStatus(message, connected = false) {
  $("#sip-status").textContent = message;
  $("#sip-badge").classList.toggle("registered", connected);
  $("#system-status-text").textContent = connected ? "System ready" : "Local system";
  $("#call-button").disabled = !connected && !state.session;
  $("#call-button").innerHTML = connected ? "<span>↗</span> Start call" : "<span>↗</span> Connect phone first";
  $("#connection-title").textContent = connected ? "Browser phone connected" : "Ready when you are";
  $("#connection-description").textContent = connected
    ? `Registered as ${$("#sip-username").value || "1003"} · secure WebRTC`
    : "Register a secure WebRTC line to call from this browser.";
  $("#connect-button").textContent = connected ? "Disconnect line" : "Connect line →";
  $("#connect-button").classList.toggle("disconnect-button", connected);
}

async function disconnectPhone() {
  if (state.session) await hangupCall();
  const userAgent = state.userAgent;
  const registerer = state.registerer;
  state.userAgent = null;
  state.registerer = null;
  if (registerer) {
    try {
      await registerer.unregister();
    } catch (error) {
      console.warn("Phone unregistration:", error);
    }
  }
  if (userAgent) {
    try {
      await userAgent.stop();
    } catch (error) {
      console.warn("Phone disconnect:", error);
    }
  }
  setSipStatus("Phone offline");
}

function addSessionListeners(session) {
  session.stateChange.addListener((newState) => {
    if (newState === SessionState.Established) {
      $("#incoming-call").classList.add("hidden");
      $("#active-call-controls").classList.remove("hidden");
      $("#active-call-label").textContent = `Connected · ${state.outboundTarget || "incoming call"}`;
      state.callStartedAt = Date.now();
      clearInterval(state.callTimer);
      state.callTimer = window.setInterval(updateDuration, 1000);
      updateDuration();
      attachRemoteAudio(session);
      $("#hangup-button").disabled = false;
      if (session instanceof Inviter && state.shouldHandoff) {
        void handoffToBot(session);
      } else {
        setMessage("Connected. Your call is being recorded.", false);
      }
    } else if (newState === SessionState.Terminated) {
      resetCall();
      loadRecordings();
      setMessage("Call ended. The recording and transcript will appear shortly.");
    }
  });
}

function updateDuration() {
  if (!state.callStartedAt) return;
  const seconds = Math.floor((Date.now() - state.callStartedAt) / 1000);
  $("#call-duration").textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function attachRemoteAudio(session) {
  const peerConnection = session.sessionDescriptionHandler?.peerConnection;
  if (!peerConnection) return;
  const tracks = peerConnection.getReceivers().map((receiver) => receiver.track).filter(Boolean);
  remoteAudio.srcObject = new MediaStream(tracks);
  remoteAudio.play().catch(() => toast("Tap the page to enable call audio."));
}

function resetCall() {
  clearInterval(state.callTimer);
  state.callTimer = null;
  state.callStartedAt = null;
  state.session = null;
  state.outboundTarget = null;
  state.shouldHandoff = false;
  state.muted = false;
  $("#active-call-controls").classList.add("hidden");
  $("#incoming-call").classList.add("hidden");
  $("#hangup-button").disabled = true;
  $("#mute-button").textContent = "Mute mic";
  remoteAudio.srcObject = null;
  const connected = Boolean(state.registerer);
  setSipStatus(connected ? `Line ${$("#sip-username").value} ready` : "Phone offline", connected);
}

function receiveCall(invitation) {
  if (state.session) {
    invitation.reject();
    return;
  }
  state.session = invitation;
  addSessionListeners(invitation);
  const from = invitation.remoteIdentity?.uri?.user || "Unknown caller";
  $("#incoming-from").textContent = `Extension ${from}`;
  $("#incoming-call").classList.remove("hidden");
  $("#hangup-button").disabled = false;
  setMessage(`Incoming call from ${from}.`);
}

async function connectPhone() {
  if (state.userAgent) {
    await disconnectPhone();
    setMessage("Browser phone disconnected.");
    return;
  }

  const username = $("#sip-username").value.trim();
  const password = $("#sip-password").value;
  if (!username || !password) {
    $("#phone-settings").classList.add("settings-open");
    $("#sip-password").focus();
    setMessage("Enter the SIP username and password to connect.", true);
    return;
  }

  const uri = UserAgent.makeURI(`sip:${username}@${host}`);
  if (!uri) {
    setMessage("Invalid SIP username or host.", true);
    return;
  }

  setSipStatus("Connecting…");
  setMessage("Opening a secure SIP connection and registering your line.");
  try {
    const userAgent = new UserAgent({
      uri,
      transportOptions: { server: `wss://${host}:8089/ws` },
      authorizationUsername: username,
      authorizationPassword: password,
      delegate: { onInvite: receiveCall },
      sessionDescriptionHandlerFactory: createSessionDescriptionHandler,
    });
    state.userAgent = userAgent;
    await userAgent.start();
    state.registerer = new Registerer(userAgent);
    await state.registerer.register();
    setSipStatus(`Line ${username} ready`, true);
    setMessage(`Connected as ${username}. Choose a quick dial or enter an extension.`);
    $("#phone-settings").classList.remove("settings-open");
  } catch (error) {
    await disconnectPhone();
    state.userAgent = null;
    state.registerer = null;
    setSipStatus("Phone offline");
    setMessage(error.message || "Could not connect to the phone server.", true);
    toast("Phone registration failed. Check the SIP settings and certificate.");
  }
}

async function placeCall(event) {
  event?.preventDefault();
  const number = destination.value.replace(/[^0-9*#]/g, "");
  if (!number) {
    setMessage("Enter an extension to call.", true);
    destination.focus();
    return;
  }
  if (!state.userAgent || !state.registerer) {
    setMessage("Connect the browser phone before placing a call.", true);
    $("#phone-settings").classList.add("settings-open");
    $("#sip-password").focus();
    return;
  }
  const target = UserAgent.makeURI(`sip:${number}@${host}`);
  if (!target) {
    setMessage("That extension is not valid.", true);
    return;
  }

  try {
    const requiresMicrophone = number === "1999" || number === "2000";
    const session = new Inviter(state.userAgent, target, {
      sessionDescriptionHandlerOptions: {
        constraints: { audio: requiresMicrophone, video: false },
      },
    });
    session.data = { receiveOnlyAudio: !requiresMicrophone };
    state.session = session;
    state.outboundTarget = number;
    state.shouldHandoff = number !== "1999" && number !== "2000";
    addSessionListeners(session);
    $("#hangup-button").disabled = false;
    setMessage(`Calling extension ${number}…`);
    await session.invite();
  } catch (error) {
    resetCall();
    setMessage(callErrorMessage(error, "Could not start the call."), true);
  }
}

async function handoffToBot(session) {
  const target = UserAgent.makeURI(`sip:2000@${host}`);
  if (!target) {
    state.shouldHandoff = false;
    setMessage("The call connected, but the AI assistant address is invalid.", true);
    return;
  }

  setMessage("Call connected. Handing it over to the AI assistant…");
  try {
    await new Promise((resolve, reject) => {
      session.refer(target, {
        requestDelegate: {
          onAccept: resolve,
          onRedirect: (response) => reject(
            new Error(`PBX redirected the transfer request (${response.message.statusCode})`),
          ),
          onReject: (response) => reject(
            new Error(`PBX rejected the transfer request (${response.message.statusCode})`),
          ),
        },
        onNotify: (notification) => {
          void notification.accept();
        },
      }).catch(reject);
    });
    setMessage("AI handoff accepted by the PBX. The assistant is taking over the call.");
  } catch (error) {
    state.shouldHandoff = false;
    setMessage(
      `Call connected, but handoff to the AI assistant failed: ${error.message || "transfer rejected"}`,
      true,
    );
    toast("AI handoff failed; the connected call remains with you.");
  }
}

async function answerCall() {
  if (!(state.session instanceof Invitation)) return;
  try {
    await state.session.accept({
      sessionDescriptionHandlerOptions: { constraints: { audio: true, video: false } },
    });
  } catch (error) {
    setMessage(callErrorMessage(error, "Could not answer the call."), true);
  }
}

async function hangupCall() {
  if (!state.session) return;
  try {
    if (state.session.state === SessionState.Established) {
      await state.session.bye();
    } else if (state.session instanceof Invitation) {
      await state.session.reject();
    } else {
      await state.session.cancel();
    }
  } catch (error) {
    console.warn("Could not end call cleanly:", error);
    resetCall();
  }
}

function toggleMute() {
  const peerConnection = state.session?.sessionDescriptionHandler?.peerConnection;
  if (!peerConnection) return;
  state.muted = !state.muted;
  for (const sender of peerConnection.getSenders()) {
    if (sender.track?.kind === "audio") sender.track.enabled = !state.muted;
  }
  $("#mute-button").textContent = state.muted ? "Unmute mic" : "Mute mic";
  $("#mute-button").classList.toggle("muted", state.muted);
}

function formatDate(timestamp) {
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(timestamp * 1000));
}

function formatDuration(seconds) {
  if (!seconds) return "—";
  const minutes = Math.floor(seconds / 60);
  const remaining = Math.floor(seconds % 60);
  return minutes ? `${minutes}m ${String(remaining).padStart(2, "0")}s` : `${remaining}s`;
}

function renderRecordings() {
  const list = $("#recording-list");
  const search = $("#recording-search").value.trim().toLowerCase();
  const filtered = state.recordings.filter((recording) =>
    `${recording.transcript || ""} ${recording.language || ""} ${formatDate(recording.recorded_at)}`
      .toLowerCase()
      .includes(search),
  );
  $("#recording-count").textContent = String(state.recordings.length);
  $("#heading-count").textContent = String(state.recordings.length);
  list.replaceChildren();

  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.innerHTML = state.recordings.length
      ? "<span class=\"empty-wave\">⌕</span><strong>No matching calls</strong><p>Try another search term.</p>"
      : "<span class=\"empty-wave\">〰</span><strong>No calls yet</strong><p>Your completed calls and transcripts will appear here.</p>";
    list.append(empty);
    return;
  }

  for (const recording of filtered) {
    const button = document.createElement("button");
    button.className = `recording-row${recording.id === state.selectedId ? " selected" : ""}`;
    button.type = "button";
    const initial = document.createElement("span");
    initial.className = "recording-symbol";
    initial.textContent = "◖";
    const details = document.createElement("span");
    details.className = "recording-row-details";
    const title = document.createElement("strong");
    title.textContent = recording.transcript_state === "recording" ? "Call in progress" : "Voice call";
    const summary = document.createElement("small");
    summary.textContent = recording.transcript
      ? recording.transcript.slice(0, 70)
      : recording.transcript_state === "ready"
        ? "No speech detected"
        : recording.transcript_state === "failed"
          ? "Transcription failed"
          : "Transcript is processing…";
    const meta = document.createElement("span");
    meta.className = "recording-row-meta";
    meta.textContent = `${formatDate(recording.recorded_at)} · ${formatDuration(recording.duration_seconds)}`;
    details.append(title, summary, meta);
    const arrow = document.createElement("span");
    arrow.className = "recording-arrow";
    arrow.textContent = "›";
    button.append(initial, details, arrow);
    button.addEventListener("click", () => selectRecording(recording.id));
    list.append(button);
  }
}

async function loadRecordings() {
  if (!state.token) return;
  try {
    const response = await api("/api/recordings");
    const result = await response.json();
    state.recordings = result.recordings;
    renderRecordings();
    if (state.selectedId && state.recordings.some((item) => item.id === state.selectedId)) {
      renderSelectedRecording(false);
    } else if (state.selectedId) {
      state.selectedId = null;
      showEmptyTranscript();
    }
  } catch (error) {
    if (state.token) toast(error.message);
  }
}

function showEmptyTranscript() {
  $(".transcript-empty").classList.remove("hidden");
  $("#transcript-content").classList.add("hidden");
}

async function selectRecording(id) {
  state.selectedId = id;
  renderRecordings();
  await renderSelectedRecording();
}

async function renderSelectedRecording(loadAudio = true) {
  const recording = state.recordings.find((item) => item.id === state.selectedId);
  if (!recording) return;
  $(".transcript-empty").classList.add("hidden");
  $("#transcript-content").classList.remove("hidden");
  $("#transcript-title").textContent = "Voice call";
  $("#recording-date").textContent = formatDate(recording.recorded_at);
  $("#recording-duration").textContent = formatDuration(recording.duration_seconds);
  $("#recording-language").textContent = recording.language
    ? recording.language.toUpperCase()
    : "";
  $("#transcript-state").textContent = recording.transcript_state === "ready"
    ? "Ready"
    : recording.transcript_state === "failed"
      ? "Unavailable"
      : "Processing";
  $("#transcript-text").textContent = recording.transcript ||
    (recording.transcript_state === "ready"
      ? "No speech was detected in this call."
      : recording.transcript_state === "failed"
        ? recording.error || "This recording could not be transcribed."
        : "Transcript is being prepared after the call.");

  if (!loadAudio) return;

  try {
    const response = await api(`/api/recordings/${encodeURIComponent(recording.id)}/audio`);
    const blob = await response.blob();
    if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
    state.recordingUrl = URL.createObjectURL(blob);
    $("#recording-audio").src = state.recordingUrl;
    $("#download-button").onclick = () => {
      const anchor = document.createElement("a");
      anchor.href = state.recordingUrl;
      anchor.download = `call-${recording.id}.wav`;
      anchor.click();
    };
  } catch (error) {
    if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
    state.recordingUrl = null;
    $("#recording-audio").removeAttribute("src");
    if (state.token) toast(error.message);
  }
}

function switchView(view) {
  const isRecordings = view === "recordings";
  $("#dialer-view").classList.toggle("hidden", isRecordings);
  $("#recordings-view").classList.toggle("hidden", !isRecordings);
  $("#breadcrumb-current").textContent = isRecordings ? "CALL RECORDINGS" : "PHONE DESK";
  $("#page-title").textContent = isRecordings ? "Call recordings" : "Phone desk";
  $("#page-subtitle").textContent = isRecordings
    ? "Listen back and review your call transcripts."
    : "A quiet, secure place to make and review calls.";
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.classList.toggle("active", item.dataset.view === view);
  });
  if (isRecordings) $("#records-page-column").append($("#records-column"));
  else $(".phone-column").parentElement.append($("#records-column"));
}

$("#login-form").addEventListener("submit", signIn);
$("#phone-form").addEventListener("submit", placeCall);
$("#connect-button").addEventListener("click", connectPhone);
$("#hangup-button").addEventListener("click", hangupCall);
$("#answer-button").addEventListener("click", answerCall);
$("#reject-button").addEventListener("click", hangupCall);
$("#mute-button").addEventListener("click", toggleMute);
$("#clear-number").addEventListener("click", () => {
  destination.value = "";
  destination.focus();
});
$("#recording-search").addEventListener("input", renderRecordings);
$("#refresh-button").addEventListener("click", loadRecordings);
$("#logout-button").addEventListener("click", async () => {
  try {
    if (state.token) await api("/api/logout", { method: "POST" });
  } catch (error) {
    console.warn(error);
  }
  clearSession();
});
$("#logout-avatar").addEventListener("click", () => $("#logout-button").click());
document.querySelectorAll("[data-key]").forEach((button) => {
  button.addEventListener("click", () => {
    destination.value += button.dataset.key;
    destination.focus();
  });
});
document.querySelectorAll("[data-dial]").forEach((button) => {
  button.addEventListener("click", () => {
    destination.value = button.dataset.dial;
    placeCall();
  });
});
document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => switchView(button.dataset.view));
});
$("#sip-username").value = sessionStorage.getItem("sip-username") || "1003";
$("#sip-username").addEventListener("change", (event) => {
  sessionStorage.setItem("sip-username", event.currentTarget.value);
});
$("#sip-password").value = sessionStorage.getItem("sip-password") || "";
$("#sip-password").addEventListener("change", (event) => {
  sessionStorage.setItem("sip-password", event.currentTarget.value);
});
$("#phone-settings-toggle").addEventListener("click", () => {
  $("#phone-settings").classList.toggle("settings-open");
});
document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    $("#recording-search").focus();
  }
  if (event.key === "Escape") $("#phone-settings").classList.remove("settings-open");
});

setSipStatus("Phone offline");
if (state.token) {
  $("#login-modal").classList.add("hidden");
  loadRecordings();
} else {
  showLogin();
}
window.setInterval(loadRecordings, 8000);
