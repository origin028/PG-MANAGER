import { ImageManipulator, SaveFormat } from "expo-image-manipulator";
import * as ImagePicker from "expo-image-picker";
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
const JPEG_QUALITY = 0.85;

/** For photos with no small print to read: well under the server's 700KB cap however detailed the scene. */
export const SNAPSHOT = { width: 1200, quality: 0.7 };

/** Opens the camera (or library) and returns a resized, compressed JPEG ready for upload. */
export async function pickImage(source: "camera" | "library", front = false, size = { width: MAX_WIDTH, quality: JPEG_QUALITY }): Promise<Picked | null> {
  const opts: ImagePicker.ImagePickerOptions = { mediaTypes: ["images"], quality: 0.7, allowsEditing: false, cameraType: front ? ImagePicker.CameraType.front : ImagePicker.CameraType.back };
  if (source === "camera" && Platform.OS !== "web") {
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) throw new Error("Camera permission is needed. You can also choose from your photos.");
  }
  const res = source === "camera" && Platform.OS !== "web" ? await ImagePicker.launchCameraAsync(opts) : await ImagePicker.launchImageLibraryAsync(opts);
  if (res.canceled || !res.assets?.[0]) return null;
  const a = res.assets[0];
  const rendered = await ImageManipulator.manipulate(a.uri).resize({ width: size.width }).renderAsync();
  const resized = await rendered.saveAsync({ format: SaveFormat.JPEG, compress: size.quality });
  return { uri: resized.uri, name: a.fileName ?? "photo.jpg", type: "image/jpeg" };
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
