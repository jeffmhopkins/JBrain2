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
// A test build for the Pixel Watch, carried inside the phone app (docs/plans/WATCH_APP_PLAN.md, wave 0).
include(":watch-spike")
