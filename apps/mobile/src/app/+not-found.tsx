import { Redirect } from "expo-router";

/** Unknown links go home. Expo's built-in page would open above the root layout, and so above the owner lock. */
export default function NotFound() {
  return <Redirect href="/" />;
}
