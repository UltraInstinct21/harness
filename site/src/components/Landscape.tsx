import { useEffect, useRef } from "react";

const W = 560,
  H = 242;
type Brush = (
  x: number,
  y: number,
  w: number,
  h: number,
  color: string,
) => void;

function brush(ctx: CanvasRenderingContext2D): Brush {
  return (x, y, w, h, color) => {
    ctx.fillStyle = color;
    ctx.fillRect(Math.floor(x), Math.floor(y), Math.ceil(w), Math.ceil(h));
  };
}

// Paint the valley once at native pixel resolution. Only the birds and reflections move.
function valley(margin: number) {
  const canvas = document.createElement("canvas");
  canvas.width = W + margin * 2;
  canvas.height = H;
  const ctx = canvas.getContext("2d")!;
  ctx.translate(margin, 0);
  const box = brush(ctx);
  let seed = 189;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const glow = ctx.createRadialGradient(376, 112, 8, 376, 112, 219);
  glow.addColorStop(0, "#675180");
  glow.addColorStop(0.46, "#303456");
  glow.addColorStop(1, "#161e31");
  ctx.fillStyle = glow;
  ctx.fillRect(-margin, 0, canvas.width, H);
  // Keep bright stars clear of the headline on the left.
  for (let i = 0; i < 132; i++)
    box(rand() * 280 + 280, rand() * 120, 1, 1, "#f8d8ae");
  for (let y = -39; y <= 39; y++) {
    const r = Math.round(Math.sqrt(39 * 39 - y * y));
    box(364 - r, 107 + y, r * 2 + 1, 1, "#fff0c6");
  }
  function cloud(x: number, y: number, w: number, h: number) {
    const top = "#595579",
      bottom = "#464568";
    for (let i = 0; i < w; i += 3) {
      const d = i / w;
      const n =
        Math.sin(d * 3.14) *
        (0.63 +
          0.23 * Math.sin(d * 16) +
          0.1 * Math.cos(d * 29) +
          rand() * 0.09);
      const height = Math.floor(n * h);
      box(x + i, y - height, 3, height, top);
      box(x + i, y - height * 0.45, 3, height * 0.45, bottom);
    }
    for (let i = 0; i < 6; i++)
      box(x + rand() * w - w * 0.2, y + rand() * 6, rand() * w * 0.45, 1, top);
  }
  cloud(461, 57, 136, 41);
  cloud(277, 53, 54, 9);
  cloud(292, 102, 56, 14);
  cloud(391, 89, 61, 9);
  cloud(323, 121, 96, 5);
  const ink = "#0a1325",
    fir = "#131e38";
  function pine(x: number, base: number, height: number, c: string) {
    const h = Math.floor(height);
    box(x, base - h, Math.max(1, h / 32), h, c);
    for (let i = 3; i < h * 0.93; i++) {
      const b = (i / h) * 7;
      const w =
        1 +
        Math.floor(i * 0.19 * (0.25 + (b % 1) * 0.98) * (0.76 + rand() * 0.39));
      box(x - w, base - h + i, w * 2 + 1, 1, c);
      if (i > 10)
        for (const sign of [-1, 1])
          box(x + sign * w, base - h + i, 1, rand() * 3, c);
    }
  }
  // A ridgeline is a set of hand-placed peaks, roughened at three scales.
  function ridge(points: number[][], color: string, light: string, trees = 0) {
    if (margin) {
      points.unshift([-margin, points[0][1] - 24]);
      points.push([W + margin, points[points.length - 1][1] - 26]);
    }
    let j = 1;
    for (let x = -margin; x < W + margin; x++) {
      while (x > points[j][0]) j++;
      const [a, b] = points[j - 1],
        [c, d] = points[j];
      const y = Math.round(
        b +
          ((d - b) * (x - a)) / (c - a) +
          1.9 * Math.sin(x * 0.18) +
          1.3 * Math.cos(x * 0.42) +
          rand() * 2,
      );
      box(x, y, 1, H, color);
      if (!trees && (d - b) * (x - 364) > 0) {
        box(x, y, 1, 1 + rand() * 4 + 9 * Math.pow(Math.sin(x / 9), 2), light);
        if (rand() > 0.6) box(x, y + 5 + rand() * 14, 1, rand() * 3, light);
      }
      if (trees && rand() < 0.37) pine(x, y + 3, 3 + rand() * trees, color);
    }
  }
  ridge(
    [
      [0, 188],
      [80, 198],
      [195, 192],
      [252, 141],
      [260, 145],
      [290, 116],
      [307, 127],
      [319, 122],
      [347, 148],
      [393, 139],
      [418, 107],
      [430, 112],
      [483, 70],
      [500, 88],
      [560, 61],
    ],
    "#5a4c70",
    "#82739c",
  );
  ridge(
    [
      [0, 192],
      [130, 204],
      [202, 185],
      [233, 169],
      [281, 135],
      [304, 153],
      [320, 150],
      [350, 163],
      [397, 139],
      [413, 143],
      [453, 113],
      [470, 120],
      [534, 77],
      [560, 93],
    ],
    "#433d61",
    "#66577e",
  );
  ridge(
    [
      [0, 176],
      [87, 198],
      [159, 198],
      [213, 189],
      [272, 159],
      [329, 178],
      [398, 159],
      [478, 140],
      [560, 99],
    ],
    "#393355",
    "",
    6,
  );
  ridge(
    [
      [0, 189],
      [120, 205],
      [191, 195],
      [249, 178],
      [305, 188],
      [360, 180],
      [434, 172],
      [560, 117],
    ],
    "#292946",
    "",
    9,
  );
  const water = ctx.createLinearGradient(0, 187, 0, H);
  water.addColorStop(0, "#776897");
  water.addColorStop(1, "#272e50");
  ctx.fillStyle = water;
  ctx.fillRect(-margin, 187, canvas.width, H);
  for (let i = 0; i < 530; i++)
    box(
      rand() * 418,
      187 + rand() * 56,
      rand() * 14,
      1,
      rand() > 0.48 ? "#9488ad" : "#56517e",
    );
  for (let i = 0; i < 145; i++)
    box(
      358 + (rand() - 0.5) * rand() * 92,
      187 + rand() * 56,
      rand() * 14,
      1,
      "#ffe2b6",
    );
  for (let x = 0; x < 306; x++) {
    const y =
      197 +
      6 * Math.sin(x / 76) +
      2 * Math.sin(x / 11) +
      Math.max(0, 220 - x) * 0.06;
    box(x, y - 4, 1, 5, "#232540");
    if (rand() < 0.55) pine(x, y, 4 + rand() * ((306 - x) / 18), "#232540");
  }
  // Extend the forest beyond the central composition on wide displays.
  for (let x = 0; x < margin; x += 2) {
    const wave = Math.sin(x / 34) * 23 + Math.cos(x / 11) * 5;

    pine(-x, 220, 45 + rand() * 48 + wave, fir);
    pine(W + x, 222, 113 + rand() * 50 + wave, fir);
    if (x % 12 === 0) {
      pine(-x, 225, 60 + rand() * 66 - wave, ink);
      pine(W + x, 229, 118 + rand() * 76 - wave, ink);
    }
  }
  for (let i = 0; i < 77; i++)
    pine(443 + rand() * 130, 212, 36 + rand() * 64, fir);
  for (let i = 0; i < 120; i++) pine(rand() * 180, 240, 11 + rand() * 35, fir);
  for (const [x, h] of [
    [2, 111],
    [18, 73],
    [48, 38],
    [60, 27],
    [88, 35],
    [139, 28],
    [480, 86],
    [504, 123],
    [529, 108],
    [549, 178],
    [560, 135],
  ])
    pine(x, 223, h, ink);
  for (let x = -margin; x < W + margin; x++) {
    const edge =
      x < 279
        ? 207 + Math.max(x, -80) * 0.19
        : x < 386
          ? 252
          : 194 - (Math.min(x, 640) - 386) * 0.115;
    const y = Math.round(
      edge + Math.sin(x * 0.13) * 2 + Math.cos(x * 0.041) * 3 + rand() * 2,
    );
    box(x, y, 1, H, ink);
    box(x, y, 1, rand() * 5, fir);
    if (rand() > 0.46) box(x, y - rand() * 5, 1, 5, ink);
    if (x > 389 && rand() > 0.4) box(x, y - 1, 1, rand() * 2, "#966080");
    if (rand() > 0.88) box(x, y - rand() * 6, 2, 2, "#ffd992");
    if (x > 385 && x < 467 && rand() > 0.6)
      box(x, y + 6 + rand() * 16, 2, rand() * 10, fir);
  }
  for (let k = 0; k < 4; k++) {
    box(387 + k * 8, 196 + k * 10, 30, 12, ink);
    box(389 + k * 8, 196 + k * 10, 6 + k * 3, 2, fir);
  }
  // Undercut rock beneath the grassy edge.
  for (let y = 202; y < H; y++) {
    const x = 387 + Math.round((y - 202) * 0.55 + 4 * Math.sin(y * 0.55));
    box(384, y, x - 384, 1, "#403657");
    box(x, y, 3, 1, fir);
  }
  return canvas;
}

