/**
 * LYRA 3D Core & Atmospheric Environment (Three.js WebGL — Photo-Matched Violet Plasma Ring + Reticle HUD + Optional 3D Avatar).
 */
(function () {
  const canvas = document.getElementById("lyraCanvas3D");
  if (!canvas || typeof THREE === "undefined") {
    window.LyraScene = { setState() {}, setAudioLevel() {}, pulseTool() {}, setCoreMode() {}, setLowPerf() {} };
    return;
  }

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "high-performance" });
  } catch (err) {
    console.warn("WebGL unavailable:", err);
    window.LyraScene = { setState() {}, setAudioLevel() {}, pulseTool() {}, setCoreMode() {}, setLowPerf() {} };
    return;
  }

  let lowPerf = false;
  let coreMode = "plasma"; // "plasma" (photo centerpiece) | "avatar" (3D holographic female bust)

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.outputEncoding = THREE.sRGBEncoding;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x05030a);
  scene.fog = new THREE.FogExp2(0x05030a, 0.042);

  const camera = new THREE.PerspectiveCamera(42, window.innerWidth / window.innerHeight, 0.1, 100);
  camera.position.set(0, 0, 8.0);

  // Subtle lighting
  scene.add(new THREE.AmbientLight(0x8b5cf6, 0.35));
  const keyLight = new THREE.DirectionalLight(0xe9d5ff, 1.8);
  keyLight.position.set(4, 5, 6);
  scene.add(keyLight);
  const rimLight = new THREE.DirectionalLight(0x7c3aed, 1.5);
  rimLight.position.set(-5, -2, -4);
  scene.add(rimLight);
  const coreLight = new THREE.PointLight(0xa855f7, 2.2, 16);
  scene.add(coreLight);

  const coreGroup = new THREE.Group();
  scene.add(coreGroup);

  // --- 1. Photo-Matched Luminous Swirling Violet Plasma Ring ---
  const plasmaGroup = new THREE.Group();
  coreGroup.add(plasmaGroup);

  const plasmaShaderMat = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: {
      uTime: { value: 0 },
      uAudio: { value: 0 },
      uColorA: { value: new THREE.Color(0x7c3aed) },
      uColorB: { value: new THREE.Color(0xe9d5ff) },
    },
    vertexShader: `
      uniform float uTime;
      uniform float uAudio;
      varying vec2 vUv;
      varying float vWave;
      void main() {
        vUv = uv;
        vec3 p = position;
        float w = sin(uv.x * 18.8495 + uTime * 2.1) * cos(uv.y * 6.2831 - uTime * 1.4);
        float w2 = cos(uv.x * 12.566 - uTime * 1.7);
        float disp = (w * 0.08 + w2 * 0.04) * (1.0 + uAudio * 2.8);
        p += normal * disp;
        vWave = w;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
      }
    `,
    fragmentShader: `
      uniform vec3 uColorA;
      uniform vec3 uColorB;
      uniform float uAudio;
      varying vec2 vUv;
      varying float vWave;
      void main() {
        float intensity = 0.55 + 0.45 * vWave + uAudio * 0.5;
        vec3 col = mix(uColorA, uColorB, clamp(intensity, 0.0, 1.0));
        float alpha = clamp(0.32 + abs(vWave) * 0.35 + uAudio * 0.25, 0.15, 0.85);
        gl_FragColor = vec4(col, alpha);
      }
    `,
  });

  const plasmaRing1 = new THREE.Mesh(new THREE.TorusGeometry(1.52, 0.19, 40, 160), plasmaShaderMat);
  const plasmaRing2 = new THREE.Mesh(new THREE.TorusGeometry(1.54, 0.11, 32, 140), plasmaShaderMat);
  plasmaRing2.rotation.set(0.22, -0.18, 0.8);
  const plasmaRing3 = new THREE.Mesh(new THREE.TorusGeometry(1.48, 0.07, 28, 120), plasmaShaderMat);
  plasmaRing3.rotation.set(-0.28, 0.24, 1.5);
  plasmaGroup.add(plasmaRing1, plasmaRing2, plasmaRing3);

  // Subtle dark center disc for crisp "LYRA" readability just like the photo
  const centerDisc = new THREE.Mesh(
    new THREE.CircleGeometry(1.26, 64),
    new THREE.MeshBasicMaterial({ color: 0x05030a, transparent: true, opacity: 0.78 })
  );
  centerDisc.position.z = -0.05;
  plasmaGroup.add(centerDisc);

  // --- 2. Concentric Precision HUD Reticle Rings (Photo Match) ---
  const reticleGroup = new THREE.Group();
  coreGroup.add(reticleGroup);

  const outerThinRing = new THREE.Mesh(
    new THREE.RingGeometry(2.12, 2.135, 128),
    new THREE.MeshBasicMaterial({ color: 0x8b5cf6, transparent: true, opacity: 0.38, side: THREE.DoubleSide })
  );
  const outerDashedRing = new THREE.Mesh(
    new THREE.RingGeometry(2.42, 2.445, 96, 1, 0, Math.PI * 1.45),
    new THREE.MeshBasicMaterial({ color: 0xc084fc, transparent: true, opacity: 0.55, side: THREE.DoubleSide })
  );
  const outerArcOpposite = new THREE.Mesh(
    new THREE.RingGeometry(2.58, 2.6, 96, 1, Math.PI * 0.8, Math.PI * 0.7),
    new THREE.MeshBasicMaterial({ color: 0xa855f7, transparent: true, opacity: 0.45, side: THREE.DoubleSide })
  );
  reticleGroup.add(outerThinRing, outerDashedRing, outerArcOpposite);

  // Radial HUD ticks around outer ring
  const tickMat = new THREE.MeshBasicMaterial({ color: 0xc4b5fd, transparent: true, opacity: 0.48 });
  const tickGeo = new THREE.BoxGeometry(0.018, 0.085, 0.01);
  for (let i = 0; i < 48; i++) {
    const ang = (i / 48) * Math.PI * 2;
    const tMesh = new THREE.Mesh(tickGeo, tickMat);
    const r = i % 4 === 0 ? 2.28 : 2.25;
    tMesh.position.set(Math.cos(ang) * r, Math.sin(ang) * r, 0);
    tMesh.rotation.z = ang + Math.PI / 2;
    reticleGroup.add(tMesh);
  }

  // --- 3. Optional 3D Sculptural Female Digital Avatar (Toggleable) ---
  const avatarGroup = new THREE.Group();
  avatarGroup.visible = false;
  coreGroup.add(avatarGroup);

  const skinMat = new THREE.MeshPhysicalMaterial({
    color: 0x261f38,
    metalness: 0.55,
    roughness: 0.25,
    clearcoat: 0.9,
    emissive: 0x5b21b6,
    emissiveIntensity: 0.2,
  });
  const headMesh = new THREE.Mesh(new THREE.SphereGeometry(0.56, 36, 36), skinMat);
  headMesh.scale.set(0.84, 1.08, 0.9);
  headMesh.position.y = 0.25;

  const neckMesh = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.24, 0.42, 24), skinMat);
  neckMesh.position.y = -0.35;

  const shouldersMesh = new THREE.Mesh(new THREE.SphereGeometry(0.68, 32, 24, 0, Math.PI * 2, 0, Math.PI * 0.55), skinMat);
  shouldersMesh.scale.set(1.35, 0.65, 0.72);
  shouldersMesh.position.y = -0.85;

  const hairShell = new THREE.Mesh(
    new THREE.SphereGeometry(0.63, 32, 32, 0, Math.PI * 2, 0, Math.PI * 0.75),
    new THREE.MeshStandardMaterial({ color: 0x161124, metalness: 0.8, roughness: 0.2, wireframe: true, transparent: true, opacity: 0.65 })
  );
  hairShell.scale.set(0.92, 1.15, 0.98);
  hairShell.position.set(0, 0.3, -0.06);

  const eyeMat = new THREE.MeshBasicMaterial({ color: 0xe9d5ff });
  const eyeL = new THREE.Mesh(new THREE.SphereGeometry(0.055, 16, 16), eyeMat);
  const eyeR = new THREE.Mesh(new THREE.SphereGeometry(0.055, 16, 16), eyeMat);
  eyeL.position.set(-0.19, 0.31, 0.45);
  eyeR.position.set(0.19, 0.31, 0.45);

  const lipBar = new THREE.Mesh(
    new THREE.BoxGeometry(0.2, 0.03, 0.06),
    new THREE.MeshBasicMaterial({ color: 0xc084fc })
  );
  lipBar.position.set(0, 0.02, 0.47);

  avatarGroup.add(headMesh, neckMesh, shouldersMesh, hairShell, eyeL, eyeR, lipBar);

  // --- 4. Floating Stardust Particles ---
  const pCount = 280;
  const pPos = new Float32Array(pCount * 3);
  for (let i = 0; i < pCount; i++) {
    pPos[i * 3] = (Math.random() - 0.5) * 18;
    pPos[i * 3 + 1] = (Math.random() - 0.5) * 11;
    pPos[i * 3 + 2] = (Math.random() - 0.5) * 12 - 2;
  }
  const pGeo = new THREE.BufferGeometry();
  pGeo.setAttribute("position", new THREE.BufferAttribute(pPos, 3));
  const particles = new THREE.Points(
    pGeo,
    new THREE.PointsMaterial({ color: 0xc4b5fd, size: 0.04, transparent: true, opacity: 0.5 })
  );
  scene.add(particles);

  let currentState = "idle";
  let targetAudio = 0;
  let smoothAudio = 0;
  let toolPulse = 0;
  let mouseX = 0;
  let mouseY = 0;
  let nextBlink = 3.0;

  window.addEventListener("pointermove", (e) => {
    mouseX = (e.clientX / window.innerWidth - 0.5) * 2;
    mouseY = (e.clientY / window.innerHeight - 0.5) * 2;
  });

  window.addEventListener("resize", () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
  });

  window.LyraScene = {
    setState(st) {
      currentState = st || "idle";
    },
    setAudioLevel(lvl) {
      targetAudio = Math.max(0, Math.min(1, Number(lvl) || 0));
    },
    pulseTool() {
      toolPulse = 1.0;
    },
    setCoreMode(mode) {
      coreMode = mode === "avatar" ? "avatar" : "plasma";
      avatarGroup.visible = coreMode === "avatar";
      centerDisc.visible = coreMode === "plasma";
    },
    setLowPerf(enabled) {
      lowPerf = !!enabled;
      particles.visible = !lowPerf;
      renderer.setPixelRatio(lowPerf ? 1 : Math.min(window.devicePixelRatio || 1, 2));
    },
  };

  const clock = new THREE.Clock();

  function animate() {
    requestAnimationFrame(animate);
    const dt = Math.min(0.05, clock.getDelta());
    const t = clock.elapsedTime;

    smoothAudio += (targetAudio - smoothAudio) * 0.2;
    toolPulse = Math.max(0, toolPulse - dt * 1.8);

    const speed =
      currentState === "thinking" || currentState === "processing"
        ? 2.2
        : currentState === "speaking" || currentState === "hearing"
        ? 1.55
        : currentState === "listening"
        ? 1.15
        : 0.6;

    if (!lowPerf) {
      camera.position.x += (mouseX * 0.35 - camera.position.x) * 0.04;
      camera.position.y += (-mouseY * 0.22 - camera.position.y) * 0.04;
    } else {
      camera.position.set(0, 0, 8.0);
    }
    camera.lookAt(0, 0, 0);

    // Update plasma ring shader
    plasmaShaderMat.uniforms.uTime.value = t * (lowPerf ? 0.4 : speed);
    plasmaShaderMat.uniforms.uAudio.value = smoothAudio + toolPulse * 0.4;

    if (currentState === "error") {
      plasmaShaderMat.uniforms.uColorA.value.lerp(new THREE.Color(0xdc2626), 0.1);
    } else if (currentState === "thinking" || currentState === "processing") {
      plasmaShaderMat.uniforms.uColorA.value.lerp(new THREE.Color(0x9333ea), 0.1);
    } else {
      plasmaShaderMat.uniforms.uColorA.value.lerp(new THREE.Color(0x7c3aed), 0.08);
    }

    const breathe = 1 + Math.sin(t * 1.5) * 0.015 + smoothAudio * 0.08 + toolPulse * 0.05;
    plasmaGroup.scale.setScalar(breathe);
    plasmaRing1.rotation.z += dt * 0.18 * speed;
    plasmaRing2.rotation.z -= dt * 0.24 * speed;
    plasmaRing3.rotation.z += dt * 0.3 * speed;

    outerDashedRing.rotation.z += dt * 0.15 * speed;
    outerArcOpposite.rotation.z -= dt * 0.11 * speed;

    // 3D Avatar animation (natural blinking + head turn + lip sync)
    if (avatarGroup.visible) {
      avatarGroup.rotation.y = Math.sin(t * 0.7) * 0.08 + mouseX * 0.12;
      avatarGroup.position.y = Math.sin(t * 1.6) * 0.04;
      lipBar.scale.y = 1 + smoothAudio * 4.5;
      lipBar.scale.x = 1 - smoothAudio * 0.15;

      if (t > nextBlink) {
        eyeL.scale.y = 0.1;
        eyeR.scale.y = 0.1;
        if (t > nextBlink + 0.14) {
          eyeL.scale.y = 1;
          eyeR.scale.y = 1;
          nextBlink = t + 2.5 + Math.random() * 3.5;
        }
      }
    }

    if (!lowPerf) particles.rotation.y += dt * 0.018;
    renderer.render(scene, camera);
  }

  animate();
})();
