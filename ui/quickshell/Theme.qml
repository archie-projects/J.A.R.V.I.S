pragma Singleton
import QtQuick

QtObject {
    // Dark translucent glass surfaces
    readonly property color bgBackdrop: "#D9030A14"
    readonly property color bgPanel: "#B8071525"
    readonly property color bgPanelAlt: "#990A1E34"
    readonly property color bgCard: "#CC0C223A"
    readonly property color bgInput: "#D9051220"

    // Cyan / electric blue / subtle white accents
    readonly property color cyan: "#00E5FF"
    readonly property color cyanDim: "#6600E5FF"
    readonly property color blue: "#2979FF"
    readonly property color blueDim: "#552979FF"
    readonly property color border: "#4D00E5FF"
    readonly property color borderSubtle: "#2A7DD8FF"
    readonly property color textPrimary: "#E8F8FF"
    readonly property color textSecondary: "#9BC4D8"
    readonly property color textMuted: "#608499"

    // Semantic state colors
    readonly property color ok: "#1DE9B6"
    readonly property color warn: "#FFD740"
    readonly property color danger: "#FF5252"
    readonly property color purple: "#7C4DFF"

    readonly property string fontSans: "Inter, Cantarell, sans-serif"
    readonly property string fontMono: "JetBrains Mono, Fira Code, monospace"

    function stateColor(state) {
        switch ((state || "idle").toLowerCase()) {
        case "listening":
            return ok
        case "transcribing":
            return purple
        case "thinking":
            return blue
        case "speaking":
            return cyan
        case "error":
            return danger
        default:
            return "#33C8FF"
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
