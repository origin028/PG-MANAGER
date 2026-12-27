import { Platform } from "react-native";
import { API_URL, freshAccess } from "./api";
import { DEMO } from "@/demo"; // DEMO-MODE

/** Receipts and exports we saved, plus the photo copies (ID cards, selfies) the pickers leave behind. */
const CACHE_DIRS = ["downloads", "ImagePicker", "ImageManipulator"];

export async function clearDownloads() {
  if (Platform.OS === "web") return;
  const { Directory, Paths } = await import("expo-file-system");
  for (const name of CACHE_DIRS) {
    try {
      const dir = new Directory(Paths.cache, name);
      if (dir.exists) dir.delete();
    } catch { /* a file still in use is cleared next time */ }
  }
}

/**
 * Downloads a protected file (receipt PDF, CSV export) with the user's token.
 * Browser: saves it like any download. Phone: saves to cache and opens the share sheet
 * (Save to Files, WhatsApp, email...).
 */
export async function downloadProtected(path: string, filename: string, mimeType: string) {
  if (DEMO) throw new Error("Downloads are not available in the demo."); // DEMO-MODE
  const access = await freshAccess();
  const headers: Record<string, string> = access ? { Authorization: `Bearer ${access}` } : {};
  const url = `${API_URL}/api/v1${path}`;
  if (Platform.OS === "web") {
    const res = await fetch(url, { headers });
    if (!res.ok) throw new Error("Download failed. Please try again.");
    const href = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = href; a.download = filename; a.click();
    URL.revokeObjectURL(href);
    return;
  }
  // Phone only: loaded here so the web bundle does not carry the file-system and share-sheet code.
  const [{ Directory, File, Paths }, Sharing] = await Promise.all([import("expo-file-system"), import("expo-sharing")]);
  const dir = new Directory(Paths.cache, "downloads");
  dir.create({ idempotent: true });
  const file = await File.downloadFileAsync(url, new File(dir, filename), { headers, idempotent: true });
  if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(file.uri, { mimeType, dialogTitle: filename });
}
