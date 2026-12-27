/**
 * Web-only styling that React Native can't express: the font, focus rings, hover feedback and the
 * skeleton shimmer. Opted into per element with `{...fx("hover")}`, which React Native Web turns
 * into a `data-fx` attribute. On iOS/Android `fx()` returns nothing.
 */
import { Platform } from "react-native";

export const WEB = Platform.OS === "web";

/** `<View {...fx("lift spot")} />` -- no-op on native. */
export function fx(names: string): object {
  return WEB ? { dataSet: { fx: names } } : {};
}

const CSS = `
@font-face{font-family:"Geist";src:url("/fonts/geist-latin.woff2") format("woff2");font-weight:100 900;font-display:swap}
:root{--bg:#f7f8f6;--ink:21,26,22;--accent:#23684a}
[data-theme="dark"]{--bg:#101311;--ink:237,241,238;--accent:#62b98a;color-scheme:dark}
html,body{background:var(--bg);-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
body *:not(svg):not(svg *){font-family:"Geist",ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif!important}
::selection{background:#23684a;color:#fdfefd}
*{scrollbar-width:thin;scrollbar-color:rgba(var(--ink),.2) transparent}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input:focus,textarea:focus,input:focus-visible,textarea:focus-visible{outline:none}

/* hover feedback on anything tappable */
[data-fx~="hover"],[data-fx~="press"]{transition:background-color .15s,border-color .15s,opacity .15s}
@media (hover:hover){
  [data-fx~="hover"]:hover{border-color:rgba(var(--ink),.28)!important}
  [data-fx~="press"]:hover{opacity:.86}
  [data-fx~="row"]:hover{background-color:rgba(var(--ink),.035)}
  [data-fx~="lift"]:hover{transform:translateY(-2px);box-shadow:0 10px 28px -12px rgba(var(--ink),.28)}
  [data-fx~="nav"]:hover{background-color:rgba(var(--ink),.045)}
  [data-fx~="nav"]:hover [data-fx~="navtile"]{transform:scale(1.06)}
}
[data-fx~="lift"]{transition:transform .18s ease,box-shadow .18s ease,border-color .15s,background-color .15s}
[data-fx~="nav"]{transition:background-color .15s}
[data-fx~="navtile"]{transition:transform .18s ease,background-color .15s}

/* skeleton shimmer */
[data-fx~="shimmer"]{overflow:hidden}
[data-fx~="shimmer"]::after{content:"";position:absolute;inset:0;transform:translateX(-100%);animation:fx-shimmer 1.4s infinite;
  background:linear-gradient(90deg,transparent,rgba(var(--ink),.05),transparent)}
@keyframes fx-shimmer{to{transform:translateX(100%)}}

@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media print{
  body *{visibility:hidden}
  #join-poster,#join-poster *{visibility:visible}
  #join-poster{position:fixed!important;inset:0;margin:auto!important;border:0!important}
}
`;

let installed = false;

/** Inject the stylesheet once (web only). */
export function installWebFx() {
  if (!WEB || installed || typeof document === "undefined") return;
  installed = true;
  const style = document.createElement("style");
  style.id = "fx-css";
  style.textContent = CSS;
  document.head.appendChild(style);
}

/** Keeps the page background and scrollbars in step with the light/dark toggle. */
export function setWebTheme(mode: "light" | "dark") {
  if (!WEB || typeof document === "undefined") return;
  document.documentElement.dataset.theme = mode;
}
