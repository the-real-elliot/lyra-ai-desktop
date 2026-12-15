/**
 * LYRA Multi-Device Voice Engine
 * - Glitch-free native <audio> playback with synchronous mobile/desktop gesture unlock
 * - Explicit Use/Allow Microphone toggle, device selection, RMS meter, and hardware diagnostics
 * - Seamless Browser WebSpeech + automatic Windows Native Speech (/api/voice/listen) fallback
 */

export class LyraVoiceEngine {
  constructor(opts = {}) {
    this.onStateChange = opts.onStateChange || (() => {});
    this.onTranscript = opts.onTranscript || (() => {});
    this.onFinalSpeech = opts.onFinalSpeech || (() => {});
    this.onInterrupt = opts.onInterrupt || (() => {});
    this.onAudioLevel = opts.onAudioLevel || (() => {});
    this.onPlaybackEnd = opts.onPlaybackEnd || (() => {});
    this.onMicStatus = opts.onMicStatus || (() => {});
    this.onError = opts.onError || (() => {});

    this.enabled = opts.enabled !== false;
    this.micEnabled = opts.micEnabled !== false;
    this.micDeviceId = opts.micDeviceId || "";
    this.micDeviceLabel = opts.micDeviceLabel || "";
    this.sttMode = opts.sttMode || "auto"; // auto | browser | windows
    this.alwaysListen = Boolean(opts.alwaysListen);
    this.bargeInEnabled = opts.bargeInEnabled !== false;
    this.voiceProfile = opts.voiceProfile || "cute";
    this.voiceName = opts.voiceName || "";
    this.voiceRate = Number(opts.voiceRate || 1.0);
    this.voicePitch = Number(opts.voicePitch || 1.0);

    this.state = "idle"; // idle | listening | thinking | speaking | paused
    this.muted = false;

    this._audioEl = new Audio();
    this._audioEl.preload = "auto";
    this._audioEl.setAttribute("playsinline", "");
    this._audioUnlocked = false;
    this._currentBlobUrl = null;
    this._speechAbort = null;
    this._utteranceSeq = 0;
    this._isSpeaking = false;
    this._pulseTimer = null;
    this._bargeHits = 0;

    this._micStream = null;
    this._micCtx = null;
    this._micAnalyser = null;
    this._micData = null;
    this._lastMicLabel = "";
    this._lastMicRms = 0;

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    this._SpeechRecognition = SR || null;
    this._rec = null;
    this._recActive = false;
    this._recErrorCount = 0;
    this._fatalRecError = false;
    this._manualAbort = false;
    this._winListening = false;
    this._winAbortCtrl = null;
    this._mediaRecorder = null;
    this._browserListening = false;
    this._browserAbortCtrl = null;
    this._restartTimer = null;

    if ("speechSynthesis" in window && window.speechSynthesis) {
      try { window.speechSynthesis.getVoices(); } catch {}
    }
  }

  _setState(nextState, detail = "") {
    if (this.state !== nextState || detail) {
      this.state = nextState;
      this.onStateChange(nextState, detail);
    }
  }

  _startLevelPulse() {
    if (this._pulseTimer) clearInterval(this._pulseTimer);
    let phase = 0;
    this._pulseTimer = setInterval(() => {
      let micRms = 0;
      if (this._micAnalyser && this._micData) {
        this._micAnalyser.getByteTimeDomainData(this._micData);
        let sum = 0;
        for (let i = 0; i < this._micData.length; i++) {
          const n = (this._micData[i] - 128) / 128;
          sum += n * n;
        }
        micRms = Math.sqrt(sum / this._micData.length);
        this._lastMicRms = micRms;
        if (this._isSpeaking && this.bargeInEnabled && this.micEnabled && (this.alwaysListen || this._recActive || this._micStream)) {
          if (micRms > 0.13) {
            this._bargeHits += 1;
            if (this._bargeHits >= 3) {
              this._bargeHits = 0;
              this.interruptNow("barge-in");
              return;
            }
          } else {
            this._bargeHits = 0;
          }
        }
      } else {
        this._lastMicRms = 0;
      }

      let ttsLvl = 0;
      if (this._isSpeaking) {
        phase += 0.35;
        ttsLvl = 0.25 + Math.abs(Math.sin(phase) * 0.45) + Math.abs(Math.cos(phase * 1.7) * 0.2);
      }
      this.onAudioLevel(micRms, ttsLvl);
      if (!this._isSpeaking && !this._micStream) {
        clearInterval(this._pulseTimer);
        this._pulseTimer = null;
        this.onAudioLevel(0, 0);
      }
    }, 55);
  }

