const { createRunOncePlugin, withAndroidManifest } = require("expo/config-plugins");

// Verified Android package identifiers for Direct UPI Intent app visibility (Android 11+ API 30+)
const UPI_PACKAGE_NAMES = [
  "com.google.android.apps.nbu.paisa.user", // Google Pay
  "com.phonepe.app", // PhonePe
  "com.naviapp", // Navi
  "net.one97.paytm", // Paytm
  "in.org.npci.upiapp", // BHIM
];

function ensureUpiQueries(androidManifest) {
  const manifest = androidManifest.manifest ?? (androidManifest.manifest = {});
  if (!Array.isArray(manifest.queries) || manifest.queries.length === 0) {
    manifest.queries = [{}];
  }
  const queriesNode = manifest.queries[0];

  const intents = Array.isArray(queriesNode.intent) ? queriesNode.intent : (queriesNode.intent = []);
  const hasUpiIntent = intents.some((entry) => {
    const actions = entry?.action ?? [];
    const data = entry?.data ?? [];
    return (
      actions.some((a) => a?.$?.["android:name"] === "android.intent.action.VIEW") &&
      data.some((d) => d?.$?.["android:scheme"] === "upi")
    );
  });
  if (!hasUpiIntent) {
    intents.push({
      action: [{ $: { "android:name": "android.intent.action.VIEW" } }],
      data: [{ $: { "android:scheme": "upi" } }],
    });
  }

  const packages = Array.isArray(queriesNode.package) ? queriesNode.package : (queriesNode.package = []);
  for (const pkgName of UPI_PACKAGE_NAMES) {
    const exists = packages.some((entry) => entry?.$?.["android:name"] === pkgName);
    if (!exists) {
      packages.push({ $: { "android:name": pkgName } });
    }
  }

  return androidManifest;
}

const withUpiAndroidQueries = (config) =>
  withAndroidManifest(config, (cfg) => {
    cfg.modResults = ensureUpiQueries(cfg.modResults);
    return cfg;
  });

module.exports = createRunOncePlugin(withUpiAndroidQueries, "with-upi-android-queries", "1.0.0");
