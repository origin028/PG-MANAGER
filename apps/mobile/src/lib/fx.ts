/**
 * Web-only visual effects, opted into per element with `{...fx("lift spot")}`.
 *
 * React Native Web turns `dataSet` into `data-*` attributes, so a single global stylesheet
 * (installed once below) can give elements hover lift, a cursor-following spotlight, frosted
 * glass, a sheen on buttons, shimmer on skeletons and 3D tilt -- all in CSS, with no per-frame
 * React work. On iOS/Android `fx()` returns nothing, so the phone app is untouched by this file.
 *
 * Effects only use CSS properties that React Native never writes inline (translate, box-shadow,
 * ::before/::after layers), so they don't fight Animated's inline `transform`.
 */
import { Platform } from "react-native";

export const WEB = Platform.OS === "web";

/** `<View {...fx("lift spot")} />` -- no-op on native. */
export function fx(names: string): object {
  return WEB ? { dataSet: { fx: names } } : {};
}

const CSS = `
@font-face{font-family:"Geist";src:url("/fonts/geist-latin.woff2") format("woff2");font-weight:100 900;font-display:swap}
html,body{background:#f5f5f1;-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;text-rendering:optimizeLegibility}
body *:not(svg):not(svg *){font-family:"Geist",ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif!important;font-feature-settings:"ss01","cv11"}
::selection{background:#2f6b47;color:#fdfdfb}
*{scrollbar-width:thin;scrollbar-color:rgba(18,19,16,.18) transparent}
*::-webkit-scrollbar{width:9px;height:9px}*::-webkit-scrollbar-thumb{background:rgba(18,19,16,.16);border-radius:9px;border:2px solid transparent;background-clip:padding-box}
:focus-visible{outline:2px solid #2f6b47!important;outline-offset:3px;border-radius:12px}
input:focus,textarea:focus{outline:none}

/* ambient backdrop: slow-drifting leaf and sand light behind every screen */
#fx-ambient{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden;background:var(--fx-bg,#f5f5f1)}
#fx-ambient i{position:absolute;border-radius:50%;filter:blur(90px);opacity:var(--fx-o,.55);will-change:transform}
#fx-ambient i:nth-child(1){width:46vw;height:46vw;right:-12vw;top:-18vw;background:radial-gradient(circle,var(--fx-a,#cfe3d4),transparent 68%);animation:fx-drift-a 26s ease-in-out infinite alternate}
#fx-ambient i:nth-child(2){width:38vw;height:38vw;left:-10vw;bottom:-14vw;background:radial-gradient(circle,var(--fx-b,#ece3d0),transparent 70%);animation:fx-drift-b 32s ease-in-out infinite alternate}
#fx-ambient i:nth-child(3){width:28vw;height:28vw;left:38vw;top:30vh;background:radial-gradient(circle,var(--fx-c,#e2ece6),transparent 70%);opacity:calc(var(--fx-o,.55) * .7);animation:fx-drift-c 38s ease-in-out infinite alternate}
#fx-ambient b{position:absolute;inset:0;opacity:.05;mix-blend-mode:multiply;background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3' stitchTiles='stitch'/></filter><rect width='100%' height='100%' filter='url(%23n)'/></svg>")}
@keyframes fx-drift-a{to{transform:translate3d(-9vw,7vh,0) scale(1.12)}}
@keyframes fx-drift-b{to{transform:translate3d(8vw,-9vh,0) scale(1.08)}}
@keyframes fx-drift-c{to{transform:translate3d(-12vw,-6vh,0) scale(.9)}}
#root,#root>div{position:relative;z-index:1}

/* hover lift */
[data-fx~="lift"]{transition:translate .45s cubic-bezier(.2,.8,.2,1),box-shadow .45s cubic-bezier(.2,.8,.2,1),border-color .3s}
[data-fx~="lift"]:hover{translate:0 -3px;box-shadow:0 22px 44px -22px rgba(18,19,16,.30),0 2px 6px -2px rgba(18,19,16,.08)!important}
[data-fx~="press"]{transition:translate .25s cubic-bezier(.2,.8,.2,1),background-color .2s}
[data-fx~="press"]:hover{translate:0 -1px}

/* cursor spotlight (position fed by the pointer listener below) */
[data-fx~="spot"]{isolation:isolate}
[data-fx~="spot"]::before{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;z-index:-1;opacity:0;transition:opacity .4s;
  background:radial-gradient(420px circle at var(--mx,50%) var(--my,50%),var(--fx-spot,rgba(47,107,71,.10)),transparent 60%)}
[data-fx~="spot"]:hover::before{opacity:1}

/* frosted glass */
[data-fx~="glass"]{background-color:var(--fx-glass,rgba(253,253,251,.62))!important;backdrop-filter:blur(22px) saturate(1.5);-webkit-backdrop-filter:blur(22px) saturate(1.5);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.7),0 1px 0 rgba(18,19,16,.04)}

[data-fx~="smoke"]{background-color:rgba(255,255,255,.07)!important;backdrop-filter:blur(16px) saturate(1.4);-webkit-backdrop-filter:blur(16px) saturate(1.4);box-shadow:inset 0 1px 0 rgba(255,255,255,.10)}

/* glow around dark hero cards */
[data-fx~="glow"]{box-shadow:0 30px 80px -30px rgba(47,107,71,.55),inset 0 1px 0 rgba(255,255,255,.08)!important}
[data-fx~="ring"]{box-shadow:0 0 0 1px rgba(18,19,16,.06),0 12px 32px -20px rgba(18,19,16,.25)!important}

/* sheen sweep on primary buttons */
[data-fx~="sheen"]{overflow:hidden}
[data-fx~="sheen"]::after{content:"";position:absolute;top:0;bottom:0;width:60%;left:-80%;pointer-events:none;
  background:linear-gradient(105deg,transparent,rgba(255,255,255,.28),transparent);transform:skewX(-18deg);transition:left .7s cubic-bezier(.2,.8,.2,1)}
[data-fx~="sheen"]:hover::after{left:130%}

/* skeleton shimmer */
[data-fx~="shimmer"]{overflow:hidden}
[data-fx~="shimmer"]::after{content:"";position:absolute;inset:0;transform:translateX(-100%);animation:fx-shimmer 1.4s infinite;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,.55),transparent)}
@keyframes fx-shimmer{to{transform:translateX(100%)}}

/* 3D tilt for photo cards (angles fed by the pointer listener) */
[data-fx~="tilt"]{transition:transform .5s cubic-bezier(.2,.8,.2,1);transform:perspective(900px) rotateX(var(--rx,0deg)) rotateY(var(--ry,0deg))}

[data-theme="dark"] #fx-ambient{--fx-bg:#0f100e;--fx-a:#1d3a28;--fx-b:#2a2419;--fx-c:#18241d;--fx-o:.7}
[data-theme="dark"] [data-fx~="glass"]{--fx-glass:rgba(24,25,22,.62);box-shadow:inset 0 1px 0 rgba(255,255,255,.06)}
[data-theme="dark"] [data-fx~="spot"]{--fx-spot:rgba(95,174,127,.14)}
[data-theme="dark"] body{background:#0f100e}

/* scroll-driven reveal: rises in as it enters the viewport (pure CSS, no JS per frame) */
@supports (animation-timeline:view()){
  [data-fx~="rise"]{animation:fx-rise linear both;animation-timeline:view();animation-range:entry 0% entry 55%}
  [data-fx~="parallax"]{animation:fx-par linear both;animation-timeline:view();animation-range:cover 0% cover 100%}
}
@keyframes fx-rise{from{opacity:0;translate:0 36px;scale:.98}to{opacity:1;translate:0 0;scale:1}}
@keyframes fx-par{from{translate:0 -6%}to{translate:0 6%}}

/* page-enter for every route change */
[data-fx~="page"]{animation:fx-page .6s cubic-bezier(.2,.8,.2,1) both}
@keyframes fx-page{from{opacity:0;translate:0 14px;filter:blur(6px)}to{opacity:1;translate:0 0;filter:blur(0)}}

/* live dot */
[data-fx~="pulse"]{animation:fx-pulse 2.2s ease-out infinite}
@keyframes fx-pulse{0%{box-shadow:0 0 0 0 rgba(47,107,71,.55)}70%{box-shadow:0 0 0 10px rgba(47,107,71,0)}100%{box-shadow:0 0 0 0 rgba(47,107,71,0)}}

@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}[data-fx~="tilt"]{transform:none}}
`;

