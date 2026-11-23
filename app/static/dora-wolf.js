import * as THREE from "/static/vendor/three.module.js";

export function mountDoraWolf(container) {
  if (!container) throw new Error("Wolf container not found");

  const scene = new THREE.Scene();

  const camera = new THREE.PerspectiveCamera(
    34,
    container.clientWidth / Math.max(container.clientHeight, 1),
    0.1,
    100
  );
  camera.position.set(0, 0.15, 7.8);

  const renderer = new THREE.WebGLRenderer({
    alpha: true,
    antialias: true
  });

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(container.clientWidth, container.clientHeight);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.25;
  renderer.domElement.setAttribute("aria-label", "Animated 3D Dora wolf");
  container.appendChild(renderer.domElement);

  scene.add(new THREE.HemisphereLight(0xc9eaff, 0x17134b, 2.0));

  const key = new THREE.DirectionalLight(0xffffff, 3.0);
  key.position.set(-3, 4, 6);
  scene.add(key);

  const blueLight = new THREE.PointLight(0x16bfff, 35, 12);
  blueLight.position.set(2, -1, 3);
  scene.add(blueLight);

  const purpleLight = new THREE.PointLight(0x873bff, 28, 12);
  purpleLight.position.set(-3, 2, -2);
  scene.add(purpleLight);

  const wolf = new THREE.Group();
  scene.add(wolf);

  const head = new THREE.Group();
  wolf.add(head);

  const gradient = new THREE.MeshStandardMaterial({
    color: 0x514cff,
    metalness: 0.48,
    roughness: 0.3,
    flatShading: true
  });

  const cyan = new THREE.MeshStandardMaterial({
    color: 0x16bfff,
    metalness: 0.5,
    roughness: 0.25,
    flatShading: true
  });

  const dark = new THREE.MeshStandardMaterial({
    color: 0x10152e,
    metalness: 0.25,
    roughness: 0.35
  });

  const muzzleMat = new THREE.MeshStandardMaterial({
    color: 0x72dfff,
    metalness: 0.42,
    roughness: 0.28,
    flatShading: true
  });

  const glow = new THREE.MeshStandardMaterial({
    color: 0xb9f5ff,
    emissive: 0x4ccfff,
    emissiveIntensity: 3.2,
    metalness: 0.2,
    roughness: 0.2
  });

  function mesh(geometry, material, parent, position, scale, rotation) {
    const object = new THREE.Mesh(geometry, material);
    object.position.set(...position);
    if (scale) object.scale.set(...scale);
    if (rotation) object.rotation.set(...rotation);
    parent.add(object);
    return object;
  }

  // Main angular skull and lower jaw.
  mesh(
    new THREE.IcosahedronGeometry(1.12, 1),
    gradient,
    head,
    [0, 0.12, 0],
    [0.91, 1.13, 0.66]
  );

  mesh(
    new THREE.IcosahedronGeometry(0.72, 0),
    cyan,
    head,
    [0, -0.65, 0.13],
    [0.82, 0.62, 0.72]
  );

  // Tall, pointed, faceted ears.
  for (const side of [-1, 1]) {
    const ear = mesh(
      new THREE.ConeGeometry(0.48, 1.65, 4, 1),
      gradient,
      head,
      [side * 0.68, 1.22, -0.02],
      [0.88, 1, 0.58],
      [0, 0, side * -0.16]
    );

    const inner = mesh(
      new THREE.ConeGeometry(0.25, 1.1, 4, 1),
      cyan,
      head,
      [side * 0.68, 1.22, 0.285],
      [0.85, 1, 0.3],
      [0, 0, side * -0.16]
    );
  }

  // Angular cheek planes.
  for (const side of [-1, 1]) {
    mesh(
      new THREE.IcosahedronGeometry(0.55, 0),
      cyan,
      head,
      [side * 0.62, -0.27, 0.36],
      [0.62, 0.78, 0.43],
      [0, 0, side * -0.25]
    );
  }

  // Long, tapered central muzzle.
  mesh(
    new THREE.ConeGeometry(0.43, 1.0, 5, 1),
    muzzleMat,
    head,
    [0, -0.47, 0.62],
    [0.82, 1, 0.8],
    [Math.PI, 0, 0]
  );

  mesh(
    new THREE.OctahedronGeometry(0.19, 0),
    dark,
    head,
    [0, -0.13, 0.96],
    [1.15, 0.72, 0.75]
  );

  // Narrow, dark, angular eyes.
  for (const side of [-1, 1]) {
    mesh(
      new THREE.ConeGeometry(0.15, 0.42, 3, 1),
      dark,
      head,
      [side * 0.39, 0.18, 0.555],
      [1.0, 0.62, 0.35],
      [0, 0, side * -Math.PI / 2]
    );
  }

  // Four-point forehead crystal.
  const starShape = new THREE.Shape();
  starShape.moveTo(0, 0.27);
  starShape.lineTo(0.065, 0.065);
  starShape.lineTo(0.27, 0);
  starShape.lineTo(0.065, -0.065);
  starShape.lineTo(0, -0.27);
  starShape.lineTo(-0.065, -0.065);
  starShape.lineTo(-0.27, 0);
  starShape.lineTo(-0.065, 0.065);
  starShape.closePath();

  const starGeometry = new THREE.ExtrudeGeometry(starShape, {
    depth: 0.055,
    bevelEnabled: true,
    bevelSegments: 2,
    bevelSize: 0.025,
    bevelThickness: 0.025
  });

  mesh(
    starGeometry,
    glow,
    head,
    [0, 0.72, 0.64],
    [0.75, 0.75, 0.75]
  );

  // Soft halo behind the forehead crystal.
  const halo = new THREE.Mesh(
    new THREE.SphereGeometry(0.34, 16, 12),
    new THREE.MeshBasicMaterial({
      color: 0x5bdcff,
      transparent: true,
      opacity: 0.12
    })
  );
  halo.position.set(0, 0.72, 0.52);
  head.add(halo);

  wolf.scale.setScalar(1.05);

  let frame = 0;
  let pointerX = 0;
  let pointerY = 0;
  let disposed = false;

  function resize() {
    const width = container.clientWidth;
    const height = container.clientHeight;
    if (!width || !height) return;

    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height);
  }

  function onPointerMove(event) {
    const rect = container.getBoundingClientRect();
    pointerX = ((event.clientX - rect.left) / rect.width - 0.5) * 0.16;
    pointerY = ((event.clientY - rect.top) / rect.height - 0.5) * 0.1;
  }

  container.addEventListener("pointermove", onPointerMove);
  const observer = new ResizeObserver(resize);
  observer.observe(container);

  function animate() {
    if (disposed) return;
    frame = requestAnimationFrame(animate);

    const t = performance.now() * 0.001;

    head.rotation.y += (pointerX + Math.sin(t * 0.45) * 0.045 - head.rotation.y) * 0.025;
    head.rotation.x += (-pointerY + Math.sin(t * 0.7) * 0.018 - head.rotation.x) * 0.025;
    wolf.position.y = Math.sin(t * 1.1) * 0.055;
    wolf.scale.y = 1.05 + Math.sin(t * 1.1) * 0.012;

    renderer.render(scene, camera);
  }

  resize();
  animate();

  return function dispose() {
    disposed = true;
    cancelAnimationFrame(frame);
    observer.disconnect();
    container.removeEventListener("pointermove", onPointerMove);
    renderer.dispose();
    container.removeChild(renderer.domElement);
    scene.traverse(object => {
      if (object.geometry) object.geometry.dispose();
      if (object.material) {
        for (const material of Array.isArray(object.material)
          ? object.material
          : [object.material]) material.dispose();
      }
    });
  };
}
