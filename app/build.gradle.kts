plugins {
  alias(libs.plugins.android.application)
  alias(libs.plugins.compose.compiler)
}

android {
  namespace = "net.harutiro.tsprobe"
  // API 37 からは SDK のパッケージ名が android-37.0 になるため、minorApiLevel まで指定する
  compileSdk { version = release(37) { minorApiLevel = 0 } }
  defaultConfig {
    applicationId = "net.harutiro.tsprobe"
    minSdk = 29
    targetSdk = 37
    versionCode = 1
    versionName = "1.0"
  }

  // 同じソースから 2 つのアプリを作る。Tailscale のアプリごとのスプリットトンネルで
  // direct を「除外」し、tailscale は Tailscale（Exit Node）を通す。
  flavorDimensions += "route"
  productFlavors {
    create("direct") {
      dimension = "route"
      applicationIdSuffix = ".direct"
      buildConfigField("boolean", "EXPECT_VPN", "false")
      // 通信速度の測定を始める位置（速度の間隔に対する割合）。2 つのアプリで同時に測らないようにずらす
      buildConfigField("double", "SPEED_OFFSET_FRACTION", "0.0")
    }
    create("tailscale") {
      dimension = "route"
      applicationIdSuffix = ".tailscale"
      buildConfigField("boolean", "EXPECT_VPN", "true")
      buildConfigField("double", "SPEED_OFFSET_FRACTION", "0.5")
    }
  }

  buildTypes {
    release {
      isMinifyEnabled = false
      proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
    }
  }
  compileOptions {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
  }
  buildFeatures {
    compose = true
    aidl = false
    buildConfig = true
    shaders = false
  }

  packaging {
    resources {
      excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
  }
}

kotlin {
  jvmToolchain(17)
}

dependencies {
  val composeBom = platform(libs.androidx.compose.bom)
  implementation(composeBom)

  implementation(libs.androidx.core.ktx)
  implementation(libs.androidx.lifecycle.runtime.ktx)
  implementation(libs.androidx.activity.compose)
  implementation(libs.androidx.lifecycle.runtime.compose)

  implementation(libs.androidx.compose.ui)
  implementation(libs.androidx.compose.ui.tooling.preview)
  implementation(libs.androidx.compose.material3)
  debugImplementation(libs.androidx.compose.ui.tooling)

  testImplementation(libs.junit)
}
