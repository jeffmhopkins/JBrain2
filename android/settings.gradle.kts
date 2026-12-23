pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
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
// A test build for the Pixel Watch, carried inside the phone app (docs/plans/WATCH_APP_PLAN.md, wave 0).
include(":watch-spike")
// The watch's voice app (docs/plans/WATCH_APP_PLAN.md, W2).
include(":watch")
