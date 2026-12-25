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
  modelSettings: null,
  openrouterModelsLoaded: false,
  callContextId: null,
  aiCallId: null,
  aiCallFinishedAt: 0,
  aiCallSessionActive: false,
  aiCallCompleted: false,
  liveAIDebugLoading: false,
  liveAIDebugSignature: "",
  defaultCallContext: "",
  defaultCallContextLoaded: false,
  callContextEdited: false,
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
      <button class="nav-item" data-view="models"><span class="nav-icon">⚙</span>AI models</button>
      <div class="sidebar-bottom">
        <div class="sidebar-note"><span class="secure-dot"></span><span><strong>Local-first</strong><small>AI provider may be external</small></span></div>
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
              <div class="ai-call-context">
                <label for="ai-call-context">Context for the AI (optional)</label>
                <textarea id="ai-call-context" maxlength="4000" rows="3" placeholder="Add brief instructions or customer context for this call"></textarea>
                <small>Used only for this call. If OpenRouter is selected, this context is sent to that provider.</small>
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
          <article class="card ai-live-card">
            <div class="card-heading"><div><span class="section-kicker">LIVE DEBUG</span><h2>AI model interaction</h2></div><span class="transcript-state" id="live-ai-status">Waiting for an AI call</span></div>
            <div class="ai-turn-list" id="live-ai-turns"><p class="ai-log-empty">Prompts and replies will appear here during AI calls.</p></div>
          </article>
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
              <div class="ai-debug-section">
                <div class="transcript-divider"><span>AI PROMPTS &amp; RESPONSES</span><span class="transcript-state" id="ai-log-status">Not loaded</span></div>
                <div class="ai-turn-list" id="ai-turn-list"></div>
              </div>
            </div>
          </article>
        </div>
      </section>

      <section class="recordings-page hidden" id="recordings-view">
        <div class="records-page-column" id="records-page-column"></div>
      </section>
      <section class="models-page hidden" id="models-view">
        <div class="models-intro">
          <span class="section-kicker">LOCAL + FREE-TIER PROVIDERS</span>
          <p>Choose the language, transcription, and voice models used by the phone assistant.</p>
          <small>OpenRouter sends caller transcripts to its service. Free model availability and terms can change.</small>
        </div>
        <form id="model-settings-form" class="models-grid">
          <article class="card model-card">
            <div class="card-heading"><div><span class="section-kicker">LANGUAGE MODEL</span><h2>Assistant brain</h2></div></div>
            <label for="llm-provider">Provider</label>
            <select id="llm-provider">
              <option value="ollama">Local Ollama (CPU)</option>
              <option value="openrouter">OpenRouter (free models)</option>
            </select>
            <div id="ollama-model-section">
              <label for="ollama-model">Installed local model</label>
              <select id="ollama-model"></select>
              <div class="model-download-row">
                <input id="ollama-pull-name" autocomplete="off" placeholder="Model name, e.g. qwen3:0.6b">
                <button type="button" class="secondary-button" id="ollama-pull-button">Download</button>
              </div>
            </div>
            <div id="openrouter-model-section" class="hidden">
              <label for="openrouter-key">OpenRouter API key</label>
              <input id="openrouter-key" type="password" autocomplete="new-password" placeholder="Paste key to add or replace">
              <small id="openrouter-key-status" class="model-help">The key is encrypted and stored locally.</small>
              <label class="model-checkbox"><input id="openrouter-clear-key" type="checkbox"> Remove saved key</label>
              <label for="openrouter-model">Free model</label>
              <select id="openrouter-model"></select>
              <button type="button" class="text-button" id="openrouter-refresh">Refresh free models</button>
            </div>
            <div class="model-job" id="ollama-job-status" role="status"></div>
          </article>

          <article class="card model-card">
            <div class="card-heading"><div><span class="section-kicker">SPEECH RECOGNITION</span><h2>Whisper · CPU</h2></div></div>
            <label for="whisper-model">Transcription model</label>
            <select id="whisper-model"></select>
            <p class="model-help">Larger models can improve recognition but use more memory and CPU.</p>
            <button type="button" class="secondary-button" id="whisper-download-button">Download selected model</button>
            <div class="model-job" id="whisper-job-status" role="status"></div>
          </article>

          <article class="card model-card">
            <div class="card-heading"><div><span class="section-kicker">RESPONSE LANGUAGES</span><h2>Assistant languages</h2></div></div>
            <label class="model-checkbox"><input id="language-en-enabled" type="checkbox" checked> English</label>
            <label class="model-checkbox"><input id="language-hi-enabled" type="checkbox" checked> Hindi</label>
            <p class="model-help">Caller speech is still transcribed. With one language enabled, the assistant replies only in that language. Keep at least one enabled.</p>
          </article>

          <article class="card model-card">
            <div class="card-heading"><div><span class="section-kicker">SPEECH OUTPUT</span><h2>Piper voices · CPU</h2></div></div>
            <label for="voice-en">English voice</label>
            <div class="voice-row"><select id="voice-en"></select><button type="button" class="secondary-button" data-download-voice="en">Download</button></div>
            <label for="voice-hi">Hindi voice</label>
            <div class="voice-row"><select id="voice-hi"></select><button type="button" class="secondary-button" data-download-voice="hi">Download</button></div>
            <div class="model-job" id="voice-job-status" role="status"></div>
          </article>

          <article class="card model-card default-context-card">
            <div class="card-heading"><div><span class="section-kicker">CALL CONTEXT</span><h2>Default AI context</h2></div></div>
            <label for="default-ai-context">Optional context for new calls</label>
            <textarea id="default-ai-context" maxlength="4000" rows="4"></textarea>
            <p class="model-help">This pre-fills the phone desk context field. You can edit it for one call without changing this default.</p>
            <div class="default-context-actions">
              <button type="button" class="secondary-button" id="save-default-context">Save default context</button>
              <span id="default-context-status" role="status"></span>
            </div>
          </article>

          <div class="model-save-row">
            <button type="submit" class="save-model-button">Save model settings</button>
            <span id="model-save-status" role="status"></span>
          </div>
        </form>
      </section>
      <footer class="footer"><span>VOICE DESK <span class="footer-dot">·</span> LOCAL-FIRST AI</span><span>English + हिंदी <span class="footer-dot">·</span> CPU powered</span></footer>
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
  state.aiCallId = null;
  state.aiCallFinishedAt = 0;
  state.aiCallSessionActive = false;
  state.aiCallCompleted = false;
  state.liveAIDebugLoading = false;
  state.liveAIDebugSignature = "";
  sessionStorage.removeItem(tokenKey);
  sessionStorage.removeItem("sip-password");
  state.defaultCallContext = "";
  state.defaultCallContextLoaded = false;
  state.callContextEdited = false;
  $("#ai-call-context").value = "";
  $("#default-ai-context").value = "";
  state.recordings = [];
  state.selectedId = null;
  if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
  state.recordingUrl = null;
  $("#recording-audio").removeAttribute("src");
  $("#live-ai-status").textContent = "Waiting for an AI call";
  $("#live-ai-turns").replaceChildren();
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
    await Promise.all([loadDefaultCallContext(), loadRecordings()]);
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
      const hadCallContext = Boolean(state.callContextId);
      if (state.aiCallId) state.aiCallFinishedAt = Date.now();
      resetCall();
      if (hadCallContext) {
        $("#ai-call-context").value = state.defaultCallContext;
        state.callContextEdited = false;
      }
      void loadLiveAIDebug(true);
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
  state.callContextId = null;
  state.muted = false;
  $("#ai-call-context").disabled = false;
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
    if (!state.defaultCallContextLoaded) await loadDefaultCallContext();
    const requiresMicrophone = number === "1999" || number === "2000";
    const prompt = number === "1999" ? "" : $("#ai-call-context").value.trim();
    const aiCallId = number === "1999" ? null : crypto.randomUUID();
    const callContextId = prompt ? aiCallId : null;
    state.aiCallId = aiCallId;
    state.callContextId = callContextId;
    state.aiCallFinishedAt = 0;
    state.aiCallSessionActive = false;
    state.aiCallCompleted = false;
    state.liveAIDebugSignature = "";
    $("#live-ai-turns").replaceChildren();
    $("#live-ai-status").textContent = aiCallId ? "Waiting for AI to connect" : "Not an AI call";
    if (callContextId && prompt) {
      await api("/api/call-context", {
        method: "POST",
        body: JSON.stringify({ context_id: callContextId, prompt }),
      });
    }
    const session = new Inviter(state.userAgent, target, {
      extraHeaders: aiCallId ? [`X-AI-Context-ID: ${aiCallId}`] : [],
      sessionDescriptionHandlerOptions: {
        constraints: { audio: requiresMicrophone, video: false },
      },
    });
    session.data = { receiveOnlyAudio: !requiresMicrophone };
    state.session = session;
    state.outboundTarget = number;
    state.shouldHandoff = number !== "1999" && number !== "2000";
    $("#ai-call-context").disabled = Boolean(callContextId);
    addSessionListeners(session);
    $("#hangup-button").disabled = false;
    setMessage(callContextId
      ? `Calling extension ${number} with AI context…`
      : `Calling extension ${number}…`);
    if (aiCallId) void loadLiveAIDebug(true);
    await session.invite();
  } catch (error) {
    if (state.aiCallId) state.aiCallFinishedAt = Date.now();
    resetCall();
    void loadLiveAIDebug(true);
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

function fillModelSelect(selector, entries, selected, labelForEntry) {
  const select = $(selector);
  const currentValue = select.value;
  select.replaceChildren(...entries.map((entry) => {
    const option = document.createElement("option");
    option.value = entry.value;
    option.textContent = labelForEntry(entry);
    return option;
  }));
  select.value = entries.some((entry) => entry.value === currentValue)
    ? currentValue
    : selected;
}

function renderModelJob(selector, job) {
  const element = $(selector);
  element.textContent = job?.message || "";
  element.classList.toggle("job-error", job?.status === "failed");
  element.classList.toggle("job-running", job?.status === "running");
}

async function loadDefaultCallContext() {
  if (!state.token || state.defaultCallContextLoaded) return;
  try {
    const response = await api("/api/call-context/default");
    const result = await response.json();
    state.defaultCallContext = result.default_context;
    state.defaultCallContextLoaded = true;
    $("#default-ai-context").value = state.defaultCallContext;
    if (!state.callContextEdited) $("#ai-call-context").value = state.defaultCallContext;
  } catch (error) {
    $("#default-context-status").textContent = error.message;
  }
}

function setModelProviderView() {
  const useOpenRouter = $("#llm-provider").value === "openrouter";
  $("#ollama-model-section").classList.toggle("hidden", useOpenRouter);
  $("#openrouter-model-section").classList.toggle("hidden", !useOpenRouter);
  if (useOpenRouter && !state.openrouterModelsLoaded) loadOpenRouterModels();
}

async function loadModelSettings() {
  if (!state.token) return;
  try {
    const response = await api("/api/models/settings");
    const data = await response.json();
    const initializing = !state.modelSettings;
    const settings = data.settings;
    const ollamaModels = data.ollama_models.map((model) => ({
      value: model.name,
      label: `${model.name} · ${(model.size / (1024 ** 3)).toFixed(1)} GB`,
    }));
    fillModelSelect(
      "#ollama-model",
      ollamaModels,
      initializing ? settings.ollama_model : $("#ollama-model").value,
      (model) => model.label,
    );
    fillModelSelect(
      "#whisper-model",
      data.whisper_models.map((model) => ({
        value: model.name,
        label: `${model.name}${model.installed ? " · downloaded" : " · download required"}`,
      })),
      initializing ? settings.whisper_model : $("#whisper-model").value,
      (model) => model.label,
    );
    for (const language of ["en", "hi"]) {
      fillModelSelect(
        `#voice-${language}`,
        data.voices[language].map((voice) => ({
          value: voice.id,
          label: `${voice.id}${voice.installed ? " · downloaded" : " · download required"}`,
        })),
        initializing ? settings[`voice_${language}`] : $(`#voice-${language}`).value,
        (voice) => voice.label,
      );
    }
    if (initializing) {
      $("#llm-provider").value = settings.llm_provider;
      $("#language-en-enabled").checked = settings.language_en_enabled;
      $("#language-hi-enabled").checked = settings.language_hi_enabled;
      state.modelSettings = settings;
    } else {
      state.modelSettings = settings;
    }
    $("#openrouter-key-status").textContent = settings.openrouter_api_key_configured
      ? "An API key is saved encrypted on this server. Leave blank to keep it."
      : "No API key saved. Add your OpenRouter key to use this provider.";
    renderModelJob("#ollama-job-status", data.jobs[`ollama:${$("#ollama-pull-name").value}`]);
    renderModelJob("#whisper-job-status", data.jobs[`whisper:${$("#whisper-model").value}`]);
    const voiceLanguage = $("#voice-en").value;
    const voiceJob = data.jobs[`voice:${voiceLanguage}`] || data.jobs[`voice:${$("#voice-hi").value}`];
    renderModelJob("#voice-job-status", voiceJob);
    setModelProviderView();
  } catch (error) {
    if (state.token) $("#model-save-status").textContent = error.message;
  }
}

async function loadOpenRouterModels() {
  try {
    const response = await api("/api/models/openrouter/free");
    const result = await response.json();
    const savedModel = state.modelSettings?.openrouter_model || "";
    fillModelSelect(
      "#openrouter-model",
      result.models.map((model) => ({ value: model.id, label: model.name })),
      savedModel,
      (model) => model.label,
    );
    state.openrouterModelsLoaded = true;
    if (!result.models.length) {
      $("#model-save-status").textContent = "No free OpenRouter models are currently listed.";
    }
  } catch (error) {
    $("#model-save-status").textContent = error.message;
  }
}

async function saveModelSettings(event) {
  event.preventDefault();
  const status = $("#model-save-status");
  status.textContent = "Saving settings…";
  const payload = {
    llm_provider: $("#llm-provider").value,
    ollama_model: $("#ollama-model").value,
    openrouter_model: $("#openrouter-model").value,
    openrouter_api_key: $("#openrouter-key").value.trim(),
    clear_openrouter_api_key: $("#openrouter-clear-key").checked,
    whisper_model: $("#whisper-model").value,
    voice_en: $("#voice-en").value,
    voice_hi: $("#voice-hi").value,
    language_en_enabled: $("#language-en-enabled").checked,
    language_hi_enabled: $("#language-hi-enabled").checked,
  };
  try {
    const response = await api("/api/models/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    state.modelSettings = result.settings;
    $("#openrouter-key").value = "";
    $("#openrouter-clear-key").checked = false;
    status.textContent = "Saved. Model changes apply to new speech turns.";
    await loadModelSettings();
  } catch (error) {
    status.textContent = error.message;
  }
}

async function saveDefaultCallContext() {
  const button = $("#save-default-context");
  const status = $("#default-context-status");
  button.disabled = true;
  status.textContent = "Saving…";
  try {
    const response = await api("/api/call-context/default", {
      method: "PUT",
      body: JSON.stringify({ default_context: $("#default-ai-context").value }),
    });
    const result = await response.json();
    state.defaultCallContext = result.default_context;
    state.defaultCallContextLoaded = true;
    if (!state.callContextEdited) $("#ai-call-context").value = state.defaultCallContext;
    status.textContent = "Saved. New calls will use this default.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function startModelDownload(path, model) {
  const status = $("#model-save-status");
  if (!model) {
    status.textContent = "Select or enter a model before starting a download.";
    return;
  }
  status.textContent = `Starting download for ${model}…`;
  try {
    await api(path, {
      method: "POST",
      body: JSON.stringify({ model }),
    });
    await loadModelSettings();
    status.textContent = `Downloading ${model}…`;
  } catch (error) {
    status.textContent = error.message;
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

function appendAIDebugTurns(list, turns) {
  for (const turn of turns) {
    const article = document.createElement("article");
    article.className = "ai-turn";
    const heading = document.createElement("strong");
    heading.className = "ai-turn-heading";
    heading.textContent = `Turn ${turn.turn_index} · ${formatDate(turn.created_at)}`;

    const prompt = document.createElement("details");
    prompt.className = "ai-prompt-details";
    const summary = document.createElement("summary");
    summary.textContent = `Prompt sent to model (${turn.messages.length} messages)`;
    prompt.append(summary);
    for (const message of turn.messages) {
      const messageElement = document.createElement("div");
      messageElement.className = "ai-prompt-message";
      const role = document.createElement("strong");
      role.textContent = message.role;
      const content = document.createElement("pre");
      content.textContent = message.content;
      messageElement.append(role, content);
      prompt.append(messageElement);
    }

    const responseLabel = document.createElement("strong");
    responseLabel.className = "ai-response-label";
    responseLabel.textContent = turn.status === "failed" ? "Model request failed" : "Assistant response";
    const responseText = document.createElement("pre");
    responseText.className = "ai-response-text";
    responseText.textContent = turn.status === "pending"
      ? "Waiting for model response…"
      : turn.status === "failed"
        ? turn.error || "The model request failed."
        : turn.response;
    article.append(heading, prompt, responseLabel, responseText);
    list.append(article);
  }
}

async function renderAIDebugLog(recordingId) {
  const list = $("#ai-turn-list");
  const status = $("#ai-log-status");
  list.replaceChildren();
  status.textContent = "Loading";
  try {
    const response = await api(`/api/recordings/${encodeURIComponent(recordingId)}/ai-log`);
    const result = await response.json();
    if (state.selectedId !== recordingId) return;
    if (!result.turns.length) {
      status.textContent = "No AI turns";
      const empty = document.createElement("p");
      empty.className = "ai-log-empty";
      empty.textContent = "No AI prompt or response was recorded for this call.";
      list.append(empty);
      return;
    }

    status.textContent = `${result.turns.length} ${result.turns.length === 1 ? "turn" : "turns"}`;
    appendAIDebugTurns(list, result.turns);
  } catch (error) {
    if (state.selectedId !== recordingId) return;
    status.textContent = "Unavailable";
    const failure = document.createElement("p");
    failure.className = "ai-log-empty";
    failure.textContent = `Could not load AI debug history: ${error.message}`;
    list.append(failure);
  }
}

async function loadLiveAIDebug(force = false) {
  const callId = state.aiCallId;
  if (!callId || state.liveAIDebugLoading) return;
  const inGracePeriod = state.aiCallFinishedAt > 0 &&
    Date.now() - state.aiCallFinishedAt < 15000;
  if (!force && state.aiCallCompleted) return;
  if (!force && !state.session && !state.aiCallSessionActive && !inGracePeriod) {
    if (state.aiCallFinishedAt > 0) {
      $("#live-ai-status").textContent = "No AI interaction recorded";
    }
    return;
  }

  state.liveAIDebugLoading = true;
  try {
    const response = await api(`/api/recordings/${encodeURIComponent(callId)}/ai-log`);
    const result = await response.json();
    if (state.aiCallId !== callId) return;
    state.aiCallSessionActive = result.call_status === "active";
    state.aiCallCompleted = result.call_status === "completed";
    const signature = JSON.stringify(result.turns);
    if (signature !== state.liveAIDebugSignature) {
      state.liveAIDebugSignature = signature;
      const list = $("#live-ai-turns");
      list.replaceChildren();
      if (result.turns.length) {
        appendAIDebugTurns(list, result.turns);
      } else {
        const empty = document.createElement("p");
        empty.className = "ai-log-empty";
        empty.textContent = "Waiting for the first model request…";
        list.append(empty);
      }
    }
    if (state.aiCallCompleted) {
      $("#live-ai-status").textContent = `Call finished · ${result.turns.length} turns`;
    } else if (result.turns.some((turn) => turn.status === "pending")) {
      $("#live-ai-status").textContent = "Waiting for model response";
    } else if (result.call_status === "active") {
      $("#live-ai-status").textContent = "AI connected · waiting for caller";
    } else {
      $("#live-ai-status").textContent = "Waiting for AI to connect";
    }
  } catch (error) {
    if (state.aiCallId !== callId) return;
    $("#live-ai-status").textContent = `Debug feed unavailable: ${error.message}`;
  } finally {
    state.liveAIDebugLoading = false;
  }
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

  if (loadAudio) {
    await renderAIDebugLog(recording.id);
    if (state.selectedId !== recording.id) return;
  }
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
  const isModels = view === "models";
  const isDialer = !isRecordings && !isModels;
  $("#dialer-view").classList.toggle("hidden", !isDialer);
  $("#recordings-view").classList.toggle("hidden", !isRecordings);
  $("#models-view").classList.toggle("hidden", !isModels);
  $("#breadcrumb-current").textContent = isRecordings
    ? "CALL RECORDINGS"
    : isModels ? "AI MODELS" : "PHONE DESK";
  $("#page-title").textContent = isRecordings
    ? "Call recordings"
    : isModels ? "AI model settings" : "Phone desk";
  $("#page-subtitle").textContent = isRecordings
    ? "Listen back and review your call transcripts."
    : isModels
      ? "Choose local CPU models or free OpenRouter language models."
      : "A quiet, secure place to make and review calls.";
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.classList.toggle("active", item.dataset.view === view);
  });
  if (isRecordings) $("#records-page-column").append($("#records-column"));
  else if (isDialer) $(".phone-column").parentElement.append($("#records-column"));
  if (isModels) {
    loadModelSettings();
    loadDefaultCallContext();
  }
}

$("#login-form").addEventListener("submit", signIn);
$("#phone-form").addEventListener("submit", placeCall);
$("#ai-call-context").addEventListener("input", () => {
  state.callContextEdited = true;
});
$("#model-settings-form").addEventListener("submit", saveModelSettings);
$("#save-default-context").addEventListener("click", saveDefaultCallContext);
$("#llm-provider").addEventListener("change", setModelProviderView);
$("#openrouter-refresh").addEventListener("click", loadOpenRouterModels);
$("#ollama-pull-button").addEventListener("click", () => {
  startModelDownload("/api/models/pull/ollama", $("#ollama-pull-name").value.trim());
});
$("#whisper-download-button").addEventListener("click", () => {
  startModelDownload("/api/models/pull/whisper", $("#whisper-model").value);
});
document.querySelectorAll("[data-download-voice]").forEach((button) => {
  button.addEventListener("click", () => {
    const language = button.dataset.downloadVoice;
    startModelDownload("/api/models/pull/voice", $(`#voice-${language}`).value);
  });
});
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
  loadDefaultCallContext();
  loadRecordings();
} else {
  showLogin();
}
window.setInterval(loadRecordings, 8000);
window.setInterval(() => void loadLiveAIDebug(), 1000);
window.setInterval(() => {
  if (state.token && !$("#models-view").classList.contains("hidden")) loadModelSettings();
}, 5000);
