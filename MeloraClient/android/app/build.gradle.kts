plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    namespace = "io.melora.melora_client"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = JavaVersion.VERSION_17.toString()
    }

    defaultConfig {
        // TODO: Specify your own unique Application ID (https://developer.android.com/studio/build/application-id.html).
        applicationId = "io.melora.melora_client"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    // La firma de release llega por variables de entorno (ADR-0046 §5): en CI las
    // da el workflow; en local no existen y se cae a la clave de depuracion para
    // que `flutter build apk` siga funcionando sin secretos.
    val releaseKeystorePath: String? = System.getenv("ANDROID_KEYSTORE_PATH")?.takeIf { it.isNotBlank() }
    val hasReleaseKeystore = releaseKeystorePath != null && file(releaseKeystorePath).isFile

    if (hasReleaseKeystore) {
        val missingSigningVariables = listOf(
            "ANDROID_KEYSTORE_PASSWORD",
            "ANDROID_KEY_ALIAS",
            "ANDROID_KEY_PASSWORD",
        ).filter { System.getenv(it).isNullOrEmpty() }
        if (missingSigningVariables.isNotEmpty()) {
            throw GradleException(
                "ANDROID_KEYSTORE_PATH esta definida pero faltan variables de firma: " +
                    missingSigningVariables.joinToString(", "),
            )
        }
        signingConfigs {
            create("release") {
                storeFile = file(releaseKeystorePath!!)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
            }
        }
    } else if (releaseKeystorePath != null) {
        throw GradleException(
            "ANDROID_KEYSTORE_PATH esta definida pero el fichero no existe: $releaseKeystorePath",
        )
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.getByName(if (hasReleaseKeystore) "release" else "debug")
        }
    }
}

flutter {
    source = "../.."
}
