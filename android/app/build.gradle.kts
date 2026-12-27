import java.net.URI
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate

plugins {
    id("com.android.application")
}

android {
    namespace = "com.jbrain.app"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.jbrain.app"
        // The owner's own phones. 33 is the first level whose resolver answers `.local` names
        // for every app and whose back gesture is a callback.
        minSdk = 33
        targetSdk = 37
        versionCode = (System.getenv("JBRAIN_VERSION_CODE") ?: "1").toInt()
        versionName = "1.0.$versionCode"
        // The owner's phones are arm64; sherpa-onnx (on-phone hearing) would add ~100 MB of
        // engines for chips no phone of theirs has.
        ndk { abiFilters += "arm64-v8a" }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures.buildConfig = true
    // JBrain Keyboard talks to the app through IVoice (src/main/aidl).
    buildFeatures.aidl = true

    // The box signs it (backend owner_tunnel/apk.py), and refuses a file with a signing block.
    dependenciesInfo.includeInApk = false

    // sherpa-onnx's C and C++ APIs are for apps that skip its JNI one; ours loads only that.
    packaging.jniLibs.excludes += setOf("**/libsherpa-onnx-c-api.so", "**/libsherpa-onnx-cxx-api.so")

    testOptions.unitTests.isIncludeAndroidResources = true

    // The exchange the box made (backend tests/unit/test_android_vector.py), kept beside the
    // enrollment code that is tested against it; the pairing screen's tests read it too.
    sourceSets.getByName("test").resources.directories += "../boxlink/src/test/resources"
}

// A build that trusts a stand-in can pair with nothing, and would look like a broken box.
tasks.matching { it.name == "preReleaseBuild" }.configureEach {
    val ca = rootProject.file("boxlink/src/main/res/raw/owner_ca.pem")
    doFirst {
        val cert = ca.inputStream().use { CertificateFactory.getInstance("X.509").generateCertificate(it) }
        check("PLACEHOLDER" !in (cert as X509Certificate).subjectX500Principal.name) {
            "owner_ca.pem is the placeholder; put the box's own in (GET /api/debug/owner-ca)"
        }
    }
}

// sherpa-onnx, the engine the phone hears with on its own (dictate/PhoneEar.kt), ships as a release
// AAR rather than on Maven Central: fetched once into libs/ (git-ignored, 56 MB), and checked
// against the pin on every build, so a swapped file, downloaded or dropped there, fails the build
// instead of shipping.
val sherpaAar: File = file("libs/sherpa-onnx-1.12.40.aar")
val sherpaSha = "a7699d6a2e638a38791b2459cb0099c7577e6e5fca6b8ae916742c872a618b82"
fun sha256(f: File): String = MessageDigest.getInstance("SHA-256").let { md ->
    f.inputStream().use { input ->
        val buffer = ByteArray(1 shl 20)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            md.update(buffer, 0, n)
        }
    }
    md.digest().joinToString("") { "%02x".format(it) }
}
if (!sherpaAar.isFile) {
    sherpaAar.parentFile.mkdirs()
    val part = File(sherpaAar.path + ".part")
    val link = URI("https://github.com/k2-fsa/sherpa-onnx/releases/download/v1.12.40/sherpa-onnx-1.12.40.aar")
        .toURL().openConnection().apply {
            // A stalled download would otherwise hang the build until CI's job timeout.
            connectTimeout = 30_000
            readTimeout = 60_000
        }
    link.getInputStream().use { input -> part.outputStream().use { input.copyTo(it) } }
    check(sha256(part) == sherpaSha) {
        part.delete()
        "the downloaded sherpa-onnx AAR is not the pinned one"
    }
    check(part.renameTo(sherpaAar)) { "couldn't keep the sherpa-onnx AAR" }
}
check(sha256(sherpaAar) == sherpaSha) {
    "${sherpaAar.path} is not the pinned sherpa-onnx AAR; delete it to fetch it again"
}

dependencies {
    implementation(files(sherpaAar))
    // ProxyController (sends only the box's host through the app) and the web message bridge.
    implementation("androidx.webkit:webkit:1.17.1")
    implementation("androidx.activity:activity:1.13.1")
    implementation("androidx.camera:camera-camera2:1.7.0")
    implementation("androidx.camera:camera-lifecycle:1.7.0")
    implementation("androidx.camera:camera-view:1.7.0")
    implementation("com.google.zxing:core:3.5.4")
    // The road to the box, its TLS and pairing, shared with the watch app (Conscrypt comes with it).
    implementation(project(":boxlink"))
    // The watch's Bluetooth link to this app, for pairing it with no walk (watch/WatchPairListener.kt).
    implementation("com.google.android.gms:play-services-wearable:20.0.1")
    // Play services brings an old Fragment, whose permission results bypass the activity library's.
    implementation("androidx.fragment:fragment:1.9.2")
    // Wear OS's wireless debugging from the phone, to put the watch app on the watch (watch/AddWatchActivity). Its
    // pairing uses the Conscrypt above; the hidden-API bypass it would fall back to is left out.
    implementation("com.flyfishxu:kadb-android:2.1.1") {
        exclude(group = "org.lsposed.hiddenapibypass")
    }
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2")
    // Calories burned that the owner's watch writes to Health Connect (health/HealthConnectSource.kt).
    implementation("androidx.health.connect:connect-client:1.1.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16.1")
    testImplementation("androidx.test:core:1.7.0")
    // The parser Android ships, for the JVM tests.
    testImplementation("org.json:json:20240303")
}
