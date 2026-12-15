/**
 * Ambient Lo-Fi Web Audio Player + Windows Media Key Controller for Bottom-Left HUD Widget.
 */
(function () {
  const TRACKS = [
    { title: "Midnight", sub: "Lo-fi Vibes", chords: [[220, 261.63, 329.63, 392], [174.61, 220, 261.63, 329.63], [196, 246.94, 293.66, 349.23]] },
    { title: "Amethyst Drift", sub: "Deep Focus", chords: [[196, 246.94, 293.66, 369.99], [164.81, 196, 246.94, 293.66], [146.83, 220, 261.63, 329.63]] },
    { title: "Starlight Code", sub: "Chill Synth", chords: [[246.94, 293.66, 369.99, 440], [220, 261.63, 329.63, 392], [196, 246.94, 293.66, 392]] },
  ];

  let idx = 0;
  let playing = false;
  let ctx = null;
  let stepTimer = null;
  let chordStep = 0;

  function playChord() {
    if (!ctx || !playing) return;
    const track = TRACKS[idx];
    const freqs = track.chords[chordStep % track.chords.length];
    chordStep++;

    const now = ctx.currentTime;
    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(680, now);
    filter.connect(ctx.destination);

    for (const f of freqs) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(f, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(0.028, now + 0.35);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 2.5);
      osc.connect(gain);
      gain.connect(filter);
      osc.start(now);
      osc.stop(now + 2.6);
    }
  }

  function startAudio() {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!ctx) ctx = new AC();
    if (ctx.state === "suspended") ctx.resume();
    playing = true;
    playChord();
    clearInterval(stepTimer);
    stepTimer = setInterval(playChord, 2600);
  }

  function stopAudio() {
    playing = false;
    clearInterval(stepTimer);
  }

  window.LyraLofi = {
    toggle() {
      if (playing) stopAudio();
      else startAudio();
      return { playing, ...TRACKS[idx] };
    },
    next() {
      idx = (idx + 1) % TRACKS.length;
      if (playing) playChord();
      return { playing, ...TRACKS[idx] };
    },
    prev() {
      idx = (idx - 1 + TRACKS.length) % TRACKS.length;
      if (playing) playChord();
      return { playing, ...TRACKS[idx] };
    },
    current() {
      return { playing, ...TRACKS[idx] };
    },
  };
})();