export function Landscape() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext("2d")!;
    const box = brush(ctx);
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    let base: HTMLCanvasElement;
    let margin = 0;
    let tick = 7;
    function draw() {
      ctx.drawImage(base, -margin, 0);
      for (const [dx, dy] of [
        [0, 0],
        [16, 6],
        [28, -3],
        [47, 2],
        [33, 10],
      ]) {
        const x = 301 + dx + Math.sin(tick * 0.023) * 11,
          y = 75 + dy + Math.sin(tick * 0.06 + dx) * 2;
        for (let i = -3; i <= 3; i++)
          box(
            x + i,
            y - Math.abs(i) * Math.cos(tick * 0.54 + dx) * 0.64,
            1,
            1,
            "#ffe6be",
          );
      }
      for (let i = 0; i < 25; i++) {
        const x = 313 + ((i * 19) % 84),
          y = 190 + ((i * 13) % 50);
        if (Math.sin(tick * 0.22 + i) > 0)
          box(x, y, 3 + Math.sin(tick * 0.22 + i) * 6, 1, "#fff8d2");
      }
      tick++;
    }
    function resize() {
      const extra = Math.max(
        0,
        Math.round(
          ((canvas.clientWidth * H) / Math.max(1, canvas.clientHeight) - W) / 2,
        ),
      );
      if (base && extra === margin) return;
      margin = extra;
      canvas.width = W + 2 * margin;
      ctx.translate(margin, 0);
      base = valley(margin);
      draw();
    }
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    let timer: number | undefined;
    function motion() {
      clearInterval(timer);
      if (reduced.matches) return;
      timer = window.setInterval(() => {
        if (!document.hidden && canvas.getBoundingClientRect().bottom > 0)
          draw();
      }, 110);
    }
    motion();
    reduced.addEventListener("change", motion);
    return () => {
      clearInterval(timer);
      observer.disconnect();
      reduced.removeEventListener("change", motion);
    };
  }, []);
  return <canvas ref={ref} width={W} height={H} aria-hidden="true" />;
}
