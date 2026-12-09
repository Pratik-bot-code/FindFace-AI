/**
 * Lightweight, accessible particle network canvas for FaceFind AI.
 * - pointer-events: none in CSS so it never blocks interactions
 * - pauses automatically when the browser tab is hidden
 * - honors prefers-reduced-motion and simplifies on mobile viewports
 */
document.addEventListener("DOMContentLoaded", () => {
  const canvas = document.getElementById("ff-bg-canvas");
  if (!canvas) return;

  const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  if (reducedMotionQuery.matches) return;

  const widthCheck = window.innerWidth;
  if (widthCheck < 480) return;

  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const isCompact = widthCheck < 900;
  const particleCount = isCompact ? 12 : 28;
  const maxLinkDist = isCompact ? 110 : 150;

  let particles = [];
  let rafId = null;
  let running = true;

  const resize = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };

  const initParticles = () => {
    const w = window.innerWidth;
    const h = window.innerHeight;
    particles = Array.from({ length: particleCount }, () => ({
      x: Math.random() * w,
      y: Math.random() * h,
      vx: (Math.random() - 0.5) * 0.28,
      vy: (Math.random() - 0.5) * 0.28,
      r: 1.6 + Math.random() * 1.8,
      cyan: Math.random() > 0.45,
    }));
  };

  const step = () => {
    if (!running) return;
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);

    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      p.x += p.vx;
      p.y += p.vy;
      if (p.x < 0 || p.x > w) p.vx *= -1;
      if (p.y < 0 || p.y > h) p.vy *= -1;

      for (let j = i + 1; j < particles.length; j++) {
        const q = particles[j];
        const dx = p.x - q.x;
        const dy = p.y - q.y;
        const dist = Math.hypot(dx, dy);
        if (dist < maxLinkDist) {
          const alpha = (1 - dist / maxLinkDist) * 0.14;
          ctx.strokeStyle = `rgba(24, 169, 185, ${alpha.toFixed(3)})`;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.stroke();
        }
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fillStyle = p.cyan ? "rgba(103, 216, 232, 0.55)" : "rgba(29, 45, 77, 0.28)";
      ctx.fill();
    }

    rafId = window.requestAnimationFrame(step);
  };

  const pause = () => {
    running = false;
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
  };

  const resume = () => {
    if (running || document.hidden || reducedMotionQuery.matches) return;
    running = true;
    rafId = window.requestAnimationFrame(step);
  };

  resize();
  initParticles();
  if (!document.hidden) {
    rafId = window.requestAnimationFrame(step);
  }

  window.addEventListener("resize", () => {
    resize();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      pause();
    } else {
      resume();
    }
  });
});
