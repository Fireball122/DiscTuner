"use strict";

/* The disc, drawn to scale. Its radius points right, towards the text; burned area and measured
   points sit at their true radii in millimetres. */
class DiscView {
  static EDGE = 60;
  static DATA = [24, 58];
  static HUB = [7.5, 22];
  static ERROR_ZOOM = 20; // angle errors are fractions of a degree, invisible at true scale

  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = { present: false, burned: 0, points: [], spinning: false };
    this.shown = { burned: 0, present: 0 };
    this.angle = 0;
    this.last = 0;
    this.frame = 0;
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    const css = getComputedStyle(document.documentElement);
    const color = (name) => css.getPropertyValue(name).trim();
    this.color = { surface: color("--surface"), base: color("--base"), deep: color("--base-deep"), accent: color("--accent"), text: color("--text"), soft: color("--text-soft") };
    new ResizeObserver(() => this.resize()).observe(canvas);
  }

  set(state) {
    Object.assign(this.state, state);
    this.wake();
  }

  resize() {
    const box = this.canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const dpr = devicePixelRatio || 1;
    this.canvas.width = Math.round(box.width * dpr);
    this.canvas.height = Math.round(box.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = box.width;
    this.h = box.height;
    const wide = box.height > 320;
    this.cx = box.width * (wide ? 0.1 : 0.06);
    this.cy = box.height * (wide ? 0.5 : 0.56);
    this.scale = (box.width * (wide ? 0.82 : 0.86)) / DiscView.EDGE;
    this.track = this.paintTrack(dpr);
    this.wake();
  }

  /* The recorded track: rings of dashes, painted once and turned as an image. */
  paintTrack(dpr) {
    const reach = DiscView.EDGE * this.scale;
    const layer = document.createElement("canvas");
    layer.width = layer.height = Math.ceil(reach * 2 * dpr);
    const c = layer.getContext("2d");
    c.scale(dpr, dpr);
    c.translate(reach, reach);
    c.strokeStyle = this.color.accent;
    c.lineWidth = 1.6;
    let seed = 7;
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    for (let r = DiscView.DATA[0] * this.scale; r < DiscView.DATA[1] * this.scale; r += 2.6) {
      c.globalAlpha = 0.55 + random() * 0.45;
      c.setLineDash(Array.from({ length: 12 }, () => 3 + random() * 26));
      c.lineDashOffset = random() * 200;
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.stroke();
    }
    return layer;
  }

  wake() {
    if (!this.frame) this.frame = requestAnimationFrame((t) => this.step(t));
  }

  step(time) {
    this.frame = 0;
    if (!this.track) return;
    const dt = Math.min((time - this.last) / 1000, 0.05);
    this.last = time;
    const still = this.still.matches;
    let moving = false;
    for (const key of ["burned", "present"]) {
      const goal = Number(this.state[key]);
      const gap = goal - this.shown[key];
      if (still || Math.abs(gap) < 0.001) this.shown[key] = goal;
      else {
        this.shown[key] += gap * Math.min(dt * 6, 1);
        moving = true;
      }
    }
    if (this.state.spinning && !still) {
      this.angle += dt * 0.9;
      moving = true;
    }
    this.draw();
    if (moving) this.wake();
  }

  ring(from, to) {
    const c = this.ctx;
    c.beginPath();
    c.arc(this.cx, this.cy, to * this.scale, 0, Math.PI * 2);
    c.arc(this.cx, this.cy, from * this.scale, 0, Math.PI * 2, true);
  }

  draw() {
    const c = this.ctx, { cx, cy, scale, color } = this;
    const [inner, outer] = DiscView.DATA;
    c.clearRect(0, 0, this.w, this.h);

    // the empty place a disc goes
    c.strokeStyle = color.surface;
    c.lineWidth = 2;
    c.setLineDash([6, 8]);
    for (const r of [DiscView.EDGE, DiscView.HUB[0]]) {
      c.beginPath();
      c.arc(cx, cy, r * scale, 0, Math.PI * 2);
      c.stroke();
    }
    c.setLineDash([]);
    if (this.shown.present < 0.01) return;

    c.save();
    c.globalAlpha = this.shown.present;
    this.ring(DiscView.HUB[0], DiscView.EDGE);
    c.fillStyle = color.surface;
    c.fill();

    if (this.shown.burned > 0) {
      const reach = Math.sqrt(inner ** 2 + this.shown.burned * (outer ** 2 - inner ** 2));
      c.save();
      this.ring(inner, reach);
      c.clip();
      c.translate(cx, cy);
      c.rotate(this.angle);
      const size = DiscView.EDGE * scale;
      c.drawImage(this.track, -size, -size, size * 2, size * 2);
      c.restore();
      if (this.shown.burned < 0.999) {
        c.strokeStyle = color.text;
        c.lineWidth = 2;
        c.beginPath();
        c.arc(cx, cy, reach * scale, 0, Math.PI * 2);
        c.stroke();
        this.label(reach, `${reach.toFixed(1)} mm`);
      }
    }

    // reflections, turning with the disc
    const sheen = c.createConicGradient(this.angle * 0.35 - 0.6, cx, cy);
    for (const [at, alpha] of [[0, 0], [0.07, 0.2], [0.14, 0], [0.38, 0], [0.47, 0.13], [0.55, 0], [0.74, 0], [0.8, 0.08], [0.86, 0], [1, 0]]) {
      sheen.addColorStop(at, `rgba(255,255,255,${alpha})`);
    }
    this.ring(DiscView.HUB[0], DiscView.EDGE);
    c.fillStyle = sheen;
    c.fill();

    // clear hub and its rings
    this.ring(DiscView.HUB[0], DiscView.HUB[1]);
    c.globalAlpha = this.shown.present * 0.45;
    c.fillStyle = color.deep;
    c.fill();
    c.globalAlpha = this.shown.present;
    c.strokeStyle = color.soft;
    c.lineWidth = 1;
    for (const r of [DiscView.HUB[0], 17, DiscView.HUB[1], DiscView.EDGE]) {
      c.globalAlpha = this.shown.present * 0.35;
      c.beginPath();
      c.arc(cx, cy, r * scale, 0, Math.PI * 2);
      c.stroke();
    }
    c.restore();
    if (this.state.points.length) this.drawPoints();
  }

  label(radius, text) {
    const c = this.ctx;
    const x = this.cx + radius * this.scale;
    c.font = '600 13px "Segoe UI Variable Text", "Segoe UI", sans-serif';
    const width = c.measureText(text).width + 16;
    const left = Math.min(x - width / 2, this.w - width - 4);
    c.fillStyle = this.color.text;
    c.beginPath();
    c.roundRect(left, this.cy - 13, width, 26, 6);
    c.fill();
    c.fillStyle = this.color.deep;
    c.textBaseline = "middle";
    c.fillText(text, left + 8, this.cy + 1);
  }

  drawPoints() {
    const c = this.ctx, { cx, cy, scale, color } = this;
    const [inner, outer] = DiscView.DATA;
    c.strokeStyle = color.text;
    c.lineWidth = 1;
    c.beginPath();
    c.moveTo(cx + inner * scale, cy);
    c.lineTo(cx + outer * scale, cy);
    c.stroke();
    c.lineWidth = 2;
    c.fillStyle = color.text;
    c.strokeStyle = color.deep;
    for (const { r, err } of this.state.points) {
      const off = ((err || 0) * Math.PI / 180) * r * scale * DiscView.ERROR_ZOOM;
      c.beginPath();
      c.arc(cx + r * scale, cy + Math.max(-60, Math.min(60, off)), 5, 0, Math.PI * 2);
      c.fill();
      c.stroke();
    }
  }
}
