package com.example.omnichannel

import java.text.DateFormat
import java.text.NumberFormat
import java.util.Currency
import java.util.Date
import java.util.Locale

data class ResumeFromSeq(
    val schemaVersion: String = "1.0.0",
    val accountId: String,
    val lastSeenSeq: Long
)

data class MobileDeltaConfig(
    val wsUrl: String = "wss://trade.example.com/mobile/delta",
    val reconnectWindowSeconds: Int = 12,
    val minTouchTargetDp: Int = 48
)

class TradingScreenController(
    private val locale: Locale = Locale.US
) {
    val supportedTickers = listOf("ACME", "NOVA", "GLOB", "VRTX-SIM")

    fun buildAppCheckHeaders(appCheckToken: String): Map<String, String> {
        require(appCheckToken.isNotBlank()) { "AppCheck token is required" }
        return mapOf("X-Firebase-AppCheck" to appCheckToken)
    }

    fun handleFcmOrFallback(fcmStatusCode: Int, accountId: String, lastSeenSeq: Long): ResumeFromSeq {
        // On FCM 503 outage, degrade gracefully to in-band delta-WS ResumeFromSeq replay
        return if (fcmStatusCode == 503) {
            ResumeFromSeq(accountId = accountId, lastSeenSeq = lastSeenSeq)
        } else {
            ResumeFromSeq(accountId = accountId, lastSeenSeq = lastSeenSeq)
        }
    }

    fun formatPriceMicros(priceMicros: Long): String {
        val fmt = NumberFormat.getCurrencyInstance(locale)
        fmt.currency = Currency.getInstance("USD")
        return fmt.format(priceMicros / 1_000_000.0)
    }

    fun formatTimestamp(epochMs: Long): String {
        return DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.MEDIUM, locale)
            .format(Date(epochMs))
    }

    fun accessibilitySemanticsSummary(): Map<String, String> = mapOf(
        "riskBannerLiveRegion" to "assertive",
        "orderButtonContentDescription" to "Submit Order",
        "minTouchTargetDp" to "48"
    )
}
