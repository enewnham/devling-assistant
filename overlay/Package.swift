// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Devling",
    platforms: [.macOS(.v12)],
    products: [
        .executable(name: "pet-overlay", targets: ["PetOverlay"])
    ],
    targets: [
        .target(name: "PetCore"),
        .executableTarget(name: "PetOverlay", dependencies: ["PetCore"]),
        .executableTarget(name: "AssetImporter"),
        .testTarget(name: "PetCoreTests", dependencies: ["PetCore"]),
        .testTarget(name: "AssetImportTests", dependencies: ["AssetImporter"]),
        .testTarget(name: "PetOverlayTests", dependencies: ["PetOverlay", "PetCore"])
    ],
    swiftLanguageModes: [.v5]
)