let installed = false;

/** Inject the stylesheet, the ambient layer and the pointer tracker once (web only). */
export function installWebFx() {
  if (!WEB || installed || typeof document === "undefined") return;
  installed = true;
  const style = document.createElement("style");
  style.id = "fx-css";
  style.textContent = CSS;
  document.head.appendChild(style);

  const amb = document.createElement("div");
  amb.id = "fx-ambient";
  amb.setAttribute("aria-hidden", "true");
  amb.innerHTML = "<i></i><i></i><i></i><b></b>";
  document.body.prepend(amb);

  // One listener for every spotlight / tilt element on the page.
  let raf = 0;
  let last: PointerEvent | null = null;
  window.addEventListener("pointermove", (e) => {
    last = e;
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      const ev = last;
      if (!ev) return;
      const el = (ev.target as Element | null)?.closest?.('[data-fx~="spot"],[data-fx~="tilt"]') as HTMLElement | null;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const x = ev.clientX - r.left, y = ev.clientY - r.top;
      el.style.setProperty("--mx", `${x}px`);
      el.style.setProperty("--my", `${y}px`);
      if (el.dataset.fx?.includes("tilt")) {
        el.style.setProperty("--ry", `${((x / r.width) - 0.5) * 10}deg`);
        el.style.setProperty("--rx", `${(0.5 - (y / r.height)) * 8}deg`);
      }
    });
  }, { passive: true });
  window.addEventListener("pointerout", (e) => {
    const el = (e.target as Element | null)?.closest?.('[data-fx~="tilt"]') as HTMLElement | null;
    if (el && !el.contains(e.relatedTarget as Node)) { el.style.setProperty("--rx", "0deg"); el.style.setProperty("--ry", "0deg"); }
  }, { passive: true });
}

/** Keeps the ambient layer and glass in step with the light/dark toggle. */
export function setWebTheme(mode: "light" | "dark") {
  if (!WEB || typeof document === "undefined") return;
  document.documentElement.dataset.theme = mode;
}
