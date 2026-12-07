package com.originliving.upiintent

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.net.Uri
import android.os.Build
import expo.modules.kotlin.Promise
import expo.modules.kotlin.functions.Queues
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

private const val UPI_REQUEST_CODE = 4401

class UpiIntentModule : Module() {
  private var pendingPromise: Promise? = null
  private var pendingPackageName: String? = null
  private var pendingUsedChooser: Boolean = false
  private var pendingFallbackUsed: Boolean = false

  override fun definition() = ModuleDefinition {
    Name("UpiIntent")

    AsyncFunction("getInstalledUpiAppsAsync") { ->
      val context = appContext.reactContext ?: return@AsyncFunction emptyList<Map<String, String>>()
      val pm = context.packageManager
      val probeUri = Uri.parse("upi://pay?pa=probe@upi&am=1.00&cu=INR")
      val probeIntent = Intent(Intent.ACTION_VIEW, probeUri)

      val resolved = try {
        queryHandlers(pm, probeIntent)
      } catch (_: Throwable) {
        emptyList()
      }

      val seen = HashSet<String>()
      val out = ArrayList<Map<String, String>>()
      for (info in resolved) {
        val pkg = info.activityInfo?.packageName?.trim().orEmpty()
        if (pkg.isEmpty() || !seen.add(pkg)) continue
        val label = try {
          info.loadLabel(pm)?.toString()?.trim().orEmpty()
        } catch (_: Throwable) {
          ""
        }
        out.add(
          mapOf(
            "packageName" to pkg,
            "appName" to label.ifEmpty { pkg }
          )
        )
      }
      out
    }

    AsyncFunction("launchUpiIntentAsync") { uri: String, packageName: String?, chooserTitle: String?, promise: Promise ->
      if (pendingPromise != null) {
        promise.resolve(
          mapOf(
            "launched" to false,
            "status" to "LAUNCH_ERROR",
            "errorCode" to "IN_PROGRESS",
            "message" to "Another UPI payment request is already in progress.",
            "usedChooser" to false,
            "fallbackUsed" to false,
            "isIncomplete" to false
          )
        )
        return@AsyncFunction
      }

      val trimmedUri = uri.trim()
      val parsedUri = try {
        Uri.parse(trimmedUri)
      } catch (_: Throwable) {
        null
      }

      if (parsedUri == null || !parsedUri.scheme.equals("upi", ignoreCase = true)) {
        promise.resolve(
          mapOf(
            "launched" to false,
            "status" to "LAUNCH_ERROR",
            "errorCode" to "INVALID_URI",
            "message" to "Invalid UPI payment URI.",
            "usedChooser" to false,
            "fallbackUsed" to false,
            "isIncomplete" to false
          )
        )
        return@AsyncFunction
      }

      val activity = appContext.currentActivity
      if (activity == null || activity.isFinishing || activity.isDestroyed) {
        promise.resolve(
          mapOf(
            "launched" to false,
            "status" to "LAUNCH_ERROR",
            "errorCode" to "NO_ACTIVITY",
            "message" to "App screen is not ready to launch a UPI app.",
            "usedChooser" to false,
            "fallbackUsed" to false,
            "isIncomplete" to false
          )
        )
        return@AsyncFunction
      }

      val pm = activity.packageManager
      val baseIntent = Intent(Intent.ACTION_VIEW, parsedUri)
      val requestedPackage = packageName?.trim()?.takeIf { it.isNotEmpty() }
      val title = chooserTitle?.trim()?.takeIf { it.isNotEmpty() } ?: "Pay with UPI"

      val launchIntent: Intent
      val targetPackage: String?
      val usedChooser: Boolean
      val fallbackUsed: Boolean

      if (requestedPackage != null) {
        val targeted = Intent(baseIntent).apply { setPackage(requestedPackage) }
        if (canResolve(pm, targeted)) {
          launchIntent = targeted
          targetPackage = requestedPackage
          usedChooser = false
          fallbackUsed = false
        } else if (canResolve(pm, baseIntent)) {
          launchIntent = Intent.createChooser(baseIntent, title)
          targetPackage = null
          usedChooser = true
          fallbackUsed = true
        } else {
          promise.resolve(
            mapOf(
              "launched" to false,
              "status" to "NO_UPI_APP",
              "errorCode" to "NO_UPI_APP",
              "message" to "No compatible UPI app is installed on this device.",
              "usedChooser" to false,
              "fallbackUsed" to false,
              "isIncomplete" to false
            )
          )
          return@AsyncFunction
        }
      } else {
        if (!canResolve(pm, baseIntent)) {
          promise.resolve(
            mapOf(
              "launched" to false,
              "status" to "NO_UPI_APP",
              "errorCode" to "NO_UPI_APP",
              "message" to "No compatible UPI app is installed on this device.",
              "usedChooser" to false,
              "fallbackUsed" to false,
              "isIncomplete" to false
            )
          )
          return@AsyncFunction
        }
        launchIntent = Intent.createChooser(baseIntent, title)
        targetPackage = null
        usedChooser = true
        fallbackUsed = false
      }

      pendingPromise = promise
      pendingPackageName = targetPackage
      pendingUsedChooser = usedChooser
      pendingFallbackUsed = fallbackUsed

      try {
        @Suppress("DEPRECATION")
        activity.startActivityForResult(launchIntent, UPI_REQUEST_CODE)
      } catch (e: Throwable) {
        if (!usedChooser && requestedPackage != null && canResolve(pm, baseIntent)) {
          val chooserIntent = Intent.createChooser(baseIntent, title)
          pendingPackageName = null
          pendingUsedChooser = true
          pendingFallbackUsed = true
          try {
            @Suppress("DEPRECATION")
            activity.startActivityForResult(chooserIntent, UPI_REQUEST_CODE)
            return@AsyncFunction
          } catch (_: Throwable) {
            // Fall through to structured launch error below
          }
        }
        clearPending()
        promise.resolve(
          mapOf(
            "launched" to false,
            "status" to "LAUNCH_ERROR",
            "errorCode" to (e::class.java.simpleName.ifEmpty { "LAUNCH_ERROR" }),
            "message" to (e.localizedMessage ?: "Failed to launch UPI application."),
            "appPackage" to targetPackage,
            "usedChooser" to usedChooser,
            "fallbackUsed" to fallbackUsed,
            "isIncomplete" to false
          )
        )
      }
    }.runOnQueue(Queues.MAIN)

    OnActivityResult { _, payload ->
      if (payload.requestCode != UPI_REQUEST_CODE) return@OnActivityResult
      val promise = pendingPromise ?: return@OnActivityResult
      val pkg = pendingPackageName
      val usedChooser = pendingUsedChooser
      val fallbackUsed = pendingFallbackUsed
      clearPending()

      val result = try {
        buildActivityOutcome(payload.resultCode, payload.data, pkg, usedChooser, fallbackUsed)
      } catch (e: Throwable) {
        mapOf(
          "launched" to true,
          "resultCode" to payload.resultCode,
          "status" to "UNKNOWN",
          "appPackage" to pkg,
          "usedChooser" to usedChooser,
          "fallbackUsed" to fallbackUsed,
          "isIncomplete" to true,
          "errorCode" to "PARSE_ERROR",
          "message" to (e.localizedMessage ?: "Received an unreadable response from the UPI app.")
        )
      }
      promise.resolve(result)
    }

    OnActivityDestroys {
      val promise = pendingPromise ?: return@OnActivityDestroys
      val pkg = pendingPackageName
      val usedChooser = pendingUsedChooser
      val fallbackUsed = pendingFallbackUsed
      clearPending()
      promise.resolve(
        mapOf(
          "launched" to true,
          "status" to "UNKNOWN",
          "appPackage" to pkg,
          "usedChooser" to usedChooser,
          "fallbackUsed" to fallbackUsed,
          "isIncomplete" to true,
          "errorCode" to "ACTIVITY_DESTROYED",
          "message" to "Returned after app state reset; payment status must be verified by the owner."
        )
      )
    }
  }

