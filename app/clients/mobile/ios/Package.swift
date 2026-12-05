// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "OmnichannelTrading",
    defaultLocalization: "en",
    platforms: [
        .iOS(.v17)
    ],
    products: [
        .library(
            name: "OmnichannelTrading",
            targets: ["OmnichannelTrading"]
        )
    ],
    targets: [
        .target(
            name: "OmnichannelTrading",
            path: "Sources/OmnichannelTrading",
            swiftSettings: [
                .enableUpcomingFeature("StrictConcurrency")
            ]
        )
    ]
)
