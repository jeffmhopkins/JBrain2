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
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures.buildConfig = true

    // The box signs it (backend owner_tunnel/apk.py), and refuses a file with a signing block.
    dependenciesInfo.includeInApk = false

    testOptions.unitTests.isIncludeAndroidResources = true

    // The exchange the box made (backend tests/unit/test_android_vector.py), kept beside the
    // enrollment code that is tested against it; the pairing screen's tests read it too.
    sourceSets.getByName("test").resources.directories += "../boxlink/src/test/resources"
}

// The watch test build rides inside this app (docs/plans/WATCH_APP_PLAN.md, wave 0): build 1 of
// android/watch-spike, which itself carries build 2.
abstract class CarryWatch : DefaultTask() {
    @get:InputFile
    abstract val apk: RegularFileProperty

    @get:OutputDirectory
    abstract val out: DirectoryProperty

    @TaskAction
    fun copy() {
        val dir = out.get().asFile.resolve("watch")
        dir.deleteRecursively()
        dir.mkdirs()
        apk.get().asFile.copyTo(dir.resolve("watch-spike.apk"))
    }
}

val carryWatch = tasks.register<CarryWatch>("carryWatch") {
    dependsOn(":watch-spike:assembleFirstDebug")
    apk.set(rootProject.layout.projectDirectory.file("watch-spike/build/outputs/apk/first/debug/watch-spike-first-debug.apk"))
    out.set(layout.buildDirectory.dir("generated/watch"))
}
androidComponents {
    onVariants { variant -> variant.sources.assets?.addGeneratedSourceDirectory(carryWatch, CarryWatch::out) }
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

dependencies {
    // ProxyController (sends only the box's host through the app) and the web message bridge.
    implementation("androidx.webkit:webkit:1.17.1")
    implementation("androidx.activity:activity:1.13.1")
    implementation("androidx.camera:camera-camera2:1.7.0")
    implementation("androidx.camera:camera-lifecycle:1.7.0")
    implementation("androidx.camera:camera-view:1.7.0")
    implementation("com.google.zxing:core:3.5.4")
    // The road to the box, its TLS and pairing, shared with the watch app (Conscrypt comes with it).
    implementation(project(":boxlink"))
    // Wear OS's wireless debugging from the phone, to put the watch app on the watch (watch/). Its
    // pairing uses the Conscrypt above; the hidden-API bypass it would fall back to is left out.
    implementation("com.flyfishxu:kadb-android:2.1.1") {
        exclude(group = "org.lsposed.hiddenapibypass")
    }
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16.1")
    testImplementation("androidx.test:core:1.7.0")
    // The parser Android ships, for the JVM tests.
    testImplementation("org.json:json:20240303")
}
