/** Refuses to build a release with settings that would ship a broken or fake app.
 * Release = any EAS build profile except "demo" and "development", or a Vercel production deploy.
 * The demo profile is the only one allowed (and required) to set EXPO_PUBLIC_DEMO=1. */
const LOCAL = /^(https?:\/\/)?(localhost|127\.|0\.0\.0\.0|10\.|192\.168\.|\[?::1\]?)/i;

function problems(env) {
  const profile = env.EAS_BUILD_PROFILE;
  const vercelProd = env.VERCEL_ENV === "production";
  const out = [];
  if (profile === "demo") {
    if (env.EXPO_PUBLIC_DEMO !== "1") out.push('the "demo" profile must set EXPO_PUBLIC_DEMO=1');
    return out;
  }
  if (!(profile && profile !== "development") && !vercelProd) return out; // local dev, Expo Go, tests
  const where = profile ? `EAS profile "${profile}"` : "Vercel production";
  if (env.EXPO_PUBLIC_DEMO === "1") out.push(`${where}: EXPO_PUBLIC_DEMO=1 is only for the "demo" profile`);
  const api = (env.EXPO_PUBLIC_API_URL ?? "").trim();
  if (!api) out.push(`${where}: EXPO_PUBLIC_API_URL is not set`);
  else if (LOCAL.test(api) || !/^https:\/\//i.test(api)) out.push(`${where}: EXPO_PUBLIC_API_URL must be a public https address, not ${api}`);
  // The web app uses its own address for join links; phone builds have no address to fall back on.
  const app = (env.EXPO_PUBLIC_APP_URL ?? "").trim();
  if (profile && !app) out.push(`${where}: EXPO_PUBLIC_APP_URL is not set (join links and QR posters need it)`);
  else if (app && (LOCAL.test(app) || !/^https:\/\//i.test(app))) out.push(`${where}: EXPO_PUBLIC_APP_URL must be a public https address, not ${app}`);
  // The ID consent box and the Me screen link to the Privacy Policy and Terms on the website.
  const site = (env.EXPO_PUBLIC_WEBSITE_URL ?? "").trim();
  if (!site) out.push(`${where}: EXPO_PUBLIC_WEBSITE_URL is not set (the Privacy Policy link needs it)`);
  else if (LOCAL.test(site) || !/^https:\/\//i.test(site)) out.push(`${where}: EXPO_PUBLIC_WEBSITE_URL must be a public https address, not ${site}`);
  return out;
}

function checkBuildEnv(env = process.env) {
  const p = problems(env);
  if (p.length) throw new Error(`Refusing to build:\n- ${p.join("\n- ")}`);
}

module.exports = { checkBuildEnv, problems };
