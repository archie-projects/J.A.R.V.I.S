pragma Singleton
import QtQuick

QtObject {
    // Deep cosmic navy & frosted blue-purple glass palette (inspired by supplied references)
    readonly property color bgVoid: "#030612"
    readonly property color bgNavyTop: "#D9071026"
    readonly property color bgNavyBottom: "#E6030612"

    readonly property color glassSurface: "#730D1B3B"
    readonly property color glassSurfaceStrong: "#99101E44"
    readonly property color glassCard: "#66142856"
    readonly property color glassInput: "#8C07122B"
    readonly property color glassHighlight: "#26A5E8FF"

    // Cyan / electric blue / violet / magenta-purple illumination
    readonly property color cyan: "#26E6FF"
    readonly property color iceBlue: "#A8EEFF"
    readonly property color blue: "#3B82FF"
    readonly property color indigo: "#6C5CE7"
    readonly property color violet: "#B24DFF"
    readonly property color magenta: "#EC48FF"

    // Borders & text
    readonly property color borderCyan: "#663CE5FF"
    readonly property color borderViolet: "#55B24DFF"
    readonly property color borderSubtle: "#2E8CE4FF"
    readonly property color textPrimary: "#EEF9FF"
    readonly property color textSecondary: "#A9CBE2"
    readonly property color textMuted: "#6F92AE"

    // Semantic state colors
    readonly property color ok: "#2CF5C5"
    readonly property color warn: "#FFD75A"
    readonly property color danger: "#FF5C77"

    readonly property string fontSans: "Inter, Cantarell, sans-serif"
    readonly property string fontMono: "JetBrains Mono, Fira Code, monospace"

    function stateColor(state) {
        switch ((state || "idle").toLowerCase()) {
        case "listening":
            return ok
        case "transcribing":
            return violet
        case "thinking":
            return blue
        case "speaking":
            return cyan
        case "interrupted":
            return warn
        case "error":
            return danger
        default:
            return "#3AD8FF"
        }
    }

    function stateSecondaryColor(state) {
        switch ((state || "idle").toLowerCase()) {
        case "listening":
            return cyan
        case "transcribing":
            return magenta
        case "thinking":
            return magenta
        case "speaking":
            return violet
        case "interrupted":
            return cyan
        case "error":
            return "#FF8A3D"
        default:
            return magenta
        }
    }

    function stateLabel(state) {
        return (state || "idle").toUpperCase()
    }

    function statusColor(status) {
        switch ((status || "").toLowerCase()) {
        case "succeeded":
        case "approved":
        case "allowed":
            return ok
        case "declined":
        case "timeout":
            return warn
        case "failed":
        case "blocked":
        case "denied":
            return danger
        default:
            return textSecondary
        }
    }
}
