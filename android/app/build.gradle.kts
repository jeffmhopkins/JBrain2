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
}

// A build that trusts a stand-in can pair with nothing, and would look like a broken box.
tasks.matching { it.name == "preReleaseBuild" }.configureEach {
    val ca = file("src/main/res/raw/owner_ca.pem")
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
    // The phone's own TLS with the post-quantum key exchange the owner site requires (BoxTls).
    implementation("org.conscrypt:conscrypt-android:2.10.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16.1")
    testImplementation("androidx.test:core:1.7.0")
    // The parser Android ships, for the JVM tests.
    testImplementation("org.json:json:20240303")
}
