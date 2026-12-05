plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}
android {
    namespace = "com.myanmar.dubbing"
    compileSdk = 35
    defaultConfig { applicationId = "com.myanmar.dubbing"; minSdk = 26; targetSdk = 35; versionCode = 1; versionName = "0.3.0" }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
