import Foundation

public struct ResumeFromSeq: Codable, Equatable {
    public let schemaVersion: String
    public let accountId: String
    public let lastSeenSeq: UInt64

    public init(accountId: String, lastSeenSeq: UInt64) {
        self.schemaVersion = "1.0.0"
        self.accountId = accountId
        self.lastSeenSeq = lastSeenSeq
    }
}

public final class TradingViewModel {
    public let supportedTickers = ["ACME", "NOVA", "GLOB", "VRTX-SIM"]
    public let deltaWsEndpoint = "wss://trade.example.com/mobile/delta"

    public init() {}

    public func appCheckHeader(token: String) -> [String: String] {
        precondition(!token.isEmpty, "Firebase AppCheck token required")
        return ["X-Firebase-AppCheck": token]
    }

    public func resolveFillDelivery(fcmStatus: Int, accountId: String, lastSeenSeq: UInt64) -> ResumeFromSeq {
        if fcmStatus == 503 {
            return ResumeFromSeq(accountId: accountId, lastSeenSeq: lastSeenSeq)
        }
        return ResumeFromSeq(accountId: accountId, lastSeenSeq: lastSeenSeq)
    }

    public func formatPrice(micros: Int64, locale: Locale = Locale(identifier: "en_US")) -> String {
        let formatter = NumberFormatter()
        formatter.locale = locale
        formatter.numberStyle = .currency
        formatter.currencyCode = "USD"
        return formatter.string(from: NSNumber(value: Double(micros) / 1_000_000.0)) ?? "$0.00"
    }

    public func formatTimestamp(date: Date, locale: Locale = Locale(identifier: "en_US")) -> String {
        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.dateStyle = .short
        formatter.timeStyle = .medium
        return formatter.string(from: date)
    }

    public func accessibilityConfig() -> [String: String] {
        return [
            "accessibilityLabel": "Submit Order",
            "accessibilityAnnouncement": "assertive",
            "minContrastRatio": "4.5"
        ]
    }
}
