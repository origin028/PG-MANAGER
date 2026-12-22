/** Checks build-env.js: release builds refuse demo mode and missing/local server addresses. Run: node build-env.check.js */
const { problems } = require("./build-env");
const eas = require("./eas.json").build;
const cases = [
  [{}, 0], [{ EAS_BUILD_PROFILE: "development" }, 0],
  [{ EAS_BUILD_PROFILE: "production" }, 3],
  [{ EAS_BUILD_PROFILE: "production", EXPO_PUBLIC_API_URL: "http://localhost:8000", EXPO_PUBLIC_APP_URL: "https://a.b", EXPO_PUBLIC_WEBSITE_URL: "https://w.c" }, 1],
  [{ EAS_BUILD_PROFILE: "production", EXPO_PUBLIC_API_URL: "https://x.y", EXPO_PUBLIC_APP_URL: "https://a.b", EXPO_PUBLIC_WEBSITE_URL: "https://w.c", EXPO_PUBLIC_DEMO: "1" }, 1],
  [{ VERCEL_ENV: "production", EXPO_PUBLIC_API_URL: "https://x.y", EXPO_PUBLIC_WEBSITE_URL: "https://w.c" }, 0],
  [{ VERCEL_ENV: "production", EXPO_PUBLIC_DEMO: "1", EXPO_PUBLIC_API_URL: "https://x.y", EXPO_PUBLIC_WEBSITE_URL: "https://w.c" }, 1],
  [{ VERCEL_ENV: "preview" }, 0],
  [{ EAS_BUILD_PROFILE: "demo" }, 1],
];
// Every profile in eas.json passes once the website address is known (set it as an EAS env var or in eas.json).
for (const [p, env] of Object.entries(eas)) cases.push([{ EAS_BUILD_PROFILE: p, EXPO_PUBLIC_WEBSITE_URL: "https://w.c", ...env.env }, 0]);
let bad = 0;
for (const [env, n] of cases) { const got = problems(env); if (got.length !== n) { bad++; console.log("FAIL", env, got); } }
console.log(bad ? `${bad} failed` : `all ${cases.length} ok`);
process.exit(bad ? 1 : 0);
