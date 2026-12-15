/**
 * LYRA Clean Voice Engine
 * - Glitch-free native <audio> playback of ElevenLabs MP3 streams (zero WebAudio node hijacking)
 * - Clean STT pause-during-playback to prevent acoustic self-echo & double-triggering
 * - Instant STOP / Esc cancellation + continuous or single-turn SpeechRecognition
 */

export class LyraVoiceEngine {
  constructor(opts = {}) {
    this.onStateChange = opts.onStateChange || (() => {});
    this.onTranscript = opts.onTranscript || (() => {});
    this.onFinalSpeech = opts.onFinalSpeech || (() => {});
    this.onInterrupt = opts.onInterrupt || (() => {});
    this.onAudioLevel = opts.onAudioLevel || (() => {});
    this.onPlaybackEnd = opts.onPlaybackEnd || (() => {});
    this.onError = opts.onError || (() => {});

    this.enabled = opts.enabled !== false;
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
    if ("speechSynthesis" in window && window.speechSynthesis) {
      try { window.speechSynthesis.getVoices(); } catch {}
    }

    // Mic meter for ring visualization (strictly read-only, never alters speaker audio)
    this._micStream = null;
    this._micCtx = null;
    this._micAnalyser = null;
    this._micData = null;

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    this._SpeechRecognition = SR || null;
    this._rec = null;
    this._recActive = false;
    this._restartTimer = null;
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
        if (this._isSpeaking && this.bargeInEnabled && (this.alwaysListen || this._recActive || this._micStream)) {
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
      // Minimal silent WAV pulse preserves mobile/desktop autoplay permission across async API fetches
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

  async enableMicrophone() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.onError("Microphone requires localhost or HTTPS in this browser.");
      return false;
    }
    if (this._micStream) return true;
    try {
      this._micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        this._micCtx = new AC();
        const src = this._micCtx.createMediaStreamSource(this._micStream);
        this._micAnalyser = this._micCtx.createAnalyser();
        this._micAnalyser.fftSize = 256;
        this._micData = new Uint8Array(this._micAnalyser.fftSize);
        src.connect(this._micAnalyser);
      }
      this._startLevelPulse();
      return true;
    } catch (err) {
      this.onError(`Mic permission error: ${err?.message || err}`);
      return false;
    }
  }

  disableMicrophone() {
    this.alwaysListen = false;
    this.stopListening();
    if (this._micStream) {
      this._micStream.getTracks().forEach((t) => t.stop());
      this._micStream = null;
    }
    this._micAnalyser = null;
    this._micData = null;
    if (!this._isSpeaking) this._setState("idle");
  }

  async startAlwaysListening() {
    this.unlockAudio();
    if (!this._SpeechRecognition) {
      this.onError("Voice dictation requires Chrome, Edge, or Safari. Spoken replies remain active.");
      return false;
    }
    this.alwaysListen = true;
    const ok = await this.enableMicrophone();
    if (!ok) return false;
    this._startSpeechRecognition();
    if (!this._isSpeaking) this._setState("listening");
    return true;
  }

  stopAlwaysListening() {
    this.alwaysListen = false;
    this.stopListening();
    if (!this._isSpeaking) this._setState("idle");
  }

  async startSingleListening() {
    this.unlockAudio();
    if (!this._SpeechRecognition) {
      this.onError("Voice dictation requires Chrome, Edge, or Safari; type your command below.");
      return false;
    }
    const ok = await this.enableMicrophone();
    if (!ok) return false;
    this._startSpeechRecognition();
    if (!this._isSpeaking) this._setState("listening");
    return true;
  }

  stopListening() {
    if (this._restartTimer) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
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
    if (!this._SpeechRecognition || this._recActive || this.muted || this._isSpeaking) return;
    const rec = new this._SpeechRecognition();
    rec.lang = "en-US";
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;

    rec.onresult = (event) => {
      if (this.muted || this._isSpeaking) return;
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const r = event.results[i];
        const t = (r[0]?.transcript || "").trim();
        if (!t) continue;
        if (r.isFinal) finalChunk += (finalChunk ? " " : "") + t;
        else interim += (interim ? " " : "") + t;
      }
      if (interim) this.onTranscript(interim, false);
      if (finalChunk) {
        this.onTranscript(finalChunk, true);
        if (!this.alwaysListen) this.stopListening();
        this.onFinalSpeech(finalChunk);
      }
    };

    rec.onerror = (ev) => {
      const code = ev?.error || "";
      if (code === "not-allowed" || code === "service-not-allowed") {
        this.onError("Microphone permission denied.");
        this.alwaysListen = false;
      }
    };

    rec.onend = () => {
      this._recActive = false;
      this._rec = null;
      if (this.alwaysListen && !this.muted && !this._isSpeaking) {
        this._restartTimer = setTimeout(() => this._startSpeechRecognition(), 220);
      }
    };

    try {
      rec.start();
      this._rec = rec;
      this._recActive = true;
    } catch {
      this._recActive = false;
    }
  }

  interruptNow(reason = "manual") {
    this._utteranceSeq += 1;
    this._isSpeaking = false;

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

    if (this.alwaysListen && !this.muted) {
      this._setState("listening");
      this._startSpeechRecognition();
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
    } else if (this.alwaysListen) {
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

    // Pause STT cleanly during playback so speakers never echo-loop into the mic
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
        const done = () => {
          this._audioEl.onended = null;
          this._audioEl.onerror = null;
          resolve();
        };
        this._audioEl.onended = done;
        this._audioEl.onerror = () => reject(new Error("Audio decode error"));
        const p = this._audioEl.play();
        if (p && typeof p.catch === "function") p.catch(reject);
      });

      if (seq === this._utteranceSeq) this._finishSpeech();
    } catch (err) {
      if (abortCtrl.signal.aborted || seq !== this._utteranceSeq) return;
      await this._speakWebFallback(clean, seq);
    }
  }

  async _speakWebFallback(text, seq) {
    if (seq !== this._utteranceSeq) return;
    if ("speechSynthesis" in window && window.speechSynthesis) {
      try {
        const utter = new SpeechSynthesisUtterance(text);
        const voices = window.speechSynthesis.getVoices();
        const fem = voices.find((v) => /zira|aria|jenny|ava|female|samantha/i.test(v.name));
        if (fem) utter.voice = fem;
        utter.rate = Math.max(0.85, Math.min(1.2, this.voiceRate));
        utter.pitch = 1.04;
        await new Promise((resolve) => {
          utter.onend = resolve;
          utter.onerror = resolve;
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
    if (this.alwaysListen && !this.muted) {
      this._setState("listening");
      this._startSpeechRecognition();
    } else {
      this._setState("idle");
    }
  }
}
