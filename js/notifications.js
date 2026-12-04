document.addEventListener("DOMContentLoaded", function () {
    var bell = document.getElementById("notificationBell");
    var panel = document.getElementById("notificationPanel");
    var unreadCount = document.getElementById("notificationUnreadCount");
    var notificationsList = document.getElementById("notificationsList");
    var markAllButton = document.getElementById("markAllNotificationsRead");
    var role = document.body.getAttribute("data-role");
    var dashboardPath = role === "admin"
        ? "admin-complaints.html"
        : "student-dashboard.html";
    var loading = false;
    var refreshQueued = false;
    var lastRenderedState = null;

    if (!bell || !panel || !unreadCount || !notificationsList || !markAllButton) {
        return;
    }

    function escapeHtml(value) {
        var element = document.createElement("span");
        element.textContent = value === null || value === undefined ? "" : String(value);
        return element.innerHTML;
    }

    function relativeTime(value) {
        var timestamp = Date.parse(value);
        if (!Number.isFinite(timestamp)) {
            return "";
        }
        var elapsed = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
        if (elapsed < 60) return "Just now";
        if (elapsed < 3600) return Math.floor(elapsed / 60) + " minutes ago";
        if (elapsed < 86400) return Math.floor(elapsed / 3600) + " hours ago";
        return Math.floor(elapsed / 86400) + " days ago";
    }

    function renderNotifications(notifications) {
        if (!Array.isArray(notifications) || notifications.length === 0) {
            notificationsList.innerHTML = '<p class="notifications-empty">No notifications yet.</p>';
            return;
        }

        notificationsList.innerHTML = notifications.map(function (notification) {
            var isRead = Boolean(notification.is_read);
            var complaintId = Number(notification.complaint_id);
            var href = dashboardPath;
            if (Number.isInteger(complaintId) && complaintId > 0) {
                href = dashboardPath + "#complaint-" + complaintId;
            } else if (role === "admin" && notification.event_type === "password_reset_request") {
                href = "admin-dashboard.html#password-reset";
            }
            var timestamp = relativeTime(notification.created_at);
            var timeHtml = timestamp
                ? '<time datetime="' + escapeHtml(notification.created_at) + '">' + timestamp + "</time>"
                : "";
            var whatsappLink = "";
            if (role === "admin" && notification.event_type === "password_reset_request") {
                var mobileMatch = String(notification.message || "").match(
                    /WhatsApp number provided:\s*(\+[0-9][0-9\s().-]*)/
                );
                if (mobileMatch) {
                    var mobileDigits = mobileMatch[1].replace(/\D/g, "");
                    if (mobileDigits.length >= 11 && mobileDigits.length <= 15) {
                        var message = "We received your student portal password reset request. Please contact campus administration to verify your identity and receive a temporary password.";
                        whatsappLink = '<a class="notification-whatsapp-link" href="https://wa.me/' +
                            mobileDigits + '?text=' + encodeURIComponent(message) +
                            '" target="_blank" rel="noopener noreferrer">Open WhatsApp</a>';
                    }
                }
            }
            return '<article class="notification-item ' + (isRead ? "read" : "unread") + '">' +
                '<a class="notification-link" href="' + href + '">' +
                "<strong>" + escapeHtml(notification.title) + "</strong>" +
                "<p>" + escapeHtml(notification.message) + "</p>" +
                timeHtml +
                "</a>" +
                '<div class="notification-actions">' + whatsappLink +
                '<button type="button" class="notification-state-toggle" data-notification-id="' +
                escapeHtml(notification.id) + '" data-read="' + isRead + '">' +
                (isRead ? "Mark unread" : "Mark as read") +
                "</button></div></article>";
        }).join("");
    }

    async function readResponse(response) {
        var payload;
        try {
            payload = await response.json();
        } catch (error) {
            throw new Error("The notification service returned an invalid response.");
        }
        if (response.status === 401) {
            window.location.href = "index.html";
            throw new Error("Please sign in again to view notifications.");
        }
        if (!response.ok || payload.status !== "success") {
            throw new Error(payload.message || "Could not update notifications.");
        }
        return payload;
    }

    async function loadNotifications(forceRefresh) {
        if (document.hidden) {
            return;
        }
        if (loading) {
            if (forceRefresh) refreshQueued = true;
            return;
        }
        loading = true;
        try {
            var response = await fetch(scApiUrl("get_notifications"), { credentials: "include" });
            var payload = await readResponse(response);
            var count = Number(payload.unread_count) || 0;
            var notifications = Array.isArray(payload.notifications) ? payload.notifications : [];
            var nextState = JSON.stringify([count, notifications]);
            unreadCount.textContent = count > 99 ? "99+" : String(count);
            unreadCount.hidden = count === 0;
            markAllButton.disabled = count === 0;
            if (nextState !== lastRenderedState) {
                renderNotifications(notifications);
                lastRenderedState = nextState;
            }
        } catch (error) {
            notificationsList.innerHTML =
                '<p class="notifications-empty" role="alert">' +
                escapeHtml(error.message || "Could not load notifications.") +
                "</p>";
        } finally {
            loading = false;
            if (refreshQueued) {
                refreshQueued = false;
                loadNotifications();
            }
        }
    }

    async function updateNotifications(payload) {
        var response = await fetch(scApiUrl("update_notification"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "include",
            body: JSON.stringify(payload)
        });
        await readResponse(response);
        await loadNotifications(true);
    }

    bell.addEventListener("click", function () {
        var isOpen = bell.getAttribute("aria-expanded") === "true";
        bell.setAttribute("aria-expanded", String(!isOpen));
        panel.hidden = isOpen;
        if (!isOpen) {
            loadNotifications();
        }
    });

    markAllButton.addEventListener("click", async function () {
        markAllButton.disabled = true;
        try {
            await updateNotifications({ mark_all_read: true });
        } catch (error) {
            notificationsList.innerHTML =
                '<p class="notifications-empty" role="alert">' +
                escapeHtml(error.message || "Could not mark notifications as read.") +
                "</p>";
            markAllButton.disabled = false;
        }
    });

    notificationsList.addEventListener("click", async function (event) {
        var link = event.target.closest(".notification-link");
        if (link) {
            var target = new URL(link.href, window.location.href);
            if (
                target.origin === window.location.origin
                && target.pathname === window.location.pathname
            ) {
                event.preventDefault();
                panel.hidden = true;
                bell.setAttribute("aria-expanded", "false");
                if (target.hash && window.location.hash !== target.hash) {
                    window.history.pushState(null, "", target.pathname + target.search + target.hash);
                }
                var complaint = target.hash
                    ? document.getElementById(decodeURIComponent(target.hash.slice(1)))
                    : null;
                if (complaint) {
                    complaint.scrollIntoView({ behavior: "smooth", block: "center" });
                }
            }
            return;
        }

        var button = event.target.closest(".notification-state-toggle");
        if (!button) return;
        button.disabled = true;
        try {
            await updateNotifications({
                notification_id: Number(button.getAttribute("data-notification-id")),
                is_read: button.getAttribute("data-read") !== "true"
            });
        } catch (error) {
            notificationsList.insertAdjacentHTML(
                "afterbegin",
                '<p class="notifications-empty" role="alert">' +
                    escapeHtml(error.message || "Could not update the notification.") +
                "</p>"
            );
            button.disabled = false;
        }
    });

    document.addEventListener("click", function (event) {
        if (!event.target.closest(".notification-center")) {
            panel.hidden = true;
            bell.setAttribute("aria-expanded", "false");
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
            panel.hidden = true;
            bell.setAttribute("aria-expanded", "false");
        }
    });

    document.addEventListener("visibilitychange", function () {
        loadNotifications();
    });
    document.addEventListener("scms:notification-refresh", function () {
        loadNotifications(true);
    });

    if (typeof window.io === "function") {
        var socketOptions = { withCredentials: true };
        var notificationSocket = window.location.port === "5500" || window.location.port === "5501"
            ? window.io("http://127.0.0.1:8000", socketOptions)
            : window.io(socketOptions);
        notificationSocket.on("notification_update", function () {
            loadNotifications(true);
        });
        notificationSocket.on("connect", function () {
            loadNotifications(true);
        });
    }

    window.setInterval(loadNotifications, 10000);
    loadNotifications();
});
