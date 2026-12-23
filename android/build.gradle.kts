// The JBrain Android apps: the PWA in a phone shell (docs/plans/ANDROID_APP_PLAN.md) and the
// watch's voice app (docs/plans/WATCH_APP_PLAN.md).
plugins {
    id("com.android.application") version "9.5.3" apply false
    id("com.android.library") version "9.5.3" apply false
    // The watch's screens are Compose for Wear OS. The compiler plugin matches the Kotlin the
    // Android plugin builds with (its kotlin-gradle-plugin dependency).
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.10" apply false
}
