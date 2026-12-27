import type { ImagePickerOptions } from "expo-image-picker";
import { Platform } from "react-native";

export type Picked = { uri: string; name: string; type: string };

// A modern phone photo is several megapixels; JPEG `quality` alone doesn't bound file size
// (a detailed photo at 0.7 quality can still be multiple MB), which is what was making
// ordinary photos trip the backend's ~700KB KYC-document cap. Resizing to a fixed width
// first is what actually keeps the result small and predictable. Quality is kept high --
// an ID card is mostly flat color and small text, which still compresses well even at 0.85,
// and that's exactly the detail that needs to stay legible (an earlier, more aggressive
// 1280px/0.6 pass was unreadably blurry).
const MAX_WIDTH = 1600;
// Busy photos still come out above the server's limit at 0.85, so step down until one fits.
const JPEG_QUALITIES = [0.85, 0.7, 0.55, 0.4];
const MAX_BYTES = 700_000;

/** For photos with no small print to read: well under the server's 700KB cap however detailed the scene. */
export const SNAPSHOT = { width: 1200, quality: 0.7 };

/** Opens the camera (or library) and returns a resized, compressed JPEG ready for upload. */
export async function pickImage(source: "camera" | "library", front = false, size = { width: MAX_WIDTH, quality: JPEG_QUALITIES[0] }): Promise<Picked | null> {
  // Loaded on first use so the picker and resizer stay out of the first page load.
  const [ImagePicker, { ImageManipulator, SaveFormat }] = await Promise.all([import("expo-image-picker"), import("expo-image-manipulator")]);
  const opts: ImagePickerOptions = { mediaTypes: ["images"], quality: 0.7, allowsEditing: false, cameraType: front ? ImagePicker.CameraType.front : ImagePicker.CameraType.back };
  if (source === "camera" && Platform.OS !== "web") {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) throw new Error("Camera permission is needed. You can also choose from your photos.");
  }
  const res = source === "camera" && Platform.OS !== "web" ? await ImagePicker.launchCameraAsync(opts) : await ImagePicker.launchImageLibraryAsync(opts);
  if (res.canceled || !res.assets?.[0]) return null;
  const a = res.assets[0];
  const rendered = await ImageManipulator.manipulate(a.uri).resize({ width: size.width }).renderAsync();
  let resized = null;
  for (const compress of JPEG_QUALITIES.filter((q) => q <= size.quality)) {
    resized = await rendered.saveAsync({ format: SaveFormat.JPEG, compress, base64: true });
    if (((resized.base64?.length ?? 0) * 3) / 4 <= MAX_BYTES) break;
  }
  return { uri: resized!.uri, name: a.fileName ?? "photo.jpg", type: "image/jpeg" };
}

/** Appends a picked file to FormData on native (uri object) and web (Blob). */
export async function appendFile(form: FormData, field: string, f: Picked) {
  const ext = f.type.includes("png") ? "png" : f.type.includes("pdf") ? "pdf" : "jpg";
  const name = `${field}.${ext}`;
  if (Platform.OS === "web") {
    const blob = await (await fetch(f.uri)).blob();
    form.append(field, blob, name);
  } else {
    form.append(field, { uri: f.uri, name, type: f.type } as unknown as Blob);
  }
}
