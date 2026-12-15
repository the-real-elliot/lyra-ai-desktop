/**
 * JARVIS Interactive Central Orb & Live Audio Waveform Renderer.
 */
(function () {
  const orbCanvas = document.getElementById("jarvisOrbCanvas");
  const waveCanvas = document.getElementById("jarvisWaveCanvas");
  if (!orbCanvas || !waveCanvas) return;

  const octx = orbCanvas.getContext("2d");
  const wctx = waveCanvas.getContext("2d");

  let phase = 0;
  let activeMode = "idle"; // idle | thinking | speaking | listening
  let audioLevel = 0.08;

  window.JarvisVisual = {
    setMode(mode) {
      activeMode = mode || "idle";
    },
    setAudioLevel(lvl) {
      audioLevel = Math.max(0.05, Math.min(1, lvl));
    },
  };

  function drawOrb() {
    const w = orbCanvas.width;
    const h = orbCanvas.height;
    const cx = w / 2;
    const cy = h / 2;
    octx.clearRect(0, 0, w, h);

    const speed = activeMode === "thinking" ? 0.045 : activeMode === "listening" ? 0.06 : 0.018;
    phase += speed;

    const pulse = 1 + Math.sin(phase * 2) * (activeMode === "idle" ? 0.03 : 0.08 + audioLevel * 0.12);
    const baseR = Math.min(w, h) * 0.18 * pulse;

    // Outer ambient halo
    const grad = octx.createRadialGradient(cx, cy, baseR * 0.2, cx, cy, baseR * 2.1);
    grad.addColorStop(0, activeMode === "listening" ? "rgba(34,197,94,0.35)" : "rgba(56,189,248,0.38)");
    grad.addColorStop(0.55, "rgba(139,92,246,0.14)");
    grad.addColorStop(1, "rgba(5,7,12,0)");
    octx.fillStyle = grad;
    octx.beginPath();
    octx.arc(cx, cy, baseR * 2.1, 0, Math.PI * 2);
    octx.fill();

    // Rotating orbital rings
    for (let r = 0; r < 3; r++) {
      octx.save();
      octx.translate(cx, cy);
      octx.rotate(phase * (r % 2 === 0 ? 1 : -1.3) + r * 0.9);
      octx.strokeStyle = r === 1 ? "rgba(139,92,246,0.55)" : "rgba(56,189,248,0.55)";
      octx.lineWidth = r === 0 ? 2.2 : 1.3;
      octx.setLineDash([28 + r * 14, 14 + r * 8]);
      octx.beginPath();
      octx.arc(0, 0, baseR + 18 + r * 22, 0, Math.PI * 2);
      octx.stroke();
      octx.restore();
    }

    // Core harmonic circle
    octx.beginPath();
    for (let a = 0; a <= 360; a += 4) {
      const rad = (a * Math.PI) / 180;
      const wave =
        Math.sin(rad * 6 + phase * 3) * (4 + audioLevel * 12) +
        Math.cos(rad * 3 - phase * 2) * 3;
      const rr = baseR * 0.72 + wave;
      const x = cx + Math.cos(rad) * rr;
      const y = cy + Math.sin(rad) * rr;
      if (a === 0) octx.moveTo(x, y);
      else octx.lineTo(x, y);
    }
    octx.closePath();
    octx.strokeStyle = "#38bdf8";
    octx.lineWidth = 2;
    octx.stroke();
    octx.fillStyle = "rgba(56,189,248,0.12)";
    octx.fill();

    requestAnimationFrame(drawOrb);
  }

  function drawWave() {
    const w = waveCanvas.width;
    const h = waveCanvas.height;
    wctx.clearRect(0, 0, w, h);

    const bars = 46;
    const gap = w / bars;
    for (let i = 0; i < bars; i++) {
      const n = Math.sin(phase * 3 + i * 0.42) * Math.cos(phase * 1.4 - i * 0.2);
      const amp = activeMode === "idle" ? 0.25 : 0.4 + audioLevel * 0.9;
      const bh = Math.max(4, Math.abs(n) * (h * 0.72) * amp);
      const x = i * gap + 2;
      const y = (h - bh) / 2;
      wctx.fillStyle = i % 2 === 0 ? "rgba(56,189,248,0.85)" : "rgba(139,92,246,0.75)";
      wctx.fillRect(x, y, Math.max(3, gap - 4), bh);
    }
    requestAnimationFrame(drawWave);
  }

  drawOrb();
  drawWave();
})();
