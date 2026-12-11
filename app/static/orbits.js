(() => {
  const canvas = document.getElementById("orbit");
  const ctx = canvas?.getContext("2d");
  if (!ctx) return;
  const landing = canvas.parentElement;
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const worlds = ["Compute", "Storage", "Networking", "Security", "Databases", "Observability"];
  let timer = 0;

  function frame(time) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(devicePixelRatio || 1, 1.5);
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const mobile = width < 650;
    const cx = width * (mobile ? .55 : .69);
    const cy = height * .47;
    const radius = Math.min(width * (mobile ? .52 : .40), height * .54);
    const particles = mobile ? 48 : 120;
    for (let i = 0; i < particles; i++) {
      ctx.fillStyle = i % 9 ? "#c4a58d43" : "#dfc1a77a";
      ctx.fillRect((i * 281.12) % width, (i * 179.34) % height, i % 9 ? 1 : 2, i % 9 ? 1 : 2);
    }
    const nodes = [];
    worlds.forEach((label, index) => {
      const tilt = index * .58 - .8;
      const a = radius * (.61 + index * .095);
      const b = a * (.2 + index * .025);
      ctx.beginPath();
      ctx.ellipse(cx, cy, a, b, tilt, 0, Math.PI * 2);
      ctx.strokeStyle = "#c8a68858";
      ctx.stroke();
      for (let item = 0; item < (mobile ? 2 : 5); item++) {
        const angle = index * 1.6 + item * 1.07 + time * (.15 + index * .018) * (index % 2 ? -1 : 1);
        const x = Math.cos(angle) * a;
        const y = Math.sin(angle) * b;
        nodes.push({ x:cx + x * Math.cos(tilt) - y * Math.sin(tilt),
          y:cy + x * Math.sin(tilt) + y * Math.cos(tilt),
          front:y >= 0, label:item === 0 ? label : null });
      }
    });
    const draw = (node) => {
      ctx.beginPath();
      ctx.arc(node.x, node.y, node.label ? 5 : 1.5, 0, Math.PI * 2);
      ctx.fillStyle = node.front ? "#e8c4a1" : "#a38469";
      ctx.fill();
      if (node.label && !mobile) {
        ctx.font = "12px system-ui";
        ctx.fillText(node.label, node.x + 10, node.y + 3);
      }
    };
    nodes.filter((node) => !node.front).forEach(draw);
    const glow = ctx.createRadialGradient(cx, cy, 1, cx, cy, radius * .33);
    glow.addColorStop(0, "#dec3a6");
    glow.addColorStop(.32, "#b7917182");
    glow.addColorStop(1, "#553c2800");
    ctx.fillStyle = glow;
    ctx.fillRect(cx - radius, cy - radius, 2 * radius, 2 * radius);
    nodes.filter((node) => node.front).forEach(draw);
    if (!mobile) {
      ctx.font = "12px system-ui";
      ctx.textAlign = "center";
      ctx.fillStyle = "#f0dcc9";
      ctx.fillText("Dora Intelligence", cx, cy + 37);
      ctx.textAlign = "start";
    }
  }

  function refresh() {
    clearTimeout(timer);
    if (document.hidden || landing.classList.contains("hide")) return;
    frame(still.matches ? 0 : performance.now() / 1000);
    if (!still.matches) timer = setTimeout(refresh, innerWidth < 650 ? 1000 / 20 : 1000 / 24);
  }
  new MutationObserver(refresh).observe(landing, { attributes:true, attributeFilter:["class"] });
  document.addEventListener("visibilitychange", refresh);
  still.addEventListener("change", refresh);
  addEventListener("resize", refresh, { passive:true });
  refresh();
})();
