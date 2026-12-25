package com.originliving.facedetector

import android.net.Uri
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.face.FaceDetection
import com.google.mlkit.vision.face.FaceDetectorOptions
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

/**
 * On-device Google ML Kit face detector for Resident Signup selfie validation.
 * Runs inside Expo development / preview / production Android builds.
 */
class FaceDetectorModule : Module() {
  private val detector by lazy {
    val options = FaceDetectorOptions.Builder()
      .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_FAST)
      .setMinFaceSize(0.22f)
      .build()
    FaceDetection.getClient(options)
  }

  override fun definition() = ModuleDefinition {
    Name("FaceDetector")

    AsyncFunction("detectFacesAsync") { uriString: String, promise: Promise ->
      val context = appContext.reactContext
      if (context == null) {
        promise.reject("NO_CONTEXT", "React context unavailable.", null)
        return@AsyncFunction
      }
      val image = try {
        InputImage.fromFilePath(context, Uri.parse(uriString))
      } catch (e: Throwable) {
        promise.reject("INVALID_IMAGE", e.message ?: "Could not load image.", e)
        return@AsyncFunction
      }

      val upright = image.rotationDegrees == 0 || image.rotationDegrees == 180
      val imgW = if (upright) image.width else image.height
      val imgH = if (upright) image.height else image.width

      detector.process(image)
        .addOnSuccessListener { faces ->
          val list = faces.map { f ->
            val b = f.boundingBox
            mapOf(
              "left" to b.left.toDouble(),
              "top" to b.top.toDouble(),
              "right" to b.right.toDouble(),
              "bottom" to b.bottom.toDouble(),
              "headEulerAngleY" to f.headEulerAngleY.toDouble(),
              "headEulerAngleZ" to f.headEulerAngleZ.toDouble(),
            )
          }
          promise.resolve(
            mapOf(
              "imageWidth" to imgW.toDouble(),
              "imageHeight" to imgH.toDouble(),
              "faces" to list,
            ),
          )
        }
        .addOnFailureListener { e ->
          promise.reject("DETECTION_FAILED", e.message ?: "Face detection failed.", e)
        }
    }
  }
}
