// The watch's voice app (docs/plans/WATCH_APP_PLAN.md, W2): tap, talk to jerv light, hear it answer.
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.jbrain.watch"
    compileSdk = 37

    defaultConfig {
        // The phone app's own id: the Wear Data Layer carries messages only between one app on both
        // ends, signed by the same key (the box signs both), which is what lets the watch pair by
        // itself (AutoPair.kt). The code keeps its own namespace.
        applicationId = "com.jbrain.app"
        // Wear OS 7 (Android 17), which the owner's Pixel Watch 3 has run since June 2026: the plan
        // builds for it alone, so the local-network permission and the while-in-use mic rules are
        // always the ones that apply.
        minSdk = 37
        targetSdk = 37
        versionCode = (System.getenv("JBRAIN_VERSION_CODE") ?: "1").toInt()
        versionName = "1.0.$versionCode"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // Compose and the Wear libraries are most of the app, and a watch has little room for them.
    buildTypes.getByName("release") {
        isMinifyEnabled = true
        isShrinkResources = true
        proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    // The box will sign it as it signs the phone app (wave 3), and refuses a file with a signing block.
    dependenciesInfo.includeInApk = false

    // The screens are laid out by Android's own code in the JVM tests (ScreensTest).
    testOptions.unitTests.isIncludeAndroidResources = true

    // The box's own enrollment exchange, which the pairing hand-over tests read.
    sourceSets.getByName("test").resources.directories += "../boxlink/src/test/resources"
}

// As for the phone app: a build that trusts a stand-in can pair with nothing.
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
    implementation(project(":boxlink"))
    // Its Bluetooth link to the phone app, for pairing with no walk (AutoPair.kt).
    implementation("com.google.android.gms:play-services-wearable:20.0.1")
    // Play services brings an old Fragment, whose permission results bypass activity-compose's.
    implementation("androidx.fragment:fragment:1.9.2")
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation(platform("androidx.compose:compose-bom:2026.09.00"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.wear.compose:compose-material3:1.7.2")
    implementation("androidx.wear.compose:compose-foundation:1.7.2")
    // The watch face complication and the tile that start a talk.
    implementation("androidx.wear.watchface:watchface-complications-data-source-ktx:1.3.0")
    implementation("androidx.wear.tiles:tiles:1.6.2")
    implementation("androidx.wear.protolayout:protolayout:1.4.2")
    implementation("androidx.concurrent:concurrent-futures:1.3.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    testImplementation("junit:junit:4.13.2")
    // Newer than the phone app's: the first with Android 17, the only one this app's manifest allows.
    testImplementation("org.robolectric:robolectric:4.18.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    // The Compose test rule brings an Espresso too old to send a tap on Android 17.
    testImplementation("androidx.test.espresso:espresso-core:3.7.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    testImplementation("org.json:json:20240303")
}
