package com.jarvis.ai.jarvis_mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.util.Locale

class MainActivity : FlutterFragmentActivity() {
    private val channelName = "jarvis/device"
    private var pendingSpeechResult: MethodChannel.Result? = null
    private var pendingFileResult: MethodChannel.Result? = null

    private lateinit var microphonePermissionLauncher: ActivityResultLauncher<String>
    private lateinit var speechLauncher: ActivityResultLauncher<Intent>
    private lateinit var filePickerLauncher: ActivityResultLauncher<Intent>

    private var textToSpeech: TextToSpeech? = null
    private var ttsReady = false
    private var persianTtsAvailable = false
    private val queuedSpeech = mutableListOf<String>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        microphonePermissionLauncher = registerForActivityResult(
            ActivityResultContracts.RequestPermission()
        ) { granted ->
            val result = pendingSpeechResult
            if (granted) {
                launchSpeechRecognizer()
            } else {
                pendingSpeechResult = null
                result?.error("MICROPHONE_PERMISSION_DENIED", "برای تشخیص گفتار باید اجازه میکروفون را فعال کنی.", null)
            }
        }

        speechLauncher = registerForActivityResult(
            ActivityResultContracts.StartActivityForResult()
        ) { activityResult ->
            val result = pendingSpeechResult
            pendingSpeechResult = null
            if (activityResult.resultCode == RESULT_OK) {
                val choices = activityResult.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
                val transcript = choices?.firstOrNull()?.trim()
                if (!transcript.isNullOrEmpty()) result?.success(transcript) else result?.success(null)
            } else {
                result?.success(null)
            }
        }

        filePickerLauncher = registerForActivityResult(
            ActivityResultContracts.StartActivityForResult()
        ) { activityResult ->
            val result = pendingFileResult
            pendingFileResult = null
            val uri = activityResult.data?.data
            if (activityResult.resultCode == RESULT_OK && uri != null) {
                result?.success(mapOf("name" to queryDisplayName(uri), "uri" to uri.toString()))
            } else {
                result?.success(null)
            }
        }

        textToSpeech = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                val languageStatus = textToSpeech?.setLanguage(Locale("fa", "IR"))
                ttsReady = true
                persianTtsAvailable = languageStatus != TextToSpeech.LANG_MISSING_DATA &&
                    languageStatus != TextToSpeech.LANG_NOT_SUPPORTED
                if (persianTtsAvailable) {
                    queuedSpeech.toList().forEach { speakNow(it) }
                    queuedSpeech.clear()
                }
            }
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channelName)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "listen" -> beginSpeechRecognition(result)
                    "speak" -> {
                        val text = call.argument<String>("text").orEmpty()
                        when {
                            text.isBlank() -> result.success(false)
                            persianTtsAvailable -> {
                                speakNow(text)
                                result.success(true)
                            }
                            !ttsReady -> {
                                queuedSpeech.add(text)
                                result.success(true)
                            }
                            else -> result.success(false)
                        }
                    }
                    "dial" -> openDialer(call.argument<String>("number").orEmpty(), result)
                    "pickFile" -> openFilePicker(result)
                    "openApp" -> result.success(openApp(call.argument<String>("app").orEmpty()))
                    else -> result.notImplemented()
                }
            }
    }

    private fun beginSpeechRecognition(result: MethodChannel.Result) {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            result.error("SPEECH_RECOGNIZER_UNAVAILABLE", "سرویس تشخیص گفتار روی این گوشی نصب یا فعال نیست.", null)
            return
        }
        pendingSpeechResult = result
        val permission = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
        if (permission == PackageManager.PERMISSION_GRANTED) {
            launchSpeechRecognizer()
        } else {
            microphonePermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun launchSpeechRecognizer() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "fa-IR")
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "fa-IR")
            putExtra(RecognizerIntent.EXTRA_PROMPT, "با جارویس صحبت کن")
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
        }
        if (intent.resolveActivity(packageManager) == null) {
            val result = pendingSpeechResult
            pendingSpeechResult = null
            result?.error("SPEECH_ACTIVITY_MISSING", "برنامه تشخیص گفتار سازگار پیدا نشد.", null)
            return
        }
        speechLauncher.launch(intent)
    }

    private fun openDialer(rawNumber: String, result: MethodChannel.Result) {
        val number = rawNumber.filter { it.isDigit() || it == '+' || it == '*' || it == '#' }
        if (number.length < 6) {
            result.error("INVALID_NUMBER", "شماره واردشده معتبر نیست.", null)
            return
        }
        try {
            startActivity(Intent(Intent.ACTION_DIAL, Uri.fromParts("tel", number, null)))
            result.success("شماره‌گیر گوشی باز شد؛ شروع تماس را خودت تأیید کن.")
        } catch (_: Exception) {
            result.error("DIALER_UNAVAILABLE", "برنامه شماره‌گیر در دسترس نیست.", null)
        }
    }

    private fun openFilePicker(result: MethodChannel.Result) {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        pendingFileResult = result
        try {
            filePickerLauncher.launch(intent)
        } catch (_: Exception) {
            pendingFileResult = null
            result.error("FILE_PICKER_UNAVAILABLE", "انتخاب‌گر فایل در دسترس نیست.", null)
        }
    }

    private fun queryDisplayName(uri: Uri): String {
        return try {
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { cursor ->
                    if (cursor.moveToFirst()) cursor.getString(0) ?: "فایل انتخاب‌شده"
                    else "فایل انتخاب‌شده"
                } ?: "فایل انتخاب‌شده"
        } catch (_: Exception) {
            "فایل انتخاب‌شده"
        }
    }

    private fun openApp(app: String): Boolean {
        val packageName = when (app.lowercase(Locale.ROOT)) {
            "chrome" -> "com.android.chrome"
            "youtube" -> "com.google.android.youtube"
            "telegram" -> "org.telegram.messenger"
            "maps" -> "com.google.android.apps.maps"
            else -> return false
        }
        val launchIntent = packageManager.getLaunchIntentForPackage(packageName) ?: return false
        return try {
            startActivity(launchIntent)
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun speakNow(text: String) {
        textToSpeech?.speak(
            text.take(1200),
            TextToSpeech.QUEUE_FLUSH,
            null,
            "jarvis-" + System.currentTimeMillis()
        )
    }

    override fun onDestroy() {
        pendingSpeechResult = null
        pendingFileResult = null
        textToSpeech?.stop()
        textToSpeech?.shutdown()
        textToSpeech = null
        super.onDestroy()
    }
}