  private fun clearPending() {
    pendingPromise = null
    pendingPackageName = null
    pendingUsedChooser = false
    pendingFallbackUsed = false
  }

  private fun queryHandlers(pm: PackageManager, intent: Intent): List<ResolveInfo> {
    return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      pm.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(PackageManager.MATCH_DEFAULT_ONLY.toLong()))
    } else {
      @Suppress("DEPRECATION")
      pm.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY)
    }
  }

  private fun canResolve(pm: PackageManager, intent: Intent): Boolean {
    return try {
      queryHandlers(pm, intent).isNotEmpty()
    } catch (_: Throwable) {
      false
    }
  }

  private fun buildActivityOutcome(
    resultCode: Int,
    data: Intent?,
    appPackage: String?,
    usedChooser: Boolean,
    fallbackUsed: Boolean
  ): Map<String, Any?> {
    val kv = HashMap<String, String>()
    val rawResponseExtra = data?.getStringExtra("response")?.trim()?.takeIf { it.isNotEmpty() }

    if (rawResponseExtra != null) {
      for (pair in rawResponseExtra.split("&")) {
        if (pair.isEmpty()) continue
        val idx = pair.indexOf('=')
        if (idx <= 0) continue
        val k = decodeComponent(pair.substring(0, idx)).lowercase()
        val v = decodeComponent(pair.substring(idx + 1)).trim()
        if (k.isNotEmpty() && v.isNotEmpty() && !v.equals("null", ignoreCase = true)) {
          kv[k] = v
        }
      }
    }

    val extraKeys = listOf(
      "Status",
      "status",
      "txnId",
      "txnid",
      "txnRef",
      "txnref",
      "ApprovalRefNo",
      "approvalRefNo",
      "approvalRef",
      "responseCode",
      "responsecode",
      "message"
    )
    if (data != null) {
      for (key in extraKeys) {
        val v = data.getStringExtra(key)?.trim()
        if (!v.isNullOrEmpty() && !v.equals("null", ignoreCase = true)) {
          kv.putIfAbsent(key.lowercase(), v)
        }
      }
    }

    val rawStatus = kv["status"]
    val upiTxnId = kv["txnid"] ?: kv["upitxnid"]
    val txnRef = kv["txnref"] ?: kv["tr"]
    val approvalRefNo = kv["approvalrefno"] ?: kv["approvalref"]
    val responseCode = kv["responsecode"]
    val appMessage = kv["message"]

    val normalizedStatus: String
    val isIncomplete: Boolean

    if (!rawStatus.isNullOrEmpty()) {
      normalizedStatus = when (rawStatus.uppercase()) {
        "SUCCESS", "SUCCEEDED" -> "SUCCESS"
        "SUBMITTED" -> "SUBMITTED"
        "PENDING", "IN_PROGRESS" -> "PENDING"
        "FAILURE", "FAILED" -> "FAILURE"
        "CANCEL", "CANCELED", "CANCELLED", "USER_CANCELLED", "ABORTED" -> "CANCELLED"
        else -> "UNKNOWN"
      }
      isIncomplete = normalizedStatus == "UNKNOWN"
    } else if (resultCode == Activity.RESULT_CANCELED) {
      normalizedStatus = "CANCELLED"
      isIncomplete = false
    } else {
      normalizedStatus = "UNKNOWN"
      isIncomplete = true
    }

    val reconstructedRaw = rawResponseExtra ?: if (kv.isNotEmpty()) {
      kv.entries.joinToString("&") { "${it.key}=${it.value}" }
    } else {
      null
    }

    return mapOf(
      "launched" to true,
      "resultCode" to resultCode,
      "status" to normalizedStatus,
      "txnRef" to txnRef,
      "upiTxnId" to upiTxnId,
      "approvalRefNo" to approvalRefNo,
      "responseCode" to responseCode,
      "rawResponse" to reconstructedRaw,
      "appPackage" to appPackage,
      "usedChooser" to usedChooser,
      "fallbackUsed" to fallbackUsed,
      "isIncomplete" to isIncomplete,
      "message" to appMessage
    )
  }

  private fun decodeComponent(value: String): String {
    return try {
      URLDecoder.decode(value, StandardCharsets.UTF_8.name())
    } catch (_: Throwable) {
      value
    }
  }
}
