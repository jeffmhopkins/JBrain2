pluginManagement {
    repositories {
        google()
        // Google's mirror of Maven Central, first: Central answers CI runners 429 for minutes at a
        // time, and Gradle then fails the build rather than trying the next repository (2026-12-24).
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        // The same mirror, for the same reason.
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        mavenCentral()
        // Kadb's SPAKE2 (the wireless-debugging pairing, app/watch/) is published only on JitPack.
        // Only that one module may come from there.
        exclusiveContent {
            forRepository { maven("https://jitpack.io") }
            filter { includeModule("com.github.Flyfish233", "spake2-java") }
        }
    }
}
rootProject.name = "jbrain"
include(":app")
// The connection code the phone app and the watch app share (docs/plans/WATCH_APP_PLAN.md, W2).
include(":boxlink")
// The watch's voice app (docs/plans/WATCH_APP_PLAN.md, W2).
include(":watch")
