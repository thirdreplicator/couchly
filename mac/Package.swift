// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "Couchly",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "Couchly", path: "Sources/Couchly"),
        .executableTarget(name: "couchly-spaces", path: "Sources/couchly-spaces"),
    ]
)