  unlockAudio() {
    if (this._audioUnlocked) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC && (!this._micCtx || this._micCtx.state === "suspended")) {
        this._micCtx = this._micCtx || new AC();
        this._micCtx.resume?.().catch(() => {});
      }
      this._audioEl.muted = true;
      this._audioEl.src = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";
      const p = this._audioEl.play();
      if (p && typeof p.then === "function") {
        p.then(() => {
          this._audioEl.pause();
          this._audioEl.muted = false;
          this._audioEl.removeAttribute("src");
          this._audioUnlocked = true;
        }).catch(() => { this._audioEl.muted = false; });
      }
    } catch {}
  }

  async setMicEnabled(enabled) {
    this.micEnabled = Boolean(enabled);
    if (!this.micEnabled) {
      this.disableMicrophone();
      this.onMicStatus({ state: "off", label: "Mic Off" });
      return false;
    }
    this._fatalRecError = false;
    this._recErrorCount = 0;
    const ok = await this.enableMicrophone();
    this.onMicStatus({ state: ok ? "allowed" : "error", label: this._lastMicLabel || (ok ? "Allowed" : "Blocked") });
    return ok;
  }

  async setMicDevice(deviceId, label = "") {
    this.micDeviceId = deviceId || "";
    if (label) this.micDeviceLabel = label;
    else if (!deviceId) this.micDeviceLabel = "";
    const wasActive = Boolean(this._micStream);
    this._releaseMicStream();
    if (wasActive && this.micEnabled && !this.micDeviceId.startsWith("winmm:")) {
      return await this.enableMicrophone();
    }
    return true;
  }

  setSttMode(mode) {
    this.sttMode = mode || "auto";
    this._fatalRecError = false;
    this._recErrorCount = 0;
  }

  _releaseMicStream() {
    if (this._micStream) {
      try { this._micStream.getTracks().forEach((t) => t.stop()); } catch {}
      this._micStream = null;
    }
    this._micAnalyser = null;
    this._micData = null;
  }

  async listMicDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
    try {
      const devs = await navigator.mediaDevices.enumerateDevices();
      return devs
        .filter((d) => d.kind === "audioinput")
        .map((d, idx) => ({
          deviceId: d.deviceId,
          label: d.label || `Microphone ${idx + 1}`,
        }));
    } catch {
      return [];
    }
  }

  async enableMicrophone() {
    if (!this.micEnabled) {
      this.onError("Microphone is turned off. Turn ON 'Use Microphone' first.");
      this.onMicStatus({ state: "off", label: "Mic Off" });
      return false;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.onMicStatus({ state: "unavailable", label: "Use localhost or HTTPS for browser mic" });
      return false;
    }
    if (this._micStream) {
      const tracks = this._micStream.getAudioTracks();
      if (tracks.length && tracks[0].readyState === "live") return true;
      this._releaseMicStream();
    }

    const baseConstraints = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
    const useExact = this.micDeviceId && !this.micDeviceId.startsWith("winmm:");
    const attempts = useExact
      ? [
          { audio: { ...baseConstraints, deviceId: { exact: this.micDeviceId } } },
          { audio: { ...baseConstraints, deviceId: { ideal: this.micDeviceId } } },
          { audio: baseConstraints },
          { audio: true },
        ]
      : [{ audio: baseConstraints }, { audio: true }];

    try {
      let stream = null;
      let lastErr = null;
      for (const constraints of attempts) {
        try {
          stream = await navigator.mediaDevices.getUserMedia(constraints);
          break;
        } catch (err) {
          lastErr = err;
        }
      }
      if (!stream) throw lastErr || new Error("Microphone access unavailable.");
      this._micStream = stream;

      const track = this._micStream.getAudioTracks()[0];
      this._lastMicLabel = track?.label || "Default Microphone";

      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        if (!this._micCtx || this._micCtx.state === "closed") this._micCtx = new AC();
        if (this._micCtx.state === "suspended") await this._micCtx.resume().catch(() => {});
        const src = this._micCtx.createMediaStreamSource(this._micStream);
        this._micAnalyser = this._micCtx.createAnalyser();
        this._micAnalyser.fftSize = 256;
        this._micData = new Uint8Array(this._micAnalyser.fftSize);
        src.connect(this._micAnalyser);
      }
      this._startLevelPulse();
      this.onMicStatus({ state: "allowed", label: this._lastMicLabel });
      return true;
    } catch (err) {
      const name = err?.name || "";
      const msg =
        name === "NotAllowedError" || name === "PermissionDeniedError"
          ? "Microphone permission denied. Allow microphone access in Windows Privacy or browser bar."
          : name === "NotFoundError"
          ? "No microphone device detected. Plug in a mic or check Windows Sound settings."
          : name === "NotReadableError"
          ? "Microphone is currently locked by another application."
          : `Microphone error: ${err?.message || err}`;
      this.onError(msg);
      this.onMicStatus({ state: "blocked", label: msg });
      return false;
    }
  }

  disableMicrophone() {
    this.alwaysListen = false;
    this.stopListening();
    this._releaseMicStream();
    if (!this._isSpeaking) this._setState("idle");
  }

  async checkMicrophone() {
    let permState = "unknown";
    try {
      if (navigator.permissions?.query) {
        const p = await navigator.permissions.query({ name: "microphone" });
        permState = p.state || "unknown";
      }
    } catch {}

    const q = new URLSearchParams({
      probe: this.micEnabled ? "1" : "0",
      device_id: this.micDeviceId || "",
      device_label: this.micDeviceLabel || "",
    });
    let backendStatus = {};
    try {
      const r = await fetch(`/api/voice/mic-status?${q.toString()}`);
      if (r.ok) backendStatus = await r.json();
    } catch {}

    if (!this.micEnabled) {
      return {
        ok: false,
        permission: permState,
        osMicAllowed: backendStatus.os_mic_allowed !== false,
        nativeStt: Boolean(backendStatus.native_stt_ready),
        browserStt: Boolean(this._SpeechRecognition),
        devices: await this.listMicDevices(),
        captureDevices: backendStatus.capture_devices || [],
        peakRms: 0,
        summary: "Microphone toggle is OFF. Enable 'Use Microphone (Allow)' to activate.",
      };
    }

    const capOk = await this.enableMicrophone();
    const devices = await this.listMicDevices();
    let peakRms = Number(backendStatus.peak_rms || 0);
    if (capOk) {
      for (let i = 0; i < 8; i++) {
        await new Promise((r) => setTimeout(r, 45));
        if (this._lastMicRms > peakRms) peakRms = this._lastMicRms;
      }
    }

    const osAllowed = backendStatus.os_mic_allowed !== false;
    const nativeStt = Boolean(backendStatus.native_stt_ready);
    const browserStt = Boolean(this._SpeechRecognition);
    const activeDev = backendStatus.active_device || this.micDeviceLabel || this._lastMicLabel || devices[0]?.label || "System Default";
    const peakPct = Math.min(100, Math.round((peakRms || 0) * 320));
    let summary = "";
    if (!osAllowed) {
      summary = "Blocked by Windows Privacy Settings. Click 'Windows Privacy' and allow microphone access.";
    } else if (!capOk && !nativeStt) {
      summary = "Browser mic blocked and native Windows speech recognizer unavailable.";
    } else if (!capOk && nativeStt) {
      summary = `Direct Hardware Mic ready (${activeDev} · peak ${peakPct}%) via ${backendStatus.recognizer || "Windows STT"}.`;
    } else if (!devices.length && !(backendStatus.capture_devices || []).length) {
      summary = "No audio input device detected on PC.";
    } else {
      const sttDesc = backendStatus.scribe_ready ? "ElevenLabs Scribe AI + WebSpeech ready" : nativeStt ? "Browser WebSpeech + Windows Speech ready" : "Hardware mic ready";
      summary = `Mic OK (${activeDev} · peak ${peakPct}%) · ${sttDesc}.`;
    }

    return {
      ok: (capOk || nativeStt) && osAllowed,
      permission: permState,
      osMicAllowed: osAllowed,
      nativeStt,
      browserStt,
      activeLabel: activeDev,
      devices,
      captureDevices: backendStatus.capture_devices || [],
      peakRms,
      backendDevices: backendStatus.devices || [],
      summary,
    };
  }

  _isRemoteClient() {
    const h = (window.location.hostname || "").toLowerCase();
    return Boolean(h && h !== "127.0.0.1" && h !== "localhost" && h !== "[::1]");
  }

  _useDirectBackendCapture() {
    if (this.sttMode === "windows") return true;
    if (this.sttMode === "browser") return false;
    // Desktop WebView2 (Lyra.exe) lacks Google WebSpeech cloud servers; direct WinMM + Scribe has 0ms lag
    if (Boolean(window.pywebview?.api)) return true;
    if (!this._isRemoteClient() && this.micDeviceId && this.micDeviceId.startsWith("winmm:")) return true;
    if (!this._SpeechRecognition) return true;
    return false;
  }

  _blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onloadend = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Audio encoding error"));
      reader.readAsDataURL(blob);
    });
  }

  async _listenViaBrowserRecorder() {
    if (!this.micEnabled || this._browserListening || this.muted || this._isSpeaking) return false;
    const capOk = await this.enableMicrophone();
    if (!capOk || !this._micStream || typeof MediaRecorder === "undefined") {
      if (!this._isRemoteClient() && this.sttMode !== "browser") {
        return await this._listenViaWindowsBackend();
      }
      this._setState("idle");
      return false;
    }

    this._manualAbort = false;
    this._browserListening = true;
    const devLabel = this.micDeviceLabel || this._lastMicLabel || "Device Microphone";
    this._setState("listening", devLabel);
    this.onTranscript(`Listening (${devLabel})... speak clearly.`, false);

    const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus", "audio/ogg"];
    let chosenMime = "";
    for (const m of mimeCandidates) {
      if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) {
        chosenMime = m;
        break;
      }
    }

    let rec;
    try {
      rec = chosenMime ? new MediaRecorder(this._micStream, { mimeType: chosenMime }) : new MediaRecorder(this._micStream);
    } catch {
      this._browserListening = false;
      if (!this._isRemoteClient()) return await this._listenViaWindowsBackend();
      this._setState("idle");
      return false;
    }
    this._mediaRecorder = rec;

    const chunks = [];
    let speechStarted = false;
    let maxRms = 0;
    let silentTicks = 0;
    const noiseSamples = [];
    const startedAt = performance.now();

    const audioBlob = await new Promise((resolve) => {
      let stopped = false;
      const finishStop = () => {
        if (stopped) return;
        stopped = true;
        clearInterval(vadTimer);
        if (rec.state !== "inactive") {
          try { rec.stop(); } catch {}
        }
      };

      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunks.push(ev.data);
      };
      rec.onstop = () => {
        clearInterval(vadTimer);
        resolve(new Blob(chunks, { type: rec.mimeType || chosenMime || "audio/webm" }));
      };

      const vadTimer = setInterval(() => {
        if (this._manualAbort || this.muted || !this.micEnabled || !this._browserListening) {
          finishStop();
          return;
        }
        const rms = this._lastMicRms || 0;
        if (rms > maxRms) maxRms = rms;
        if (noiseSamples.length < 3) noiseSamples.push(rms);
        const floor = noiseSamples.reduce((a, b) => a + b, 0) / Math.max(1, noiseSamples.length);
        const thresh = Math.max(0.011, Math.min(0.055, floor * 2.15));
        const elapsed = performance.now() - startedAt;

        if (!speechStarted) {
          if (rms >= thresh) {
            speechStarted = true;
            silentTicks = 0;
          } else if (elapsed > 7500) {
            finishStop();
          }
        } else {
          if (rms < Math.max(0.007, thresh * 0.72)) {
            silentTicks += 1;
            if (silentTicks >= 11) finishStop();
          } else {
            silentTicks = 0;
          }
          if (elapsed > 12500) finishStop();
        }
      }, 90);

      try {
        rec.start(160);
      } catch {
        clearInterval(vadTimer);
        resolve(null);
      }
    });

    this._mediaRecorder = null;
    this._browserListening = false;
    if (this._manualAbort || !audioBlob || audioBlob.size < 450 || maxRms < 0.004) {
      if (!this._manualAbort && !this._isSpeaking) {
        this.onTranscript("No speech heard — tap Mic and speak clearly.", false);
        if (this.alwaysListen && !this.muted && this.micEnabled) {
          this._restartTimer = setTimeout(() => this._listenViaBrowserRecorder(), 380);
          return false;
        }
        this._setState("idle");
      }
      return false;
    }

    try {
      const dataUrl = await this._blobToBase64(audioBlob);
      const mime = audioBlob.type || "audio/webm";
      const ext = mime.includes("mp4") ? "mp4" : mime.includes("ogg") ? "ogg" : mime.includes("wav") ? "wav" : "webm";
      const ac = new AbortController();
      this._browserAbortCtrl = ac;
      const res = await fetch("/api/voice/transcribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ac.signal,
        body: JSON.stringify({ audio_b64: dataUrl, mime_type: mime, filename: `browser_mic.${ext}` }),
      });
      this._browserAbortCtrl = null;
      const data = await res.json().catch(() => ({}));
      if (data.ok && data.text) {
        this.onTranscript(data.text, true);
        this.onFinalSpeech(data.text);
        if (this.alwaysListen && !this.muted && this.micEnabled && !this._manualAbort) {
          this._restartTimer = setTimeout(() => this._listenViaBrowserRecorder(), 350);
        } else if (!this._isSpeaking) {
          this._setState("idle");
        }
        return true;
      }
      this.onTranscript(data.error || "No clear speech detected.", false);
      if (this.alwaysListen && !this.muted && this.micEnabled && !this._manualAbort) {
        this._restartTimer = setTimeout(() => this._listenViaBrowserRecorder(), 420);
      } else if (!this._isSpeaking) {
        this._setState("idle");
      }
      return false;
    } catch (err) {
      this._browserAbortCtrl = null;
      if (err?.name !== "AbortError" && !this._manualAbort) {
        this.onError(`Mic upload error: ${err?.message || err}`);
      }
      if (!this._isSpeaking) this._setState("idle");
      return false;
    }
  }

  async _listenAutoFallback() {
    if (this.sttMode === "windows") return await this._listenViaWindowsBackend();
    if (Boolean(window.pywebview?.api)) return await this._listenViaWindowsBackend();
    if (this._isRemoteClient() || (this.micDeviceId && !this.micDeviceId.startsWith("winmm:"))) {
      return await this._listenViaBrowserRecorder();
    }
    return await this._listenViaWindowsBackend();
  }

  async _listenViaWindowsBackend() {
    if (!this.micEnabled || this._winListening || this.muted || this._isSpeaking) return false;
    this._manualAbort = false;
    this._winListening = true;
    const devLabel = this.micDeviceLabel || this._lastMicLabel || "Microphone";
    this._setState("listening", devLabel);
    this.onTranscript(`Listening (${devLabel})... speak naturally.`, false);

    const ac = new AbortController();
    this._winAbortCtrl = ac;
    try {
      const res = await fetch("/api/voice/listen", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ac.signal,
        body: JSON.stringify({
          timeout_sec: 9,
          device_id: this.micDeviceId || "",
          device_label: this.micDeviceLabel || "",
        }),
      });
      const data = await res.json().catch(() => ({}));
      this._winListening = false;
      this._winAbortCtrl = null;
      if (data.peak_rms) this.onAudioLevel(Number(data.peak_rms), 0);

      if (data.ok && data.text) {
        this.onTranscript(data.text, true);
        this.onFinalSpeech(data.text);
        if (this.alwaysListen && !this.muted && this.micEnabled && !this._manualAbort) {
          this._restartTimer = setTimeout(() => this._listenViaWindowsBackend(), 320);
        } else if (!this._isSpeaking) {
          this._setState("idle");
        }
        return true;
      }

      if (data.cancelled || this._manualAbort) {
        if (!this._isSpeaking) this._setState("idle");
        return false;
      }

      const errMsg = String(data.error || "");
      const isQuiet = errMsg.includes("No speech");
      if (errMsg && !isQuiet) {
        this.onError(`Mic: ${errMsg}`);
      } else {
        this.onTranscript(errMsg || "No speech heard — tap Mic and speak clearly.", false);
      }

      if (this.alwaysListen && !this.muted && this.micEnabled && (isQuiet || !errMsg)) {
        this._restartTimer = setTimeout(() => this._listenViaWindowsBackend(), 380);
      } else {
        if (this.alwaysListen && errMsg && !isQuiet) this.alwaysListen = false;
        if (!this._isSpeaking) this._setState("idle");
      }
      return false;
    } catch (err) {
      this._winListening = false;
      this._winAbortCtrl = null;
      if (err?.name !== "AbortError" && !this._manualAbort) {
        this.onError(`Mic backend error: ${err?.message || err}`);
      }
      if (!this._isSpeaking) this._setState("idle");
      return false;
    }
  }

  async startAlwaysListening() {
    this.unlockAudio();
    if (!this.micEnabled) {
      this.onError("Microphone is OFF — toggle 'Use Microphone (Allow)' in Voice tab first.");
      return false;
    }
    this._manualAbort = false;
    this.alwaysListen = true;
    this._fatalRecError = false;
    this._recErrorCount = 0;

    if (this._useDirectBackendCapture()) {
      await this._listenAutoFallback();
      return this.alwaysListen;
    }

    const ok = await this.enableMicrophone();
    if (!ok) {
      if (this.sttMode === "auto") {
        await this._listenAutoFallback();
        return this.alwaysListen;
      }
      this.alwaysListen = false;
      this._setState("idle");
      return false;
    }
    this._startSpeechRecognition();
    if (!this._isSpeaking) this._setState("listening");
    return true;
  }

  stopAlwaysListening() {
    this.alwaysListen = false;
    this._manualAbort = true;
    this.stopListening();
    if (!this._isSpeaking) this._setState("idle");
  }

  async startSingleListening() {
    this.unlockAudio();
    if (!this.micEnabled) {
      this.onError("Microphone is OFF — turn ON 'Use Microphone (Allow)' in the Voice tab.");
      return false;
    }
    this._manualAbort = false;
    this._fatalRecError = false;
    this._recErrorCount = 0;

    if (this._useDirectBackendCapture()) {
      return await this._listenAutoFallback();
    }

    const ok = await this.enableMicrophone();
    if (!ok) {
      if (this.sttMode === "auto") return await this._listenAutoFallback();
      this._setState("idle");
      return false;
    }
    this._startSpeechRecognition();
    if (!this._isSpeaking) this._setState("listening");
    return true;
  }

  stopListening() {
    if (this._restartTimer) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }
    this._manualAbort = true;
    if (this._browserListening) {
      this._browserListening = false;
      if (this._mediaRecorder && this._mediaRecorder.state !== "inactive") {
        try { this._mediaRecorder.stop(); } catch {}
      }
      this._mediaRecorder = null;
      if (this._browserAbortCtrl) {
        try { this._browserAbortCtrl.abort(); } catch {}
        this._browserAbortCtrl = null;
      }
    }
    if (this._winListening) {
      this._winListening = false;
      if (this._winAbortCtrl) {
        try { this._winAbortCtrl.abort(); } catch {}
        this._winAbortCtrl = null;
      }
      fetch("/api/voice/listen/stop", { method: "POST", keepalive: true }).catch(() => {});
    }
    if (this._rec) {
      try {
        this._rec.onend = null;
        this._rec.stop();
      } catch {}
      this._rec = null;
    }
    this._recActive = false;
  }

  _startSpeechRecognition() {
    if (!this.micEnabled || this.muted || this._isSpeaking) return;
    if (this._useDirectBackendCapture() || this._fatalRecError) {
      if (this.sttMode !== "browser") {
        this._listenAutoFallback();
      } else {
        this.onError("Browser SpeechRecognition unavailable here.");
        this._setState("idle");
      }
      return;
    }
    if (this._recActive) return;

    const rec = new this._SpeechRecognition();
    rec.lang = "en-US";
    rec.continuous = this.alwaysListen;
    rec.interimResults = true;
    rec.maxAlternatives = 1;

    let gotResult = false;
    let lastInterim = "";
    rec.onresult = (event) => {
      if (this.muted || this._isSpeaking || !this.micEnabled) return;
      this._recErrorCount = 0;
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const r = event.results[i];
        const t = (r[0]?.transcript || "").trim();
        if (!t) continue;
        if (r.isFinal) finalChunk += (finalChunk ? " " : "") + t;
        else interim += (interim ? " " : "") + t;
      }
      if (interim) {
        lastInterim = interim;
        this.onTranscript(interim, false);
      }
      if (finalChunk) {
        gotResult = true;
        lastInterim = "";
        this.onTranscript(finalChunk, true);
        if (!this.alwaysListen) this.stopListening();
        this.onFinalSpeech(finalChunk);
      }
    };

    rec.onerror = (ev) => {
      const code = ev?.error || "";
      this._recErrorCount += 1;
      if (code === "not-allowed" || code === "service-not-allowed") {
        this._fatalRecError = true;
        this.stopListening();
        this._manualAbort = false;
        if (this.sttMode === "auto") {
          this.onTranscript("Switching to Direct Mic (Scribe AI)...", false);
          this._listenAutoFallback();
        } else {
          this.alwaysListen = false;
          this.onError("Microphone permission denied by browser.");
          this._setState("idle");
        }
        return;
      }
      if (code === "network" || code === "audio-capture" || (code === "no-speech" && !this.alwaysListen && this.sttMode === "auto")) {
        this._recActive = false;
        this._rec = null;
        if (this.sttMode === "auto") {
          if (code === "network" || code === "audio-capture") this._fatalRecError = true;
          this.onTranscript("Using Direct Hardware Mic (Scribe AI)...", false);
          if (code === "audio-capture") this._releaseMicStream();
          this._listenAutoFallback();
        } else {
          this.alwaysListen = false;
          this.onError(`Mic error (${code}). Try 'Check Microphone' or Auto / Direct Hardware Mic mode.`);
          this._setState("idle");
        }
      }
    };

    rec.onend = () => {
      this._recActive = false;
      this._rec = null;
      if (this._winListening || this._browserListening || this._fatalRecError) return;
      if (!gotResult && lastInterim.trim().length >= 2 && !this._manualAbort && !this.muted && this.micEnabled) {
        const recovered = lastInterim.trim();
        gotResult = true;
        lastInterim = "";
        this.onTranscript(recovered, true);
        this.onFinalSpeech(recovered);
        return;
      }
      if (this.alwaysListen && !this.muted && !this._isSpeaking && this.micEnabled && this._recErrorCount < 3) {
        this._restartTimer = setTimeout(() => this._startSpeechRecognition(), 320);
      } else if (!this._isSpeaking) {
        if (!gotResult) this.onTranscript("Ready — press Mic or Alt + Space to talk.", false);
        this._setState("idle");
      }
    };

    try {
      rec.start();
      this._rec = rec;
      this._recActive = true;
    } catch {
      this._recActive = false;
      if (this.sttMode !== "browser") {
        this._listenAutoFallback();
      } else {
        this._setState("idle");
      }
    }
  }

  interruptNow(reason = "manual") {
    this._utteranceSeq += 1;
    this._isSpeaking = false;
    this._bargeHits = 0;

    if (this._speechAbort) {
      try { this._speechAbort.abort(); } catch {}
      this._speechAbort = null;
    }

    try {
      this._audioEl.pause();
      this._audioEl.currentTime = 0;
      this._audioEl.removeAttribute("src");
    } catch {}

    if (this._currentBlobUrl) {
      URL.revokeObjectURL(this._currentBlobUrl);
      this._currentBlobUrl = null;
    }

    if ("speechSynthesis" in window) {
      try { window.speechSynthesis.cancel(); } catch {}
    }

    fetch("/api/voice/stop", { method: "POST", keepalive: true }).catch(() => {});
    this.onInterrupt(reason);

    if (this.alwaysListen && !this.muted && this.micEnabled) {
      this._setState("listening");
      if (this._restartTimer) clearTimeout(this._restartTimer);
      this._restartTimer = setTimeout(() => this._startSpeechRecognition(), 340);
    } else {
      this._setState("idle");
    }
  }

  setMute(muted) {
    this.muted = Boolean(muted);
    if (this.muted) {
      this.interruptNow("muted");
      this.stopListening();
      this._setState("paused", "Muted");
    } else if (this.alwaysListen && this.micEnabled) {
      this._setState("listening");
      this._startSpeechRecognition();
    } else {
      this._setState("idle");
    }
  }

  async speak(text, opts = {}) {
    const clean = (text || "").trim();
    if (!clean || !this.enabled || this.muted) return;

    this._utteranceSeq += 1;
    const seq = this._utteranceSeq;

    if (this._speechAbort) {
      try { this._speechAbort.abort(); } catch {}
    }
    this._audioEl.pause();
    if (this._currentBlobUrl) {
      URL.revokeObjectURL(this._currentBlobUrl);
      this._currentBlobUrl = null;
    }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();

    this.stopListening();

    this._isSpeaking = true;
    this._setState("speaking", opts.emotion || "");
    this._startLevelPulse();

    const abortCtrl = new AbortController();
    this._speechAbort = abortCtrl;

    try {
      const res = await fetch("/api/voice/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: abortCtrl.signal,
        body: JSON.stringify({
          text: clean,
          emotion: opts.emotion || "cute",
          profile: this.voiceProfile,
          voice: this.voiceName,
          rate: this.voiceRate,
          pitch: this.voicePitch,
          user_prompt: opts.userPrompt || "",
        }),
      });

      if (seq !== this._utteranceSeq) return;
      if (!res.ok) throw new Error(`TTS HTTP ${res.status}`);

      const blob = await res.blob();
      if (seq !== this._utteranceSeq || blob.size < 100) {
        if (seq === this._utteranceSeq) throw new Error("Empty audio");
        return;
      }

      const url = URL.createObjectURL(blob);
      this._currentBlobUrl = url;
      this._audioEl.src = url;
      this._audioEl.volume = 1.0;

      await new Promise((resolve, reject) => {
        let settled = false;
        const finish = (err = null) => {
          if (settled) return;
          settled = true;
          clearTimeout(guard);
          this._audioEl.onended = null;
          this._audioEl.onerror = null;
          if (err) reject(err);
          else resolve();
        };
        const safetyMs = Math.max(10000, Math.min(45000, clean.length * 180));
        const guard = setTimeout(() => finish(), safetyMs);
        this._audioEl.onended = () => finish();
        this._audioEl.onerror = () => finish(new Error("Audio decode error"));
        const p = this._audioEl.play();
        if (p && typeof p.catch === "function") p.catch((e) => finish(e));
      });

      if (seq === this._utteranceSeq) this._finishSpeech();
    } catch (err) {
      if (abortCtrl.signal.aborted || seq !== this._utteranceSeq) {
        if (seq === this._utteranceSeq) {
          this._isSpeaking = false;
          this._setState("idle");
        }
        return;
      }
      await this._speakWebFallback(clean, seq);
    }
  }

  async _speakWebFallback(text, seq) {
    if (seq !== this._utteranceSeq) return;
    if ("speechSynthesis" in window && window.speechSynthesis) {
      try {
        const utter = new SpeechSynthesisUtterance(text);
        const voices = window.speechSynthesis.getVoices();
        const fem = voices.find((v) => /zira|aria|jenny|ava|laura|female|samantha/i.test(v.name));
        if (fem) utter.voice = fem;
        utter.rate = Math.max(0.85, Math.min(1.2, this.voiceRate));
        utter.pitch = 1.04;
        await new Promise((resolve) => {
          let done = false;
          const finish = () => {
            if (done) return;
            done = true;
            clearTimeout(guard);
            resolve();
          };
          const safetyMs = Math.max(7000, Math.min(35000, text.length * 160));
          const guard = setTimeout(() => finish(), safetyMs);
          utter.onend = finish;
          utter.onerror = finish;
          window.speechSynthesis.speak(utter);
        });
        if (seq === this._utteranceSeq) this._finishSpeech();
        return;
      } catch {}
    }
    if (seq === this._utteranceSeq) this._finishSpeech();
  }

  _finishSpeech() {
    this._isSpeaking = false;
    this._bargeHits = 0;
    if (this._currentBlobUrl) {
      URL.revokeObjectURL(this._currentBlobUrl);
      this._currentBlobUrl = null;
    }
    this.onPlaybackEnd();
    if (this.alwaysListen && !this.muted && this.micEnabled) {
      this._setState("listening");
      if (this._restartTimer) clearTimeout(this._restartTimer);
      this._restartTimer = setTimeout(() => this._startSpeechRecognition(), 350);
    } else {
      this._setState("idle");
    }
  }
}
