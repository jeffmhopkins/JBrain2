// The watch test build (docs/plans/WATCH_APP_PLAN.md, wave 0): answers on the owner's Pixel Watch
// whether a watch app can install its own update, how long Wi-Fi takes to come up, and how its mic
// and speaker sound. Two builds of it, 1 and 2, signed by the same debug key in one Gradle run, so
// 2 is an update of 1; build 1 carries build 2 to install over itself. The phone app carries build 1.
import com.android.build.api.variant.ApplicationAndroidComponentsExtension

plugins {
    id("com.android.application")
}

android {
    namespace = "com.jbrain.watchspike"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.jbrain.watchspike"
        // Wireless debugging on a watch starts at Wear OS 4 (API 33).
        minSdk = 33
        targetSdk = 37
    }

    flavorDimensions += "build"
    productFlavors {
        create("first") {
            dimension = "build"
            versionCode = 1
            versionName = "1"
        }
        create("second") {
            dimension = "build"
            versionCode = 2
            versionName = "2"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

// Only debug builds: a release build is unsigned, and the watch can't take an unsigned file.
extensions.configure<ApplicationAndroidComponentsExtension> {
    beforeVariants { it.enable = it.buildType == "debug" }
}

abstract class CarryNext : DefaultTask() {
    @get:InputFile
    abstract val apk: RegularFileProperty

    @get:OutputDirectory
    abstract val out: DirectoryProperty

    @TaskAction
    fun copy() {
        val dir = out.get().asFile
        dir.deleteRecursively()
        dir.mkdirs()
        apk.get().asFile.copyTo(dir.resolve("next.apk"))
    }
}

val carryNext = tasks.register<CarryNext>("carryNext") {
    dependsOn("assembleSecondDebug")
    apk.set(layout.buildDirectory.file("outputs/apk/second/debug/watch-spike-second-debug.apk"))
    out.set(layout.buildDirectory.dir("generated/next"))
}

extensions.configure<ApplicationAndroidComponentsExtension> {
    onVariants(selector().withFlavor("build" to "first")) { variant ->
        variant.sources.assets?.addGeneratedSourceDirectory(carryNext, CarryNext::out)
    }
}
