import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.jarvis.link"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.jarvis.link"
        minSdk = 31
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
        ndk { abiFilters += "arm64-v8a" } // the S25's chip; keeps the wake-word engine small
    }

    androidResources { noCompress += "onnx" }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
}

dependencies {
    // Runs the "Hey Jarvis" wake-word model on the phone (the same model the PC uses)
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.30.0")
}
