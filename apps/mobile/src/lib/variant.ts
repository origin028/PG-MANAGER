/** Which build this bundle is: the public resident APK/web app, or the staff-only admin
 * build (owner + kitchen). Set per EAS/Vercel build via EXPO_PUBLIC_APP_VARIANT; see
 * app.config.js and eas.json. Keeps the owner/kitchen login path out of the resident app
 * entirely, rather than just hiding a button. */
export const IS_ADMIN_APP = process.env.EXPO_PUBLIC_APP_VARIANT === "admin";
