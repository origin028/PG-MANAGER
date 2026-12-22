/** EXPO_PUBLIC_APP_VARIANT=admin builds the staff-only app (separate bundle id, icon and
 * scheme) from the same codebase as the resident app, so the public APK never ships an
 * owner/kitchen login path. See eas.json for the build profiles that set this. */
const isAdmin = process.env.EXPO_PUBLIC_APP_VARIANT === "admin";

// Production builds stop here if the server address is missing or local, or demo mode is on.
require("./build-env").checkBuildEnv();

module.exports = {
  expo: {
    name: isAdmin ? "Smart Group Admin" : "Smart Group PG's",
    slug: "origin-living",
    version: "1.0.0",
    orientation: "portrait",
    icon: isAdmin ? "./assets/images/smart_group_admin_logo.jpg" : "./assets/icon.png",
    userInterfaceStyle: "light",
    ios: {
      supportsTablet: false,
      bundleIdentifier: isAdmin ? "com.originliving.admin" : "com.originliving.app",
      infoPlist: {
        NSCameraUsageDescription: "Take photos of your ID documents for KYC and of issues for complaints.",
        NSPhotoLibraryUsageDescription: "Choose ID documents and complaint photos.",
        NSFaceIDUsageDescription: "Unlock the owner dashboard with Face ID.",
        LSApplicationQueriesSchemes: ["upi", "phonepe", "gpay", "tez", "paytm", "bhim", "navi", "whatsapp"],
      },
    },
    android: {
      adaptiveIcon: {
        backgroundColor: "#FDFDFB",
        foregroundImage: "./assets/android-icon-foreground.png",
        backgroundImage: "./assets/android-icon-background.png",
        monochromeImage: "./assets/android-icon-monochrome.png",
      },
      predictiveBackGestureEnabled: false,
      package: isAdmin ? "com.originliving.admin" : "com.originliving.app",
      // No microphone: the app never records audio or video. blockedPermissions also strips it if
      // any library's own manifest asks for it (expo-camera/expo-image-picker would by default).
      permissions: [
        "android.permission.USE_BIOMETRIC",
        "android.permission.USE_FINGERPRINT",
        "android.permission.CAMERA",
      ],
      blockedPermissions: ["android.permission.RECORD_AUDIO"],
    },
    web: {
      favicon: "./assets/favicon.png",
      bundler: "metro",
      output: "single",
    },
    plugins: [
      ["expo-router", { sitemap: false }],
      "expo-secure-store",
      ["expo-image-picker", {
        photosPermission: "Choose ID documents and complaint photos.",
        cameraPermission: "Take photos of your ID documents and complaints.",
        microphonePermission: false,
      }],
      ["expo-local-authentication", { faceIDPermission: "Unlock the owner dashboard with Face ID." }],
      "expo-status-bar",
      "expo-image",
      "expo-font",
      ["expo-camera", {
        cameraPermission: "Scan resident meal passes and take photos of documents.",
        microphonePermission: false,
        recordAudioAndroid: false,
      }],
      "expo-sharing",
      ["expo-notifications", { color: "#2f6b47" }],
      "./plugins/withUpiAndroidQueries",
    ],
    scheme: isAdmin ? "smartgroupadmin" : "originliving",
    backgroundColor: "#f5f5f1",
    extra: {
      router: { asyncRoutes: { web: true } },
      eas: { projectId: "cc633c91-cf8f-4fe1-bbd3-f5432117bdda" },
    },
    owner: "dibya14",
  },
};
