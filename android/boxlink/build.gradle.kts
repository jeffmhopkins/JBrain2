// What the phone app and the watch app both speak to the box with (docs/plans/WATCH_APP_PLAN.md, W2):
// the post-quantum TLS, the owner CA they trust, the road (home or the tunnel), pairing, and the
// device's Keystore key. One copy, so the watch speaks exactly what the owner site requires.
plugins {
    id("com.android.library")
}

android {
    namespace = "com.jbrain.boxlink"
    compileSdk = 37

    defaultConfig {
        // The lower of the two apps': the phone's 33.
        minSdk = 33
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // The devices' own TLS with the post-quantum key exchange the owner site requires (BoxTls).
    api("org.conscrypt:conscrypt-android:2.10.0")
    testImplementation("junit:junit:4.13.2")
    // The parser Android ships, for the JVM tests.
    testImplementation("org.json:json:20240303")
}
