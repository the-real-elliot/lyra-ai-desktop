import { LyraVoiceEngine } from "/static/voice_engine.js";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const CIRCUMFERENCE = 138.2;

const state = {
  activeView: "home",
  activeSessionId: null,
  sessions: [],
  running: false,
  streamAbort: null,
  quality: "balanced",
  activeFilePath: "",
  lastBrowserSnapshot: null,
  lastBrowserViewport: { width: 1440, height: 900 },
  lastTelemetry: {},
  telemetryTimer: null,
  userName: "",
};

function setCoreVisualState(nextState, audioLevel = 0) {
  const core = $("#lyraCore");
  const tag = $("#coreStateTag");
  const inner = $("#coreLayerInner");
  if (!core) return;
  const normalized = nextState || "idle";
  core.setAttribute("data-core-state", normalized);
  if (tag) tag.textContent = normalized.toUpperCase();
  if (inner) {
    if (state.quality !== "eco" && normalized === "speaking" && audioLevel > 0.02) {
      const s = 1 + Math.min(0.06, audioLevel * 0.075);
      inner.style.transform = `scale(${s.toFixed(3)})`;
    } else if (inner.style.transform) {
      inner.style.transform = "";
    }
  }
}

function detectRecommendedQuality() {
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return "eco";
  }
  const cores = navigator.hardwareConcurrency || 4;
  const ramGb = navigator.deviceMemory || 4;
  if (cores <= 4 || ramGb <= 4) return "eco";
  if (cores >= 8 && ramGb >= 16) return "high";
  return "balanced";
}

function applyQualityProfile(q, persist = true) {
  const normalized = q === "eco" || q === "low" ? "eco" : q === "high" || q === "ultra" ? "high" : "balanced";
  state.quality = normalized;
  document.documentElement.setAttribute("data-quality", normalized);

  $$("[data-q-btn]").forEach((b) => b.classList.toggle("active", b.dataset.qBtn === normalized));
  const sel = $("#setQualityProfile");
  if (sel) sel.value = normalized;

  const prefix = normalized === "eco" ? "/static/assets/core/eco" : "/static/assets/core";
  const layers = [
    ["#coreLayerOuter", "core_outer.webp"],
    ["#coreLayerMid", "core_mid.webp"],
    ["#coreLayerInner", "core_inner.webp"],
    ["#coreLayerLight", "core_studio_light.webp"],
  ];
  for (const [id, file] of layers) {
    const el = $(id);
    if (el && el.getAttribute("src") !== `${prefix}/${file}`) {
      el.setAttribute("src", `${prefix}/${file}`);
    }
  }

  startTelemetryLoop();

  if (persist) {
    localStorage.setItem("lyra_quality_chosen", normalized);
    apiJson("/api/ui-prefs", {
      method: "POST",
      body: JSON.stringify({ graphics_profile: normalized, reduced_motion: normalized === "eco" }),
    }).catch(() => {});
  }
}

const voice = new LyraVoiceEngine({
  onStateChange(vState) {
    setCoreVisualState(vState === "paused" ? "idle" : vState);
    const active = vState === "listening" || vState === "speaking";
    $("#btnVoiceModeTop").classList.toggle("active", voice.alwaysListen || active);
    $("#voiceStatusBadge").textContent =
      vState === "speaking"
        ? "VOICE MODE : SPEAKING"
        : voice.alwaysListen || vState === "listening"
        ? "VOICE MODE : ACTIVE"
        : "VOICE MODE : STANDBY";

    const micActive = voice.alwaysListen || vState === "listening";
    $("#btnHomeMic").classList.toggle("active", micActive);
    $("#btnChatMic").classList.toggle("active", micActive);
    $("#btnContinuousMic").textContent = voice.alwaysListen ? "Hands-Free On" : "Hands-Free Off";
    if (!active && !state.running) {
      $("#liveTranscriptText").textContent = "Press Alt + Space or toggle Hands-Free Voice anytime.";
    }
  },
  onTranscript(text, isFinal) {
    $("#liveTranscriptText").textContent = isFinal ? `Heard: "${text}"` : `... ${text}`;
    if (state.activeView === "home") $("#homeInput").value = text;
  },
  onFinalSpeech(prompt) {
    sendChat(prompt);
  },
  onInterrupt() {
    if (state.running) stopActiveRun(false);
    pushActivity("Voice stopped", "now");
  },
  onAudioLevel(micRms, ttsLvl) {
    const lvl = Math.min(1, Math.max(micRms * 3.5, ttsLvl));
    const micPct = Math.min(100, Math.round(micRms * 320));
    const fillEl = $("#micMeterFill");
    if (fillEl) fillEl.style.width = `${micPct}%`;
    const lvlEl = $("#micLevelVal");
    if (lvlEl) lvlEl.textContent = `${micPct}%`;

    if (voice.state === "speaking") {
      setCoreVisualState("speaking", lvl);
    }
    if (state.quality !== "eco") {
      const bars = $$("#waveDots span");
      bars.forEach((b, i) => {
        const h = lvl > 0.02 ? Math.max(3, Math.min(12, Math.round(3 + lvl * (7 + ((i * 5) % 8))))) : 3;
        b.style.height = `${h}px`;
      });
    }
  },
  onMicStatus(info) {
    syncMicUi(info);
  },
  onError(msg) {
    toast(msg);
  },
});

function syncMicUi(info = null) {
  const on = Boolean(voice.micEnabled);
  const chk = $("#chkUseMic");
  if (chk) chk.checked = on;
  const quick = $("#btnToggleMicQuick");
  if (quick) {
    quick.textContent = on ? "Mic On" : "Mic Off";
    quick.classList.toggle("active", on);
  }
  $("#btnHomeMic")?.classList.toggle("disabled", !on);
  $("#btnChatMic")?.classList.toggle("disabled", !on);

  const badge = $("#micAccessBadge");
  if (badge) {
    if (!on) {
      badge.textContent = "Mic Off";
      badge.classList.remove("live");
    } else if (info?.state === "blocked" || info?.state === "error" || info?.state === "unavailable") {
      badge.textContent = "Blocked / Fallback";
      badge.classList.remove("live");
    } else if (info?.state === "allowed") {
      badge.textContent = "Allowed";
      badge.classList.add("live");
    } else {
      badge.textContent = "Ready";
      badge.classList.add("live");
    }
  }
  if (info?.label && (info.state === "blocked" || info.state === "error") && $("#micDiagText")) {
    $("#micDiagText").textContent = info.label;
  }
}

async function refreshMicDevicesList(selectedId = "") {
  const sel = $("#micDeviceSelect");
  if (!sel) return 0;
  const [devs, st] = await Promise.all([
    voice.listMicDevices(),
    apiJson("/api/voice/mic-status").catch(() => ({})),
  ]);
  const capDevs = Array.isArray(st?.capture_devices) ? st.capture_devices : [];
  const targetId = selectedId || voice.micDeviceId || "";
  sel.innerHTML = "";
  const defOpt = document.createElement("option");
  defOpt.value = "";
  defOpt.textContent = "System Default Microphone";
  sel.appendChild(defOpt);

  const seenLabels = new Set();
  for (const cd of capDevs) {
    const opt = document.createElement("option");
    opt.value = cd.id;
    opt.textContent = `${cd.name} (Direct Hardware)`;
    sel.appendChild(opt);
    seenLabels.add((cd.name || "").toLowerCase());
  }
  for (const d of devs) {
    const low = (d.label || "").toLowerCase();
    if (!low || Array.from(seenLabels).some((s) => low.includes(s))) continue;
    const opt = document.createElement("option");
    opt.value = d.deviceId;
    opt.textContent = d.label || "Microphone";
    sel.appendChild(opt);
  }
  if (targetId && Array.from(sel.options).some((o) => o.value === targetId)) {
    sel.value = targetId;
  } else {
    sel.value = "";
  }
  const chosenOpt = sel.selectedOptions?.[0];
  voice.micDeviceLabel = chosenOpt && sel.value ? chosenOpt.textContent.replace(" (Direct Hardware)", "") : "";
  return Math.max(devs.length, capDevs.length);
}

