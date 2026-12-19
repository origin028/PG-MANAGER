import { router } from "expo-router";

/** Back, or home when there is nothing to go back to (the page was opened from an email or a bookmark). */
export function goBack() {
  if (router.canGoBack()) router.back();
  else router.replace("/");
}
