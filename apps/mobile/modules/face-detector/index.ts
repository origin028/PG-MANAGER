import { requireOptionalNativeModule } from "expo-modules-core";

export type DetectedFace = {
  left: number;
  top: number;
  right: number;
  bottom: number;
  headEulerAngleY?: number;
  headEulerAngleZ?: number;
};

export type FaceDetectionResult = {
  imageWidth: number;
  imageHeight: number;
  faces: DetectedFace[];
};

type FaceDetectorNativeModule = {
  detectFacesAsync(uri: string): Promise<FaceDetectionResult>;
};

const NativeFaceDetector = requireOptionalNativeModule<FaceDetectorNativeModule>("FaceDetector");

export function hasNativeFaceDetectorModule(): boolean {
  return NativeFaceDetector != null;
}

export async function detectFacesAsync(uri: string): Promise<FaceDetectionResult | null> {
  if (!NativeFaceDetector?.detectFacesAsync) return null;
  return NativeFaceDetector.detectFacesAsync(uri);
}

/**
 * Pure geometry check determining whether a real detected face is properly centered,
 * sized, and front-facing inside the vertically oriented oval selfie guide.
 */
export function evaluateFaceInGuide(result: FaceDetectionResult | null): { ready: boolean; message: string } {
  if (!result || result.imageWidth <= 0 || result.imageHeight <= 0) {
    return { ready: false, message: "Position your face inside the oval" };
  }
  const { faces, imageWidth, imageHeight } = result;
  if (!faces.length) {
    return { ready: false, message: "Position your face inside the oval" };
  }
  if (faces.length > 1) {
    return { ready: false, message: "Only one face should be in frame" };
  }

  const f = faces[0];
  const fw = (f.right - f.left) / imageWidth;
  const fh = (f.bottom - f.top) / imageHeight;
  const cx = (f.left + f.right) / 2 / imageWidth;
  const cy = (f.top + f.bottom) / 2 / imageHeight;
  const rx = (cx - 0.5) / 0.16;
  const ry = (cy - 0.48) / 0.22;
  const ellipseDist = rx * rx + ry * ry;

  if (fw < 0.24 || fh < 0.2) {
    return { ready: false, message: "Move closer to the camera" };
  }
  if (fw > 0.85 || fh > 0.82) {
    return { ready: false, message: "Move slightly back" };
  }
  if (ellipseDist > 1.0) {
    return { ready: false, message: "Center your face inside the oval" };
  }
  if (Math.abs(f.headEulerAngleY ?? 0) > 22 || Math.abs(f.headEulerAngleZ ?? 0) > 20) {
    return { ready: false, message: "Look straight at the camera" };
  }
  return { ready: true, message: "Face positioned" };
}
