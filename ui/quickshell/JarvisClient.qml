import QtQuick
import Quickshell
import Quickshell.Io

Item {
    id: root

    property string socketPath: {
        const envPath = Quickshell.env("JARVIS_HUD_SOCKET");
        if (envPath && envPath.length > 0) return envPath;
        const xdg = Quickshell.env("XDG_RUNTIME_DIR");
        if (xdg && xdg.length > 0) return xdg + "/jarvis-hud.sock";
        return Quickshell.shellDir + "/../../config/jarvis-hud.sock";
    }

    property bool connected: false
    property string assistantState: "idle"
    property string stateDetail: ""
    property string providerName: "disconnected"
    property string modelName: ""
    property int toolsCount: 0
    property string voiceState: "idle"
    property string voiceDetail: ""
    property string lastTranscript: ""
    property bool voiceReady: false
    property bool micEnabled: false
    property bool wakeActive: false
    property real amplitude: 0.0
    property var voiceNotes: []
    property string lastError: ""

    property var conversation: []
    property var recentActivity: []
    property var pendingApprovals: []
    property var memories: []
    property var auditEvents: []
    property var tasks: []
    property var selectedTaskDetail: null
    property var providerHealth: ({})
    property var schedules: []
    property var skills: []
    property var specialists: []
    property var monitors: []
    property var monitorEvents: []
    property var notifications: []
    property var lastNotification: null
    property string visionMode: "local_only"
    property bool conversationActive: false
    property bool voiceNotificationsEnabled: true

    property int reconnectDelayMs: 1000
    property int _reqSeq: 0

    signal hudVisibilityRequested(bool visible)

    function send(typeName, payload) {
        if (!socket.connected) {
            root.lastError = "Runtime disconnected (waiting for IPC socket).";
            return false;
        }
        root._reqSeq += 1;
        const msg = Object.assign({ type: typeName, id: "ui_" + root._reqSeq }, payload || {});
        socket.write(JSON.stringify(msg) + "\n");
        socket.flush();
        return true;
    }

    function sendMessage(text) {
        const trimmed = (text || "").trim();
        if (!trimmed) return;
        root.lastError = "";
        send("send_message", { text: trimmed });
    }

    function respondApproval(requestId, approved) {
        send("approval_respond", { request_id: requestId, approved: approved });
    }

    function searchMemories(query, category) {
        send("memory_search", { query: query || "", category: category || "" });
    }

    function saveMemory(content, category, importance) {
        send("memory_save", {
            content: content,
            category: category || "explicit",
            importance: importance || 3
        });
    }

    function deleteMemory(memoryId) {
        send("memory_delete", { memory_id: memoryId });
    }

    function refreshAudit(statusFilter) {
        const payload = { limit: 30 };
        if (statusFilter && statusFilter.length > 0) payload.status = statusFilter;
        send("audit_recent", payload);
    }

    function refreshTasks() {
        send("task_list", { include_finished: true, limit: 20 });
    }

    function startTask(goal) {
        const trimmed = (goal || "").trim();
        if (!trimmed) return;
        send("task_start", { goal: trimmed });
    }

    function cancelTask(taskId) {
        send("task_cancel", taskId ? { task_id: taskId } : {});
    }

    function pauseTask(taskId) {
        send("task_pause", taskId ? { task_id: taskId } : {});
    }

    function retryTask(taskId) {
        send("task_retry", taskId ? { task_id: taskId } : {});
    }

    function inspectTask(taskId) {
        send("task_status", taskId ? { task_id: taskId } : {});
    }

    function refreshSchedules() {
        send("schedule_list", {});
    }

    function cancelSchedule(scheduleId) {
        if (!scheduleId) return;
        send("schedule_cancel", { schedule_id: scheduleId });
    }

    function refreshMonitors() {
        send("monitor_list", {});
    }

    function pauseMonitor(monitorId) {
        if (!monitorId) return;
        send("monitor_pause", { monitor_id: monitorId });
    }

    function resumeMonitor(monitorId) {
        if (!monitorId) return;
        send("monitor_resume", { monitor_id: monitorId });
    }

    function runMonitorNow(monitorId) {
        if (!monitorId) return;
        send("monitor_run_now", { monitor_id: monitorId });
    }

    function _handleMessage(line) {
        let msg;
        try {
            msg = JSON.parse(line);
        } catch (e) {
            return;
        }
        switch (msg.type) {
        case "state_snapshot":
            root.assistantState = msg.assistant_state || "idle";
            root.providerName = msg.provider || "unknown";
            root.modelName = msg.model || "";
            root.toolsCount = msg.tools_count || 0;
            root.conversation = msg.conversation || [];
            root.recentActivity = msg.recent_activity || [];
            root.pendingApprovals = msg.pending_approvals || [];
            root.memories = msg.memories || [];
            root.auditEvents = msg.audit || [];
            root.tasks = msg.tasks || [];
            root.providerHealth = msg.provider_health || ({});
            root.schedules = msg.schedules || [];
            root.skills = msg.skills || [];
            root.specialists = msg.specialists || [];
            root.monitors = msg.monitors || [];
            root.monitorEvents = msg.monitor_events || [];
            root.notifications = msg.notifications || [];
            root.visionMode = msg.vision_mode || "local_only";
            root.conversationActive = !!msg.conversation_active;
            root.voiceNotificationsEnabled = msg.voice_notifications_enabled !== false;
            if (msg.voice) {
                root.voiceState = msg.voice.voice_state || "idle";
                root.voiceDetail = msg.voice.detail || "";
                root.lastTranscript = msg.voice.last_transcript || "";
                root.voiceReady = !!msg.voice.ready;
                root.micEnabled = !!msg.voice.mic_enabled;
                root.wakeActive = !!msg.voice.wake_active;
                root.voiceNotes = msg.voice.notes || [];
            }
            root.lastError = "";
            break;
        case "state":
            root.assistantState = msg.assistant_state || "idle";
            root.stateDetail = msg.detail || "";
            root.conversationActive = (
                root.assistantState === "listening" ||
                root.assistantState === "transcribing" ||
                root.assistantState === "thinking" ||
                root.assistantState === "speaking"
            );
            break;
        case "voice_state":
            root.voiceState = msg.voice_state || "idle";
            root.voiceDetail = msg.detail || "";
            if (msg.mic_enabled !== undefined) root.micEnabled = !!msg.mic_enabled;
            if (msg.wake_active !== undefined) root.wakeActive = !!msg.wake_active;
            break;
        case "amplitude":
            root.amplitude = Math.max(0.0, Math.min(1.0, msg.level || 0.0));
            break;
        case "transcript":
            root.lastTranscript = msg.text || "";
            break;
        case "chat_append": {
            const next = root.conversation.slice();
            next.push({
                role: msg.role || "assistant",
                text: msg.text || "",
                provider: msg.provider || "",
                model: msg.model || "",
                source: msg.source || "text"
            });
            if (next.length > 80) next.shift();
            root.conversation = next;
            break;
        }
        case "approval_request": {
            const items = root.pendingApprovals.slice();
            items.unshift(msg);
            root.pendingApprovals = items;
            root.hudVisibilityRequested(true);
            break;
        }
        case "approval_resolved":
            root.pendingApprovals = root.pendingApprovals.filter(a => a.request_id !== msg.request_id);
            break;
        case "memory_updated":
        case "memory_saved":
        case "memory_deleted":
            if (msg.memories) root.memories = msg.memories;
            break;
        case "audit_updated":
            if (msg.audit) root.auditEvents = msg.audit;
            break;
        case "task_updated":
        case "tasks_updated":
            if (msg.tasks) root.tasks = msg.tasks;
            break;
        case "task_started":
        case "task_cancelled":
            root.refreshTasks();
            break;
        case "task_detail":
            if (msg.task) root.selectedTaskDetail = msg.task;
            break;
        case "schedules_updated":
        case "schedule_cancelled":
            if (msg.schedules) root.schedules = msg.schedules;
            break;
        case "skill_list":
            if (msg.skills) root.skills = msg.skills;
            break;
        case "specialist_list":
        case "specialist_updated":
            if (msg.specialists) root.specialists = msg.specialists;
            break;
        case "monitors_updated":
            if (msg.monitors) root.monitors = msg.monitors;
            if (msg.events) root.monitorEvents = msg.events;
            break;
        case "notifications_updated":
            if (msg.notifications) root.notifications = msg.notifications;
            break;
        case "notification":
            if (msg.notification) {
                root.lastNotification = msg.notification;
                const nextN = root.notifications.slice();
                nextN.unshift(msg.notification);
                if (nextN.length > 30) nextN.pop();
                root.notifications = nextN;
            }
            break;
        case "hud_visibility":
            root.hudVisibilityRequested(!!msg.visible);
            break;
        case "error":
            root.lastError = msg.error || "Unknown runtime error";
            break;
        }
    }

    Socket {
        id: socket
        path: root.socketPath
        connected: true

        parser: SplitParser {
            onRead: data => root._handleMessage(data)
        }

        onConnectionStateChanged: {
            root.connected = socket.connected;
            if (socket.connected) {
                root.reconnectDelayMs = 1000;
                root.lastError = "";
                reconnectTimer.stop();
            } else {
                root.assistantState = "error";
                root.stateDetail = "Disconnected";
                reconnectTimer.interval = root.reconnectDelayMs;
                root.reconnectDelayMs = Math.min(15000, root.reconnectDelayMs * 2);
                reconnectTimer.restart();
            }
        }

        onError: err => {
            root.connected = false;
            reconnectTimer.interval = root.reconnectDelayMs;
            root.reconnectDelayMs = Math.min(15000, root.reconnectDelayMs * 2);
            reconnectTimer.restart();
        }
    }

    Timer {
        id: reconnectTimer
        repeat: false
        onTriggered: {
            if (!socket.connected) {
                socket.connected = true;
            }
        }
    }
}