async function refreshBackendMicHint() {
  try {
    const st = await apiJson("/api/voice/mic-status");
    const diagEl = $("#micDiagText");
    if (!diagEl) return;
    if (!voice.micEnabled) {
      diagEl.textContent = "Microphone toggle is OFF. Turn ON 'Use Microphone (Allow)' to listen.";
    } else if (st.os_mic_allowed === false) {
      diagEl.textContent = "Windows Microphone Privacy is set to Deny. Click 'Windows Privacy' to allow access.";
      syncMicUi({ state: "blocked" });
    } else if (st.native_stt_ready) {
      const capCnt = Array.isArray(st.capture_devices) ? st.capture_devices.length : 0;
      const firstName = st.capture_devices?.[0]?.name || "Default Mic";
      diagEl.textContent = `${st.recognizer || "Voice STT"} ready · ${capCnt} mic(s) (${firstName}). Click 'Check Microphone' to test level.`;
    }
  } catch {}
}

async function saveMicPrefs() {
  try {
    await apiJson("/api/ui-prefs", {
      method: "POST",
      body: JSON.stringify({
        mic_enabled: voice.micEnabled,
        mic_device_id: voice.micDeviceId,
        stt_mode: voice.sttMode,
      }),
    });
  } catch {}
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

function toast(msg) {
  const row = document.createElement("div");
  row.className = "toast";
  row.textContent = msg;
  $("#toastStack").appendChild(row);
  setTimeout(() => row.remove(), 3200);
}

function pushActivity(text, ts = "") {
  const t = ts || new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  const row = document.createElement("div");
  row.className = "act-row";
  row.innerHTML = `<span></span><span>${t}</span>`;
  row.firstElementChild.textContent = text;
  const feed = $("#activityFeed");
  feed.prepend(row);
  while (feed.children.length > 18) feed.lastChild.remove();
}

function syncCoreVisibilityPause() {
  const core = $("#lyraCore");
  if (!core) return;
  const shouldPause = document.hidden || state.activeView !== "home" || state.quality === "eco";
  core.classList.toggle("paused", shouldPause);
}

function switchView(view) {
  state.activeView = view;
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view-section").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  syncCoreVisibilityPause();
  if (view === "browser") loadBrowserState();
  if (view === "voice") {
    refreshMicDevicesList(voice.micDeviceId).catch(() => {});
    refreshBackendMicHint().catch(() => {});
  }
  if (view === "apps") {
    loadWorkflows();
    loadTasksAndAgents();
  }
  if (view === "notes") {
    loadMemories();
    loadCrmAndGmail();
  }
  if (view === "settings") {
    loadInstallStatus();
    loadConnectionsAndSkills();
    loadRuntimeStatus();
  }
}

/* ---------- CHAT & STREAM ---------- */

function buildWaveDots() {
  const wrap = $("#waveDots");
  wrap.innerHTML = "";
  for (let i = 0; i < 28; i++) wrap.appendChild(document.createElement("span"));
}

async function loadSessions() {
  const data = await apiJson("/api/sessions");
  state.sessions = data.sessions || [];
  if (!state.activeSessionId && state.sessions.length) {
    state.activeSessionId = state.sessions[0].id;
  } else if (!state.sessions.length) {
    const created = await apiJson("/api/sessions", { method: "POST", body: JSON.stringify({ title: "New Chat" }) });
    state.sessions = [created.session];
    state.activeSessionId = created.session.id;
  }
  const sel = $("#chatSessionSelect");
  sel.innerHTML = state.sessions.map((s) => `<option value="${s.id}">${s.title || "Chat"}</option>`).join("");
  sel.value = state.activeSessionId;
  await loadActiveSession();
}

async function loadActiveSession() {
  if (!state.activeSessionId) return;
  const data = await apiJson(`/api/sessions/${state.activeSessionId}`);
  const feed = $("#chatFeed");
  feed.innerHTML = "";
  const msgs = data.session?.ui_messages || [];
  if (!msgs.length) {
    appendChat("assistant", "Hey! Systems are online. What can I help you build or run today?", "ready");
    return;
  }
  for (const m of msgs) {
    if (m.role === "tool") {
      appendToolPill(m.name || "tool", m.arguments?.path || m.arguments?.command || "");
      continue;
    }
    appendChat(m.role === "user" ? "user" : "assistant", m.content, m.routed_via || "");
  }
}

function appendToolPill(toolName, target = "") {
  const feed = $("#chatFeed");
  const pill = document.createElement("div");
  pill.className = "tool-pill-row";
  const b = document.createElement("b");
  b.textContent = toolName;
  pill.appendChild(b);
  if (target) {
    const s = document.createElement("span");
    s.textContent = `· ${String(target).slice(0, 72)}`;
    pill.appendChild(s);
  }
  feed.appendChild(pill);
  feed.scrollTop = feed.scrollHeight;
}

function renderFormattedContent(bodyEl, content) {
  bodyEl.innerHTML = "";
  const text = String(content || "");
  const fenceRe = /```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g;
  let lastIdx = 0;
  let match;
  while ((match = fenceRe.exec(text)) !== null) {
    if (match.index > lastIdx) {
      const before = text.slice(lastIdx, match.index).trim();
      if (before) {
        const seg = document.createElement("div");
        seg.className = "msg-text-seg";
        seg.textContent = before;
        bodyEl.appendChild(seg);
      }
    }
    const lang = match[1] || "code";
    const code = match[2] || "";
    const lineCount = code ? code.split("\n").length : 0;
    const card = document.createElement("div");
    card.className = "code-card";
    const head = document.createElement("div");
    head.className = "code-card-head";
    const lbl = document.createElement("span");
    lbl.textContent = `${lang} · ${lineCount} lines`;
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "copy-code-btn";
    copyBtn.textContent = "Copy";
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(code);
        copyBtn.textContent = "Copied";
        setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
      } catch {}
    };
    head.append(lbl, copyBtn);
    const pre = document.createElement("pre");
    pre.textContent = code;
    card.append(head, pre);
    bodyEl.appendChild(card);
    lastIdx = fenceRe.lastIndex;
  }
  if (lastIdx < text.length) {
    const tail = text.slice(lastIdx).trim();
    if (tail) {
      const seg = document.createElement("div");
      seg.className = "msg-text-seg";
      seg.textContent = tail;
      bodyEl.appendChild(seg);
    }
  }
  if (!bodyEl.childElementCount && text) {
    const seg = document.createElement("div");
    seg.className = "msg-text-seg";
    seg.textContent = text;
    bodyEl.appendChild(seg);
  }
}

function createChatBubble(role, meta = "") {
  const feed = $("#chatFeed");
  const msg = document.createElement("div");
  msg.className = `msg ${role}`;
  msg.innerHTML = `<div class="msg-head"><span>${role === "user" ? "YOU" : "LYRA"}</span><span></span></div><div class="msg-body"></div>`;
  msg.querySelector(".msg-head span:last-child").textContent = meta;
  feed.appendChild(msg);
  feed.scrollTop = feed.scrollHeight;
  return msg;
}

function appendChat(role, content, meta = "") {
  const msg = createChatBubble(role, meta);
  renderFormattedContent(msg.lastElementChild, content || "");
  $("#chatFeed").scrollTop = $("#chatFeed").scrollHeight;
  return msg;
}

async function sendChat(rawText) {
  const text = (rawText || "").trim();
  if (!text) return;
  voice.unlockAudio();
  if (state.running) stopActiveRun(false);
  if (!state.activeSessionId) await loadSessions();

  $("#homeInput").value = "";
  $("#chatInput").value = "";
  appendChat("user", text);

  state.running = true;
  setCoreVisualState("thinking");
  const abortCtrl = new AbortController();
  state.streamAbort = abortCtrl;
  pushActivity(text.slice(0, 32));

  const preview = $("#homeReplyPreview");
  preview.textContent = "Thinking & preparing workflow...";
  preview.classList.add("show");

  let replyText = "";
  let replyEmo = "cute";
  let streamBuf = "";
  let liveBubble = null;
  let rafScheduled = false;

  const flushLiveDelta = () => {
    rafScheduled = false;
    if (!liveBubble) liveBubble = createChatBubble("assistant", "streaming...");
    const bodyEl = liveBubble.lastElementChild;
    let pre = bodyEl.querySelector(".msg-text-seg");
    if (!pre) {
      pre = document.createElement("div");
      pre.className = "msg-text-seg";
      bodyEl.appendChild(pre);
    }
    pre.textContent = streamBuf;
    const feed = $("#chatFeed");
    feed.scrollTop = feed.scrollHeight;
  };

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: abortCtrl.signal,
      body: JSON.stringify({
        session_id: state.activeSessionId,
        message: text,
        agent_role: $("#chatAgentRole")?.value || "orchestrator",
        team_mode: Boolean($("#chkTeamMode")?.checked),
      }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        let ev;
        try { ev = JSON.parse(line.slice(6)); } catch { continue; }
        if (ev.type === "status") {
          if (ev.message && !replyText) preview.textContent = ev.message;
        } else if (ev.type === "assistant_delta" && ev.delta) {
          streamBuf += ev.delta;
          if (!rafScheduled) {
            rafScheduled = true;
            requestAnimationFrame(flushLiveDelta);
          }
        } else if (ev.type === "tool_call") {
          streamBuf = "";
          if (liveBubble) {
            liveBubble.remove();
            liveBubble = null;
          }
          const target = ev.arguments?.path || ev.arguments?.command || ev.arguments?.url || "";
          appendToolPill(ev.name, target);
          pushActivity(`${ev.name}`);
          preview.textContent = target ? `${ev.name}: ${String(target).slice(0, 60)}` : `Running ${ev.name}...`;
        } else if (ev.type === "approval_required") {
          renderApprovalCard(ev);
          switchView("chat");
        } else if (ev.type === "assistant_message") {
          replyText = ev.content || "";
          replyEmo = ev.emotion || "cute";
          streamBuf = "";
          if (liveBubble) {
            liveBubble.querySelector(".msg-head span:last-child").textContent = ev.routed_via || "";
            renderFormattedContent(liveBubble.lastElementChild, replyText);
            liveBubble = null;
          } else {
            appendChat("assistant", replyText, ev.routed_via || "");
          }
          preview.textContent = replyText.length > 180 ? replyText.slice(0, 177) + "..." : replyText;
          preview.classList.add("show");
        } else if (ev.type === "error") {
          if (liveBubble) { liveBubble.remove(); liveBubble = null; }
          appendChat("assistant", `Error: ${ev.message}`, "error");
          preview.textContent = `Error: ${ev.message}`;
          setCoreVisualState("offline");
        }
      }
    }

    if (replyText && voice.enabled && !voice.muted && !abortCtrl.signal.aborted) {
      await voice.speak(replyText, { emotion: replyEmo, userPrompt: text });
    } else {
      setCoreVisualState(voice.alwaysListen ? "listening" : "idle");
    }
  } catch (err) {
    if (!abortCtrl.signal.aborted) {
      toast(`Chat error: ${err.message}`);
      appendChat("assistant", `Error: ${err.message}`, "error");
      setCoreVisualState("offline");
    }
  } finally {
    state.running = false;
    state.streamAbort = null;
  }
}

function renderApprovalCard(ev) {
  const stack = $("#approvalStack");
  const card = document.createElement("div");
  card.className = "list-row";
  card.innerHTML = `<span>Approve <b>${ev.name}</b>? ${ev.reason || ""}</span><div class="row-gap"><button class="pill-send-btn">Approve</button><button class="stop-mini-btn">Reject</button></div>`;
  const [okBtn, rejBtn] = card.querySelectorAll("button");
  okBtn.onclick = async () => {
    await apiJson("/api/chat/approve", { method: "POST", body: JSON.stringify({ session_id: state.activeSessionId, approval_id: ev.approval_id, approved: true }) });
    card.remove();
  };
  rejBtn.onclick = async () => {
    await apiJson("/api/chat/approve", { method: "POST", body: JSON.stringify({ session_id: state.activeSessionId, approval_id: ev.approval_id, approved: false }) });
    card.remove();
  };
  stack.appendChild(card);
}

function stopActiveRun(alsoStopVoice = true) {
  if (alsoStopVoice) voice.interruptNow("user-stop");
  if (state.streamAbort) {
    try { state.streamAbort.abort(); } catch {}
    state.streamAbort = null;
  }
  if (state.activeSessionId) {
    apiJson("/api/chat/stop", { method: "POST", body: JSON.stringify({ session_id: state.activeSessionId }) }).catch(() => {});
  }
  state.running = false;
  setCoreVisualState(voice.alwaysListen ? "listening" : "idle");
}

/* ---------- IN-BUILT BROWSER INSPECTOR ---------- */

async function loadBrowserState() {
  try { renderBrowserSnapshot(await apiJson("/api/browser/state")); } catch {}
}

async function browserNavigate(url) {
  const target = (url || "").trim();
  if (!target) return;
  $("#browserAuditBadge").textContent = "LOADING";
  renderBrowserSnapshot(await apiJson("/api/browser/navigate", {
    method: "POST",
    body: JSON.stringify({ url: target, mobile: Boolean($("#chkBrowserMobile").checked) }),
  }));
}

async function browserInspect(url) {
  $("#browserAuditBadge").textContent = "INSPECTING";
  renderBrowserSnapshot(await apiJson("/api/browser/inspect", {
    method: "POST",
    body: JSON.stringify({ url: (url || "").trim(), check_mobile: true }),
  }));
}

function renderBrowserSnapshot(data) {
  if (!data) return;
  state.lastBrowserSnapshot = data;
  if (data.viewport) state.lastBrowserViewport = data.viewport;
  if (data.error) {
    $("#browserAuditBadge").textContent = "ERROR";
    toast(`Browser: ${data.error}`);
    return;
  }
  if (data.url) $("#browserUrlInput").value = data.url;
  $("#browserPageMeta").textContent = data.active === false
    ? `Ready (${data.chromium_path || "System Chromium"})`
    : `${data.title || "(page)"} — ${data.url || ""}`;
  if (data.screenshot_url) $("#browserPreviewImg").src = data.screenshot_url;

  $("#bStatConsole").textContent = String((data.console_errors || []).length + (data.page_errors || []).length);
  $("#bStatHttp").textContent = String((data.failed_requests || []).length);
  $("#bStatImgs").textContent = String((data.broken_images || []).length);
  $("#bStatOverflow").textContent = `${data.horizontal_overflow_px || 0}px`;

  const badge = $("#browserAuditBadge");
  if (typeof data.audit_passed === "boolean") {
    badge.textContent = data.audit_passed ? "PASSED" : "ISSUES FOUND";
    badge.classList.toggle("live", data.audit_passed);
  } else if (data.active !== false) {
    badge.textContent = "READY";
  }

  const issues = data.issues || [];
  $("#browserIssuesList").innerHTML = !issues.length
    ? '<div class="sub">Zero console errors or layout issues detected.</div>'
    : issues.map((i) => `<div class="list-row"><span><b>[${i.severity}] ${i.kind}</b>: ${i.detail}</span></div>`).join("");
  if (data.mobile) {
    $("#browserMobileBox").innerHTML = `Mobile 390px overflow: <b>${data.mobile.horizontal_overflow_px}px</b> · <a href="${data.mobile.screenshot_url}" target="_blank" style="color:var(--champagne)">Mobile PNG</a>`;
  }
  $("#browserTextPreview").textContent = data.visible_text_preview || "";
}

/* ---------- TELEMETRY (DELTA-ONLY DOM UPDATES) & SECONDARY VIEWS ---------- */

function setRingIfChanged(key, id, valEl, pct) {
  const n = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
  if (state.lastTelemetry[key] === n) return;
  state.lastTelemetry[key] = n;
  $(id).style.strokeDashoffset = String(CIRCUMFERENCE * (1 - n / 100));
  $(valEl).textContent = `${n}%`;
}

async function pollTelemetry() {
  if (document.hidden) return;
  try {
    const t = await apiJson("/api/telemetry");
    setRingIfChanged("cpu", "#gCpu", "#telCpu", t.cpu_pct);
    setRingIfChanged("gpu", "#gGpu", "#telGpu", t.gpu_pct);
    setRingIfChanged("ram", "#gRam", "#telRam", t.ram_pct);
    setRingIfChanged("disk", "#gDisk", "#telDisk", t.storage_pct ?? t.disk_pct);
  } catch {}
}

function startTelemetryLoop() {
  if (state.telemetryTimer) clearInterval(state.telemetryTimer);
  pollTelemetry();
  const interval = state.quality === "eco" ? 12000 : 4500;
  state.telemetryTimer = setInterval(pollTelemetry, interval);
}

async function checkHealth() {
  try {
    const h = await apiJson("/api/health");
    const gw = h.gateway || {};
    const ok = Boolean(gw.connected ?? h.gateway_ok ?? h.ok ?? true);
    $("#gatewayPill").classList.toggle("offline", !ok);
    const modelTotal = Array.isArray(gw.models) ? gw.models.length : h.models_count;
    const count = modelTotal ? ` · ${modelTotal}` : "";
    if (ok) {
      $("#gatewayText").textContent = `ONLINE${count}`;
    } else if (gw.status_code === 401 || gw.status_code === 403) {
      $("#gatewayText").textContent = "KEY 401 · FIX SETTINGS";
      $("#gatewayPill").onclick = () => switchView("settings");
    } else {
      $("#gatewayText").textContent = "OFFLINE";
    }
    if (!ok && !voice.state?.startsWith("speaking")) setCoreVisualState("offline");
  } catch {
    $("#gatewayPill").classList.add("offline");
    $("#gatewayText").textContent = "OFFLINE";
    setCoreVisualState("offline");
  }
}

async function loadWorkflows() {
  const d = await apiJson("/api/workflows");
  const list = $("#workflowList");
  list.innerHTML = (d.workflows || []).map((w) => `<div class="list-row"><span>${w.name} (${w.trigger_type})</span><button class="mini-btn" data-run-wf="${w.id}">Run</button></div>`).join("") || '<div class="sub">No workflows yet.</div>';
  $$("[data-run-wf]").forEach((b) => (b.onclick = () => apiJson(`/api/workflows/${b.dataset.runWf}/run`, { method: "POST" })));
}

async function loadTasksAndAgents() {
  const [tData, aData] = await Promise.all([apiJson("/api/tasks"), apiJson("/api/agents")]);
  $("#taskList").innerHTML = (tData.tasks || []).slice(0, 8).map((t) => `<div class="list-row"><span>${t.title || t.prompt.slice(0, 34)}</span><span class="tag-pill">${t.status}</span></div>`).join("") || '<div class="sub">No tasks queued.</div>';
  const agents = aData.agents || [];
  $("#agentCount").textContent = String(agents.length);
  $("#agentGrid").innerHTML = agents.map((a) => `<div class="list-row"><span><b>${a.name || a.id}</b> — ${a.specialty || ""}</span></div>`).join("");
}

async function loadWorkspaceTree() {
  const data = await apiJson("/api/workspace/tree");
  const tree = $("#workspaceTree");
  tree.innerHTML = "";
  function walk(nodes, depth = 0) {
    for (const n of nodes || []) {
      const btn = document.createElement("button");
      btn.className = "tree-btn";
      btn.style.paddingLeft = `${4 + depth * 10}px`;
      btn.textContent = (n.type === "dir" ? "▸ " : "  ") + n.name;
      if (n.type !== "dir") {
        btn.onclick = async () => {
          const f = await apiJson(`/api/workspace/file?path=${encodeURIComponent(n.path)}`);
          state.activeFilePath = n.path;
          $("#activeFilePath").textContent = n.path;
          $("#codeEditor").value = f.content || "";
        };
      }
      tree.appendChild(btn);
      if (n.children) walk(n.children, depth + 1);
    }
  }
  walk(data.tree);
}

async function loadMemories(q = "") {
  const [mData, aData] = await Promise.all([apiJson(`/api/memory?query=${encodeURIComponent(q)}`), apiJson("/api/audit?limit=30")]);
  $("#memoryList").innerHTML = (mData.memories || []).map((m) => `<div class="list-row"><span><b>${m.title}</b>: ${m.content.slice(0, 60)}</span><button class="stop-mini-btn" data-del-mem="${m.id}">×</button></div>`).join("") || '<div class="sub">No saved memories.</div>';
  $$("[data-del-mem]").forEach((b) => (b.onclick = async () => { await apiJson(`/api/memory/${b.dataset.delMem}`, { method: "DELETE" }); loadMemories($("#memSearchInput").value); }));
  $("#auditList").innerHTML = (aData.logs || []).map((l) => `<div class="list-row"><span><b>${l.action}</b> (${l.status}) — ${l.target || ""}</span></div>`).join("");
}

async function loadCrmAndGmail() {
  const [leads, gmail] = await Promise.all([apiJson("/api/crm/leads"), apiJson("/api/gmail/status")]);
  $("#crmLeadList").innerHTML = (leads.leads || []).map((l) => `<div class="list-row"><span>${l.company} (${l.stage})</span></div>`).join("") || '<div class="sub">No leads yet.</div>';
  $("#gmailStatusBadge").textContent = gmail.connected ? `Connected (${gmail.email})` : "Not Connected";
}

/* ---------- CONFIG ---------- */

async function loadAllConfig() {
  const [settings, pers, voiceCfg, prefs, cat] = await Promise.all([
    apiJson("/api/settings"),
    apiJson("/api/personality"),
    apiJson("/api/voice/config"),
    apiJson("/api/ui-prefs"),
    apiJson("/api/voice/catalog"),
  ]);

  voice.enabled = settings.voice_output !== false;
  voice.voiceRate = Number(settings.voice_rate ?? 1.0);
  voice.voiceName = voiceCfg.elevenlabs_voice_id || "FGY2WhTYpPnrIDTdsKH5";

  $("#chkSpeakReplies").checked = voice.enabled;
  $("#voiceRateRange").value = voice.voiceRate;
  $("#voiceRateVal").textContent = voice.voiceRate.toFixed(2);

  $("#voiceChoiceSelect").innerHTML = (cat.voices || [])
    .map((v) => `<option value="${v.name}">${v.label || v.name}</option>`)
    .join("");
  $("#voiceChoiceSelect").value = voice.voiceName;

  $("#setElVoiceId").value = voiceCfg.elevenlabs_voice_id || "FGY2WhTYpPnrIDTdsKH5";
  $("#setElModelId").value = voiceCfg.elevenlabs_model_id || "eleven_flash_v2_5";
  $("#elMaskedKeyLabel").textContent = voiceCfg.has_elevenlabs_key ? voiceCfg.elevenlabs_key_masked : "not set";
  $("#elStatusBadge").textContent = voiceCfg.has_elevenlabs_key ? "ElevenLabs Active" : "Fallback Mode";
  $("#elStatusBadge").classList.toggle("live", Boolean(voiceCfg.has_elevenlabs_key));

  $("#setBaseUrl").value = settings.base_url || "";
  $("#setModel").value = settings.model || "auto:reliable";
  $("#setWorkspace").value = settings.workspace || "";
  $("#setMaxSteps").value = settings.max_steps ?? 0;
  if ($("#setMaxTokens")) $("#setMaxTokens").value = settings.max_tokens ?? 16384;
  $("#maskedKeyLabel").textContent = settings.api_key_masked || "preserved";

  // Adaptive quality selection on first launch if not manually chosen yet
  const chosenLocal = localStorage.getItem("lyra_quality_chosen");
  const backendPref = prefs.graphics_profile;
  const initialQ = chosenLocal || (backendPref && backendPref !== "balanced" ? backendPref : detectRecommendedQuality());
  applyQualityProfile(initialQ, false);

  voice.micEnabled = prefs.mic_enabled !== false;
  voice.micDeviceId = prefs.mic_device_id || "";
  voice.setSttMode(prefs.stt_mode || "auto");
  if ($("#sttModeSelect")) $("#sttModeSelect").value = voice.sttMode;
  syncMicUi({ state: voice.micEnabled ? "ready" : "off" });
  refreshMicDevicesList(voice.micDeviceId).catch(() => {});
  refreshBackendMicHint().catch(() => {});

  state.userName = (pers.user_name || "").trim();
  if ($("#setUserName")) $("#setUserName").value = state.userName;
  updateGreeting();
  if ($("#setResponseLength")) $("#setResponseLength").value = pers.response_length || "short";
  if ($("#setCustomRules")) $("#setCustomRules").value = pers.custom_rules || "";

  $$(".mode-chip").forEach((c) => c.classList.toggle("active", c.dataset.mode === (pers.mode || "companion")));
}

async function saveAllConfig() {
  const sPatch = {
    base_url: $("#setBaseUrl").value.trim(),
    model: $("#setModel").value.trim(),
    workspace: $("#setWorkspace").value.trim(),
    max_steps: Number($("#setMaxSteps").value || 0),
    max_tokens: Number($("#setMaxTokens")?.value || 16384),
    voice_output: $("#chkSpeakReplies").checked,
    voice_rate: Number($("#voiceRateRange").value),
  };
  if ($("#setApiKey").value.trim()) sPatch.api_key = $("#setApiKey").value.trim();

  const vPatch = {
    elevenlabs_voice_id: $("#setElVoiceId").value,
    elevenlabs_model_id: $("#setElModelId").value,
  };
  if ($("#setElApiKey").value.trim()) vPatch.elevenlabs_api_key = $("#setElApiKey").value.trim();

  const pPatch = {
    user_name: ($("#setUserName")?.value || "").trim(),
    response_length: $("#setResponseLength")?.value || "short",
    custom_rules: $("#setCustomRules")?.value || "",
  };

  const qVal = $("#setQualityProfile").value;
  localStorage.setItem("lyra_quality_chosen", qVal);

  await Promise.all([
    apiJson("/api/settings", { method: "POST", body: JSON.stringify(sPatch) }),
    apiJson("/api/voice/config", { method: "POST", body: JSON.stringify(vPatch) }),
    apiJson("/api/personality", { method: "POST", body: JSON.stringify(pPatch) }),
    apiJson("/api/ui-prefs", { method: "POST", body: JSON.stringify({ graphics_profile: qVal, reduced_motion: qVal === "eco" }) }),
  ]);

  $("#setApiKey").value = "";
  $("#setElApiKey").value = "";
  await Promise.all([loadAllConfig(), loadConnectionsAndSkills()]);
  toast("Configuration & training saved.");
}

/* ---------- EVENTS & INIT ---------- */

function bindEvents() {
  $$(".nav-item").forEach((b) => (b.onclick = () => switchView(b.dataset.view)));
  $$("[data-q-btn]").forEach((b) => (b.onclick = () => applyQualityProfile(b.dataset.qBtn, true)));
  document.addEventListener("visibilitychange", syncCoreVisibilityPause);

  $("#homeCommandForm").onsubmit = (e) => { e.preventDefault(); sendChat($("#homeInput").value); };
  $("#chatForm").onsubmit = (e) => { e.preventDefault(); sendChat($("#chatInput").value); };

  $$(".mode-chip").forEach((chip) => {
    chip.onclick = async () => {
      $$(".mode-chip").forEach((c) => c.classList.toggle("active", c === chip));
      const mode = chip.dataset.mode === "custom" ? "companion" : chip.dataset.mode;
      await apiJson("/api/personality", { method: "POST", body: JSON.stringify({ mode }) });
      toast(`Mode: ${chip.textContent}`);
    };
  });

  $("#btnNewSession").onclick = async () => {
    const r = await apiJson("/api/sessions", { method: "POST", body: JSON.stringify({ title: "New Chat" }) });
    state.activeSessionId = r.session.id;
    await loadSessions();
  };
  $("#chatSessionSelect").onchange = (e) => { state.activeSessionId = e.target.value; loadActiveSession(); };

  const toggleHandsFree = async () => {
    if (voice.alwaysListen) voice.stopAlwaysListening();
    else await voice.startAlwaysListening();
  };
  $("#btnVoiceModeTop").onclick = toggleHandsFree;
  $("#btnContinuousMic").onclick = toggleHandsFree;
  $("#btnHomeMic").onclick = () => voice.startSingleListening();
  $("#btnChatMic").onclick = () => voice.startSingleListening();
  $("#btnVoiceStartOnce").onclick = () => voice.startSingleListening();
  $("#btnVoiceStopNow").onclick = () => voice.interruptNow("manual");
  $("#btnEmergencyStop").onclick = () => { stopActiveRun(true); toast("Stopped."); };

  const toggleMicAccess = async (nextState) => {
    const want = typeof nextState === "boolean" ? nextState : !voice.micEnabled;
    const ok = await voice.setMicEnabled(want);
    syncMicUi({ state: want ? (ok ? "allowed" : "error") : "off" });
    if (want) await refreshMicDevicesList(voice.micDeviceId);
    await saveMicPrefs();
    toast(want ? (ok ? "Microphone enabled." : "Microphone ON (Windows Speech fallback ready if browser blocks).") : "Microphone turned OFF.");
  };
  if ($("#chkUseMic")) $("#chkUseMic").onchange = (e) => toggleMicAccess(e.target.checked);
  if ($("#btnToggleMicQuick")) $("#btnToggleMicQuick").onclick = () => toggleMicAccess(!voice.micEnabled);
  if ($("#btnCheckMic")) $("#btnCheckMic").onclick = async () => {
    const btn = $("#btnCheckMic");
    btn.disabled = true;
    btn.textContent = "Checking...";
    try {
      const diag = await voice.checkMicrophone();
      await refreshMicDevicesList(voice.micDeviceId);
      const peakPct = Math.min(100, Math.round((diag.peakRms || 0) * 320));
      if ($("#micLevelVal")) $("#micLevelVal").textContent = `${peakPct}%`;
      if ($("#micMeterFill")) $("#micMeterFill").style.width = `${peakPct}%`;
      if ($("#micDiagText")) $("#micDiagText").textContent = diag.summary || "Checked.";
      syncMicUi({ state: diag.ok ? "allowed" : (voice.micEnabled ? "blocked" : "off") });
      toast(diag.ok ? "Microphone check passed!" : (diag.summary || "Microphone issue detected."));
    } finally {
      btn.disabled = false;
      btn.textContent = "Check Microphone";
    }
  };
  if ($("#btnOpenWinMic")) $("#btnOpenWinMic").onclick = async () => {
    await apiJson("/api/voice/open-mic-settings", { method: "POST" }).catch(() => {});
    toast("Opening Windows Microphone Privacy Settings...");
  };
  if ($("#btnRefreshMics")) $("#btnRefreshMics").onclick = async () => {
    if (voice.micEnabled) await voice.enableMicrophone().catch(() => {});
    const count = await refreshMicDevicesList(voice.micDeviceId);
    toast(count ? `Found ${count} microphone(s).` : "No microphones reported yet.");
  };
  if ($("#micDeviceSelect")) $("#micDeviceSelect").onchange = async (e) => {
    const opt = e.target.selectedOptions?.[0];
    const lbl = opt && e.target.value ? opt.textContent.replace(" (Direct Hardware)", "") : "";
    await voice.setMicDevice(e.target.value, lbl);
    await saveMicPrefs();
    toast(`Microphone updated: ${lbl || "System Default"}`);
  };
  if ($("#sttModeSelect")) $("#sttModeSelect").onchange = async (e) => {
    voice.setSttMode(e.target.value);
    await saveMicPrefs();
    toast(`Speech input mode: ${e.target.value}`);
  };

  $("#btnMuteToggle").onclick = () => {
    voice.setMute(!voice.muted);
    $("#btnMuteToggle").textContent = voice.muted ? "Muted" : "Audio On";
  };
  $("#chkSpeakReplies").onchange = (e) => {
    voice.enabled = e.target.checked;
    apiJson("/api/settings", { method: "POST", body: JSON.stringify({ voice_output: voice.enabled }) });
  };
  $("#voiceRateRange").oninput = (e) => {
    voice.voiceRate = Number(e.target.value);
    $("#voiceRateVal").textContent = voice.voiceRate.toFixed(2);
  };
  $("#voiceChoiceSelect").onchange = async (e) => {
    const val = e.target.value;
    voice.voiceName = val;
    if (/^[A-Za-z0-9]{15,}$/.test(val)) {
      $("#setElVoiceId").value = val;
      await apiJson("/api/voice/config", { method: "POST", body: JSON.stringify({ elevenlabs_voice_id: val }) });
    } else {
      await apiJson("/api/settings", { method: "POST", body: JSON.stringify({ voice_name: val }) });
    }
  };
  $("#btnTestVoice").onclick = () => {
    voice.unlockAudio();
    voice.speak($("#voiceTestInput").value, { emotion: "happy" });
  };

  $("#btnLofiToggle").onclick = () => {
    if (!window.LyraLofi) return;
    const st = window.LyraLofi.toggle();
    $("#btnLofiToggle").innerHTML = st.playing
      ? '<svg viewBox="0 0 24 24"><rect x="6" y="5" width="4" height="14"/><rect x="14" y="5" width="4" height="14"/></svg>'
      : '<svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z"/></svg>';
    $("#lofiTitle").textContent = st.title;
    $("#lofiSub").textContent = st.sub;
  };
  $("#btnLofiNext").onclick = () => { const st = window.LyraLofi?.next(); if (st) { $("#lofiTitle").textContent = st.title; $("#lofiSub").textContent = st.sub; } };
  $("#btnLofiPrev").onclick = () => { const st = window.LyraLofi?.prev(); if (st) { $("#lofiTitle").textContent = st.title; $("#lofiSub").textContent = st.sub; } };

  $("#btnBrowserGo").onclick = () => browserNavigate($("#browserUrlInput").value);
  $("#browserUrlInput").addEventListener("keydown", (e) => { if (e.key === "Enter") browserNavigate($("#browserUrlInput").value); });
  $("#btnBrowserReload").onclick = () => browserNavigate($("#browserUrlInput").value);
  $("#btnBrowserBack").onclick = async () => renderBrowserSnapshot(await apiJson("/api/browser/back", { method: "POST" }));
  $("#btnBrowserInspect").onclick = () => browserInspect($("#browserUrlInput").value);
  $("#btnBrowserScrollUp").onclick = async () => renderBrowserSnapshot(await apiJson("/api/browser/scroll", { method: "POST", body: JSON.stringify({ delta_y: -450 }) }));
  $("#btnBrowserScrollDown").onclick = async () => renderBrowserSnapshot(await apiJson("/api/browser/scroll", { method: "POST", body: JSON.stringify({ delta_y: 450 }) }));
  $("#btnBrowserType").onclick = async () => {
    const t = $("#browserTypeInput").value;
    if (t) renderBrowserSnapshot(await apiJson("/api/browser/type", { method: "POST", body: JSON.stringify({ text: t, selector: $("#browserSelectorInput").value, press_enter: true }) }));
  };
  $("#browserPreviewImg").onclick = async (e) => {
    const r = e.target.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const x = Math.round(((e.clientX - r.left) / r.width) * (state.lastBrowserViewport?.width || 1440));
    const y = Math.round(((e.clientY - r.top) / r.height) * (state.lastBrowserViewport?.height || 900));
    renderBrowserSnapshot(await apiJson("/api/browser/click", { method: "POST", body: JSON.stringify({ x, y }) }));
  };
  $("#btnAskLyraFixBrowser").onclick = () => {
    const rep = state.lastBrowserSnapshot || {};
    const issues = (rep.issues || []).map((i) => `- [${i.severity}] ${i.kind}: ${i.detail}`).join("\n");
    switchView("chat");
    sendChat(`Inspect and fix issues on ${rep.url || $("#browserUrlInput").value}:\n${issues || "Run browser_inspect and check console & layout."}`);
  };

  $$("[data-app-tab]").forEach((b) => (b.onclick = () => {
    const t = b.dataset.appTab;
    $$("[data-app-tab]").forEach((x) => x.classList.toggle("active", x === b));
    $$("#view-apps .subview").forEach((s) => s.classList.toggle("active", s.id === `app-${t}`));
    if (t === "ide") loadWorkspaceTree();
  }));
  $("#btnLaunchApp").onclick = () => apiJson("/api/apps/open", { method: "POST", body: JSON.stringify({ target: $("#appLaunchInput").value }) });
  $$("[data-quick-app]").forEach((b) => (b.onclick = () => apiJson("/api/apps/open", { method: "POST", body: JSON.stringify({ target: b.dataset.quickApp }) })));
  $("#btnBuildWorkflow").onclick = async () => {
    const inst = $("#wfNlInput").value.trim();
    if (!inst) return;
    await apiJson("/api/workflows/from-nl", { method: "POST", body: JSON.stringify({ instruction: inst }) });
    $("#wfNlInput").value = "";
    loadWorkflows();
  };
  $("#btnRefreshTree").onclick = loadWorkspaceTree;
  $("#btnSaveFile").onclick = async () => {
    if (state.activeFilePath) {
      await apiJson("/api/workspace/file", { method: "POST", body: JSON.stringify({ path: state.activeFilePath, content: $("#codeEditor").value }) });
      toast("File saved.");
    }
  };
  $("#btnRunTerm").onclick = async () => {
    const res = await apiJson("/api/terminal/run", { method: "POST", body: JSON.stringify({ command: $("#termCmdInput").value }) });
    $("#termOut").textContent = res.stdout || res.stderr || JSON.stringify(res);
  };
  $("#btnAddTask").onclick = async () => {
    const prompt = $("#taskPrompt").value.trim();
    if (!prompt) return;
    await apiJson("/api/tasks", { method: "POST", body: JSON.stringify({ title: $("#taskTitle").value, prompt }) });
    $("#taskPrompt").value = "";
    loadTasksAndAgents();
  };

  $$("[data-notes-tab]").forEach((b) => (b.onclick = () => {
    const t = b.dataset.notesTab;
    $$("[data-notes-tab]").forEach((x) => x.classList.toggle("active", x === b));
    $$("#view-notes .subview").forEach((s) => s.classList.toggle("active", s.id === `notes-${t}`));
  }));
  $("#btnAddMemory").onclick = async () => {
    await apiJson("/api/memory", { method: "POST", body: JSON.stringify({ scope: $("#memScope").value, title: $("#memTitle").value, content: $("#memContent").value }) });
    $("#memTitle").value = ""; $("#memContent").value = "";
    loadMemories();
  };
  $("#btnSearchMemory").onclick = () => loadMemories($("#memSearchInput").value);
  $("#btnAddLead").onclick = async () => {
    await apiJson("/api/crm/leads", { method: "POST", body: JSON.stringify({ company: $("#leadCompany").value, email: $("#leadEmail").value }) });
    $("#leadCompany").value = ""; $("#leadEmail").value = "";
    loadCrmAndGmail();
  };
  $("#btnUploadGmailSecret")?.addEventListener("click", () => $("#gmailSecretFile")?.click());
  $("#gmailSecretFile")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const raw_json = await file.text();
      await apiJson("/api/gmail/client-secret", { method: "POST", body: JSON.stringify({ raw_json }) });
      toast("Gmail OAuth secret saved. Click Connect Gmail next!");
      loadCrmAndGmail();
      loadConnectionsAndSkills();
    } catch (err) {
      toast(`Invalid OAuth JSON: ${err.message}`);
    } finally {
      e.target.value = "";
    }
  });
  $("#btnConnectGmail").onclick = async () => {
    try {
      const res = await apiJson("/api/gmail/connect", { method: "POST" });
      if (res && res.ok === false && res.error) toast(res.error);
      await loadCrmAndGmail();
      await loadConnectionsAndSkills();
    } catch (err) {
      toast(`Gmail error: ${err.message}`);
    }
  };
  $("#btnSendGmail").onclick = async () => {
    const to = $("#gmailTo").value.trim();
    if (to && confirm(`Send email to ${to}?`)) {
      await apiJson("/api/gmail/send", { method: "POST", body: JSON.stringify({ to_email: to, subject: $("#gmailSubject").value, body: $("#gmailBody").value }) });
      toast("Sent.");
    }
  };

  $("#btnSaveSettings").onclick = saveAllConfig;
  bindInstallerButtons();
  bindConnectionsAndWindowControls();

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") stopActiveRun(true);
    else if (e.key === "F11") { e.preventDefault(); toggleFullscreenMode(); }
    else if (e.altKey && e.code === "Space") { e.preventDefault(); voice.startSingleListening(); }
  });
}

function updateGreeting(now = new Date()) {
  const h = now.getHours();
  const base = h < 12 ? "Good Morning" : h < 17 ? "Good Afternoon" : "Good Evening";
  if ($("#greetTitle")) $("#greetTitle").textContent = state.userName ? `${base}, ${state.userName}` : base;
}

function startClock() {
  const tick = () => {
    const now = new Date();
    updateGreeting(now);
    $("#topDate").textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short", year: "numeric" }).toUpperCase();
    $("#topClock").textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  };
  tick();
  setInterval(tick, 15000);
}

async function init() {
  buildWaveDots();
  bindEvents();
  startClock();
  await Promise.all([loadAllConfig(), loadSessions(), checkHealth(), loadInstallStatus(), loadConnectionsAndSkills(), loadRuntimeStatus()]);
  setInterval(checkHealth, 30000);
  setInterval(loadRuntimeStatus, 15000);
}

async function loadRuntimeStatus() {
  try {
    const rt = await apiJson("/api/runtime/status");
    const deskOn = Boolean(rt.desktop?.running);
    const srvOn = Boolean(rt.server?.running);
    const curMode = rt.current_mode === "server" ? "server" : "desktop";

    $("#btnVariantDesktop")?.classList.toggle("running", deskOn);
    $("#btnVariantServer")?.classList.toggle("running", srvOn);
    $("#btnVariantDesktop")?.classList.toggle("current", curMode === "desktop");
    $("#btnVariantServer")?.classList.toggle("current", curMode === "server");

    const curBadge = $("#runtimeCurrentBadge");
    if (curBadge) {
      curBadge.textContent = curMode === "server" ? `Active: Localhost :${rt.server?.port || 8766}` : `Active: Desktop :${rt.desktop?.port || 8765}`;
    }

    const dBadge = $("#desktopRunBadge");
    const dBtn = $("#btnToggleDesktopVariant");
    if (dBadge) {
      dBadge.textContent = deskOn ? `Running :${rt.desktop?.port || 8765}` : "Offline";
      dBadge.classList.toggle("live", deskOn);
    }
    if (dBtn) dBtn.textContent = deskOn ? "Stop Desktop" : "Start Desktop";

    const sBadge = $("#serverRunBadge");
    const sBtn = $("#btnToggleServerVariant");
    const sOpen = $("#btnOpenServerUrl");
    if (sBadge) {
      sBadge.textContent = srvOn ? `Running :${rt.server?.port || 8766}` : "Offline";
      sBadge.classList.toggle("live", srvOn);
    }
    if (sBtn) sBtn.textContent = srvOn ? "Stop Server" : "Start Server";
    if (sOpen) sOpen.style.display = srvOn ? "inline-flex" : "none";
  } catch {}
}

async function handleRuntimeToggle(variant, action = "toggle") {
  try {
    const res = await apiJson("/api/runtime/toggle", {
      method: "POST",
      body: JSON.stringify({ variant, action }),
    });
    const label = variant === "server" ? "Localhost Server (:8766)" : "Desktop App (:8765)";
    if (res.action === "starting") toast(`Starting ${label}...`);
    else if (res.action === "already_running") toast(`${label} is online — opening now.`);
    else if (res.action === "stopping") toast(`Stopping ${label}...`);
    else toast(`${label} stopped.`);
    setTimeout(loadRuntimeStatus, 800);
    setTimeout(loadRuntimeStatus, 3200);
  } catch (e) {
    toast(`Variant toggle error: ${e.message}`);
  }
}

function toggleFullscreenMode() {
  if (window.pywebview?.api?.toggle_fullscreen) {
    window.pywebview.api.toggle_fullscreen().catch(() => {});
    return;
  }
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen?.().catch(() => {});
  } else {
    document.exitFullscreen?.().catch(() => {});
  }
}

function syncDesktopBridgeState() {
  const isDesk = Boolean(window.pywebview?.api);
  document.body.classList.toggle("desktop-app", isDesk);
}

async function loadConnectionsAndSkills() {
  try {
    const [connRes, skRes] = await Promise.all([
      apiJson("/api/connections"),
      apiJson("/api/skills"),
    ]);
    const conns = connRes.connections || {};
    const grid = $("#connectionsGrid");
    if (grid) {
      grid.innerHTML = "";
      const items = [
        ["freellmapi", conns.freellmapi, conns.freellmapi?.connected ? `${conns.freellmapi.models_count} models · ${conns.freellmapi.base_url}` : (conns.freellmapi?.has_key ? `API key rejected / Offline at ${conns.freellmapi?.base_url || "31415"} (Update API Key above)` : `${conns.freellmapi?.base_url || "Offline"} (Click Launch FreeLLMAPI)`)],
        ["elevenlabs", conns.elevenlabs, `${conns.elevenlabs?.voice_name || "Default"} (${conns.elevenlabs?.model_id || "flash"})`],
        ["gmail", conns.gmail, conns.gmail?.connected ? conns.gmail.email : (conns.gmail?.has_client_secret ? "OAuth JSON loaded — connect in Notes" : "Upload OAuth JSON in Notes -> CRM & Gmail")],
        ["browser", conns.browser, conns.browser?.chromium_path ? "Chromium Inspector ready" : "Playwright fallback ready"],
        ["windows_desktop", conns.windows_desktop, conns.windows_desktop?.workspace || "Dynamic user workspace"],
      ];
      for (const [, info, sub] of items) {
        if (!info) continue;
        const row = document.createElement("div");
        row.className = "conn-row";
        const left = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = info.name;
        const detail = document.createElement("small");
        detail.textContent = sub;
        left.append(title, detail);
        const pill = document.createElement("span");
        pill.className = `tag-pill${info.connected ? " live" : ""}`;
        pill.textContent = info.connected ? "Connected" : "Standby";
        row.append(left, pill);
        grid.appendChild(row);
      }
    }

    const skWrap = $("#skillsToggleList");
    if (skWrap) {
      skWrap.innerHTML = "";
      for (const sk of skRes.skills || []) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `skill-pill${sk.enabled ? " active" : ""}`;
        btn.textContent = sk.name;
        btn.title = sk.description || "";
        btn.onclick = async () => {
          const nextState = !btn.classList.contains("active");
          await apiJson(`/api/skills/${encodeURIComponent(sk.id)}`, {
            method: "POST",
            body: JSON.stringify({ enabled: nextState }),
          });
          btn.classList.toggle("active", nextState);
          toast(`${sk.name}: ${nextState ? "Enabled" : "Muted"}`);
        };
        skWrap.appendChild(btn);
      }
    }
  } catch {}
}

function bindConnectionsAndWindowControls() {
  syncDesktopBridgeState();
  window.addEventListener("pywebviewready", syncDesktopBridgeState);

  $("#btnWinMin")?.addEventListener("click", () => window.pywebview?.api?.minimize?.());
  $("#btnWinMax")?.addEventListener("click", () => window.pywebview?.api?.toggle_maximize?.());
  $("#btnWinFullscreen")?.addEventListener("click", toggleFullscreenMode);
  $("#btnWinClose")?.addEventListener("click", () => window.pywebview?.api?.close?.());

  $("#btnVariantDesktop")?.addEventListener("click", () => handleRuntimeToggle("desktop", "start"));
  $("#btnVariantServer")?.addEventListener("click", () => handleRuntimeToggle("server", "open"));
  $("#btnToggleDesktopVariant")?.addEventListener("click", () => handleRuntimeToggle("desktop", "toggle"));
  $("#btnToggleServerVariant")?.addEventListener("click", () => handleRuntimeToggle("server", "toggle"));
  $("#btnOpenServerUrl")?.addEventListener("click", () => handleRuntimeToggle("server", "open"));

  $("#hudTopbar")?.addEventListener("dblclick", (e) => {
    if (e.target.closest("button, input, select, .online-pill, .quality-switch")) return;
    if (window.pywebview?.api?.toggle_maximize) {
      window.pywebview.api.toggle_maximize().catch(() => {});
    } else {
      toggleFullscreenMode();
    }
  });

  $("#btnRefreshConnections")?.addEventListener("click", () => {
    loadConnectionsAndSkills();
    checkHealth();
    toast("Connections refreshed.");
  });

  $("#btnSetupFreellmapi")?.addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/connections/freellmapi/launch", { method: "POST" });
      toast(res.message || "Starting FreeLLMAPI...");
      setTimeout(() => { checkHealth(); loadConnectionsAndSkills(); }, 3500);
    } catch (e) {
      toast(`FreeLLMAPI setup error: ${e.message}`);
    }
  });

  $("#btnRunEvalCheck")?.addEventListener("click", async () => {
    try {
      const ev = await apiJson("/api/evals/run");
      const badge = $("#evalScoreBadge");
      if (badge) {
        badge.textContent = ev.all_offline_checks_passed ? "Eval: PASS" : "Eval: CHECK";
        badge.classList.toggle("live", Boolean(ev.all_offline_checks_passed));
      }
      toast(ev.all_offline_checks_passed ? "All AI evaluation checks passed!" : "Eval finished with warnings.");
    } catch (e) {
      toast(`Eval failed: ${e.message}`);
    }
  });
}

async function loadInstallStatus() {
  try {
    const st = await apiJson("/api/install/status");
    const badge = $("#installStatusBadge");
    const txt = $("#installStatusText");
    if (badge) {
      badge.textContent = st.installed ? "Installed on PC" : "Portable Mode";
      badge.classList.toggle("live", Boolean(st.installed));
    }
    if (txt) {
      const exeNote = st.dist_exe_exists ? `Standalone Lyra.exe (${st.dist_exe_size_mb} MB) ready` : "Python desktop launcher ready";
      txt.textContent = st.installed
        ? `${exeNote} · Installed at ${st.install_dir}`
        : `${exeNote} · Click "Install LYRA on PC" or drop Install_LYRA_AI.bat into Antigravity.`;
    }
    if ($("#chkRunAtStartup")) $("#chkRunAtStartup").checked = Boolean(st.startup_shortcut_exists);
  } catch {}
}

function bindInstallerButtons() {
  $("#btnInstallPc")?.addEventListener("click", async () => {
    const btn = $("#btnInstallPc");
    btn.disabled = true;
    btn.textContent = "Installing...";
    try {
      const res = await apiJson("/api/install/pc", {
        method: "POST",
        body: JSON.stringify({ run_at_startup: Boolean($("#chkRunAtStartup")?.checked) }),
      });
      if (res.ok) {
        toast("Installed LYRA to PC (Desktop & Start Menu shortcuts added)!");
      } else {
        toast(`Install failed: ${res.error || "Unknown error"}`);
      }
      await loadInstallStatus();
    } catch (e) {
      toast(`Install error: ${e.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Install LYRA on PC (Desktop + Start Menu)";
    }
  });

  $("#btnDownloadInstaller")?.addEventListener("click", () => {
    window.location.href = "/api/install/download";
    toast("Downloading Install_LYRA_AI.bat...");
  });

  $("#btnUpdateGithub")?.addEventListener("click", async () => {
    const btn = $("#btnUpdateGithub");
    btn.disabled = true;
    btn.textContent = "Checking GitHub...";
    try {
      const info = await apiJson("/api/install/check-update");
      if (!info.ok) {
        toast(`Update check failed: ${info.error || "offline"}`);
        return;
      }
      const promptMsg = info.update_available
        ? `LYRA ${info.latest_tag} (${info.setup_size_mb} MB) is available (current v${info.current_version}). Download and run LYRA_Setup.exe updater now?`
        : `You have LYRA v${info.current_version} (latest on GitHub: ${info.latest_tag}). Re-download & repair via LYRA_Setup.exe?`;
      if (!confirm(promptMsg)) return;
      btn.textContent = "Downloading Update...";
      const res = await apiJson("/api/install/update", { method: "POST" });
      toast(res.ok ? `Launching ${res.target_tag} updater...` : `Update error: ${res.error}`);
    } catch (e) {
      toast(`Update error: ${e.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Check / Update from GitHub";
    }
  });

  $("#btnSaveInstallerDesktop")?.addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/install/export-bat", { method: "POST" });
      toast(res.ok ? `Saved ${res.path}` : "Could not export installer");
    } catch (e) {
      toast(`Export error: ${e.message}`);
    }
  });

  $("#btnUninstallPc")?.addEventListener("click", async () => {
    try {
      await apiJson("/api/install/uninstall", { method: "POST" });
      toast("Removed LYRA Windows shortcuts.");
      await loadInstallStatus();
    } catch (e) {
      toast(`Uninstall error: ${e.message}`);
    }
  });
}

init().catch((e) => console.error(e));
