// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "MezeApp",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "MezeApp", targets: ["MezeApp"])
    ],
    targets: [
        .executableTarget(
            name: "MezeApp",
            path: "Sources/MezeApp",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("Carbon"),
                .linkedFramework("CoreImage"),
                .linkedFramework("CoreMedia"),
                .linkedFramework("CoreVideo"),
                .linkedFramework("ImageIO"),
                .linkedFramework("Network"),
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("Speech"),
                .linkedFramework("Vision"),
                .linkedFramework("WebKit")
            ]
        )
    ]
)
