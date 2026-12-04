document.addEventListener("DOMContentLoaded", () => {
    const logoutBtn = document.getElementById("adminLogoutBtn");
    const statusFilter = document.getElementById("statusFilter");
    const categoryFilter = document.getElementById("categoryFilter");
    const searchInput = document.getElementById("searchInput");
    const adminComplaintsBody = document.getElementById("adminComplaintsBody");
    const refreshComplaintsBtn = document.getElementById("refreshComplaintsBtn");
    const adminStudentPasswordResetForm = document.getElementById("adminStudentPasswordResetForm");
    const adminChangePasswordForm = document.getElementById("adminChangePasswordForm");

    let allComplaints = [];
    let departmentChart = null;
    let statusChart = null;

    function showAlert(message, type = "error") {
        const alertBox = document.getElementById("alertBox");
        if (!alertBox) return;
        alertBox.textContent = message;
        alertBox.className = `alert alert-${type}`;
        alertBox.classList.remove("hidden");
    }

    function escapeHtml(str) {
        if (!str) return "";
        const div = document.createElement("div");
        div.textContent = String(str);
        return div.innerHTML;
    }

    function getStatusBadge(status) {
        const s = String(status || "Pending").toLowerCase();
        if (s === "resolved") return `<span class="badge badge-resolved">Resolved</span>`;
        if (s === "rejected") return `<span class="badge badge-rejected">Rejected</span>`;
        if (s === "in progress") return `<span class="badge badge-in-progress">In Progress</span>`;
        if (s === "reviewed") return `<span class="badge badge-reviewed">Reviewed</span>`;
        if (s === "assigned") return `<span class="badge badge-assigned">Assigned</span>`;
        return `<span class="badge badge-pending">Pending</span>`;
    }

    function getPriorityBadge(priority) {
        const normalized = String(priority || "Medium").trim().toLowerCase();
        const knownPriorities = {
            urgent: "priority-urgent",
            high: "priority-high",
            medium: "priority-medium",
            low: "priority-low"
        };
        const label = knownPriorities[normalized]
            ? normalized[0].toUpperCase() + normalized.slice(1)
            : "Medium";
        const badgeClass = knownPriorities[normalized] || knownPriorities.medium;
        return `<span class="badge priority-badge ${badgeClass}">${label}</span>`;
    }

    function updateStats(list) {
        const totalEl = document.getElementById("adminStatTotal");
        const pendingEl = document.getElementById("adminStatPending");
        const progressEl = document.getElementById("adminStatInProgress");
        const resolvedEl = document.getElementById("adminStatResolved");
        const rejectedEl = document.getElementById("adminStatRejected");
        const averageTimeEl = document.getElementById("adminAvgResolutionTime");
        const averageTimeNote = document.getElementById("adminResolutionTimeNote");

        if (totalEl) totalEl.textContent = list.length;
        if (pendingEl) pendingEl.textContent = list.filter(c => String(c.status || "").toLowerCase() === "pending").length;
        if (progressEl) progressEl.textContent = list.filter(c =>
            ["reviewed", "assigned", "in progress"].includes(String(c.status || "").toLowerCase())
        ).length;
        if (resolvedEl) resolvedEl.textContent = list.filter(c => String(c.status || "").toLowerCase() === "resolved").length;
        if (rejectedEl) rejectedEl.textContent = list.filter(c => String(c.status || "").toLowerCase() === "rejected").length;

        const resolutionDurations = list
            .filter(c => String(c.status || "").toLowerCase() === "resolved")
            .map(c => Date.parse(c.resolved_at) - Date.parse(c.created_at))
            .filter(duration => Number.isFinite(duration) && duration >= 0);
        if (averageTimeEl) {
            if (resolutionDurations.length) {
                const averageDays = resolutionDurations.reduce((total, duration) => total + duration, 0)
                    / resolutionDurations.length / (1000 * 60 * 60 * 24);
                averageTimeEl.textContent = averageDays < 1
                    ? `${(averageDays * 24).toFixed(1)} hrs`
                    : `${averageDays.toFixed(1)} days`;
            } else {
                averageTimeEl.textContent = "—";
            }
        }
        if (averageTimeNote) {
            averageTimeNote.textContent = resolutionDurations.length
                ? `Based on ${resolutionDurations.length} timed resolution${resolutionDurations.length === 1 ? "" : "s"}`
                : "Tracked from new resolutions";
        }
    }

    function renderAnalytics(list) {
        const departmentCanvas = document.getElementById("departmentChart");
        const statusCanvas = document.getElementById("statusChart");
        const departmentEmpty = document.getElementById("departmentChartEmpty");
        const statusEmpty = document.getElementById("statusChartEmpty");

        if (!departmentCanvas || !statusCanvas) return;
        if (typeof Chart === "undefined") {
            showAlert("Analytics charts could not load. Check your internet connection and reload the page.");
            return;
        }

        const departmentTotals = new Map();
        list.forEach(complaint => {
            const department = String(complaint.department || "Unassigned").trim() || "Unassigned";
            departmentTotals.set(department, (departmentTotals.get(department) || 0) + 1);
        });
        const departments = Array.from(departmentTotals.entries())
            .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
        const statusNames = ["Pending", "Reviewed", "Assigned", "In Progress", "Resolved", "Rejected"];
        const statusTotals = statusNames.map(status =>
            list.filter(complaint => String(complaint.status || "Pending").toLowerCase() === status.toLowerCase()).length
        );
        const isEmpty = list.length === 0;

        if (departmentEmpty) departmentEmpty.classList.toggle("hidden", !isEmpty);
        if (statusEmpty) statusEmpty.classList.toggle("hidden", !isEmpty);
        departmentCanvas.classList.toggle("hidden", isEmpty);
        statusCanvas.classList.toggle("hidden", isEmpty);

        if (departmentChart) departmentChart.destroy();
        if (statusChart) statusChart.destroy();

        if (isEmpty) return;

        departmentChart = new Chart(departmentCanvas, {
            type: "bar",
            data: {
                labels: departments.map(([name]) => name),
                datasets: [{
                    label: "Complaints",
                    data: departments.map(([, count]) => count),
                    backgroundColor: departments.map((_, index) => index === 0 ? "#3268df" : "#b9caf3"),
                    borderRadius: 8,
                    borderSkipped: false,
                    maxBarThickness: 32
                }]
            },
            options: {
                indexAxis: "y",
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        backgroundColor: "#172844",
                        titleColor: "#ffffff",
                        bodyColor: "#e5edfc",
                        borderColor: "rgba(255, 255, 255, 0.14)",
                        borderWidth: 1,
                        padding: 11,
                        cornerRadius: 9,
                        callbacks: { label: context => ` ${context.parsed.x} complaint${context.parsed.x === 1 ? "" : "s"}` }
                    }
                },
                scales: {
                    x: {
                        beginAtZero: true,
                        ticks: { precision: 0, color: "#7b879a", font: { size: 11 }, padding: 8 },
                        grid: { color: "#e9eef6", drawBorder: false }
                    },
                    y: {
                        ticks: { color: "#59677e", font: { size: 11 } },
                        grid: { display: false }
                    }
                }
            }
        });

        statusChart = new Chart(statusCanvas, {
            type: "doughnut",
            data: {
                labels: statusNames,
                datasets: [{
                    data: statusTotals,
                    backgroundColor: ["#e6a93c", "#6678df", "#20a6a2", "#4a83e7", "#2ba779", "#df6870"],
                    borderColor: "#ffffff",
                    borderWidth: 5,
                    hoverOffset: 7
                }]
            },
            options: {
                maintainAspectRatio: false,
                cutout: "68%",
                plugins: {
                    legend: {
                        position: "bottom",
                        labels: {
                            color: "#59677e",
                            padding: 18,
                            usePointStyle: true,
                            pointStyle: "circle",
                            font: { size: 11, weight: 600 }
                        }
                    },
                    tooltip: {
                        backgroundColor: "#172844",
                        titleColor: "#ffffff",
                        bodyColor: "#e5edfc",
                        borderColor: "rgba(255, 255, 255, 0.14)",
                        borderWidth: 1,
                        padding: 11,
                        cornerRadius: 9,
                        callbacks: { label: context => ` ${context.label}: ${context.raw}` }
                    }
                }
            }
        });
    }

    function renderComplaints(list) {
        if (!adminComplaintsBody) return;

        if (!list || list.length === 0) {
            adminComplaintsBody.innerHTML = `<tr><td colspan="8" class="text-center">No matching complaints found.</td></tr>`;
            return;
        }

        adminComplaintsBody.innerHTML = list.map(item => {
            const photoHtml = item.photo_path
                ? `<div class="admin-photo-link"><a href="photo-viewer.html?src=${encodeURIComponent(item.photo_path)}&amp;from=admin">View attached photo</a></div>`
                : "";
            return `
                <tr id="complaint-${escapeHtml(item.id)}" data-id="${escapeHtml(item.id)}">
                    <td>#${escapeHtml(item.id)}</td>
                    <td>
                        <strong>${escapeHtml(item.student_name || "Student")}</strong>
                        <div class="small-text">${escapeHtml(item.enrollment_no || "")}</div>
                        <div class="small-text">${escapeHtml(item.student_email || "")}</div>
                    </td>
                    <td>
                        <strong>${escapeHtml(item.title)}</strong>
                        <div class="small-text">${escapeHtml(item.description)}</div>
                        ${photoHtml}
                    </td>
                    <td>${escapeHtml(item.department)}</td>
                    <td>${getPriorityBadge(item.priority)}</td>
                    <td>${getStatusBadge(item.status)}</td>
                    <td>
                        <select class="form-control status-select" data-id="${escapeHtml(item.id)}">
                            <option value="Pending" ${item.status === "Pending" ? "selected" : ""}>Pending</option>
                            <option value="Reviewed" ${item.status === "Reviewed" ? "selected" : ""}>Reviewed</option>
                            <option value="Assigned" ${item.status === "Assigned" ? "selected" : ""}>Assigned</option>
                            <option value="In Progress" ${item.status === "In Progress" ? "selected" : ""}>In Progress</option>
                            <option value="Resolved" ${item.status === "Resolved" ? "selected" : ""}>Resolved</option>
                            <option value="Rejected" ${item.status === "Rejected" ? "selected" : ""}>Rejected</option>
                        </select>
                    </td>
                    <td>
                        <input type="text" class="form-control remark-input" data-id="${escapeHtml(item.id)}" placeholder="e.g. Issue verified, assigned to electrician..." value="${escapeHtml(item.admin_remark || "")}" style="margin-bottom: 6px;">
                        <button type="button" class="btn btn-primary btn-sm save-update-btn" data-id="${escapeHtml(item.id)}">Save Update</button>
                    </td>
                </tr>
            `;
        }).join("");
    }

    function applyFilters() {
        const selectedStatus = statusFilter ? statusFilter.value.trim().toLowerCase() : "all";
        const selectedCategory = categoryFilter ? categoryFilter.value.trim().toLowerCase() : "all";
        const query = searchInput ? searchInput.value.trim().toLowerCase() : "";

        const filtered = allComplaints.filter(item => {
            const itemStatus = String(item.status || "Pending").trim().toLowerCase();
            const matchesStatus = (!selectedStatus || selectedStatus === "all") || (itemStatus === selectedStatus);
            const itemCategory = String(item.category || item.department || "Uncategorized").trim().toLowerCase();
            const matchesCategory = (!selectedCategory || selectedCategory === "all") || (itemCategory === selectedCategory);

            const haystack = [
                item.title,
                item.description,
                item.department,
                item.category,
                item.priority,
                item.student_name,
                item.enrollment_no,
                item.student_email
            ].join(" ").toLowerCase();

            const matchesSearch = (!query) || haystack.includes(query);
            return matchesStatus && matchesCategory && matchesSearch;
        });

        const countLabel = document.getElementById("complaintCount");
        if (countLabel) {
            countLabel.textContent = `Showing ${filtered.length} of ${allComplaints.length} reports`;
        }
        renderComplaints(filtered);
    }

    function updateCategoryOptions(list) {
        if (!categoryFilter) return;

        const selectedCategory = categoryFilter.value;
        const categories = new Map();
        list.forEach(item => {
            const category = String(item.category || item.department || "Uncategorized").trim() || "Uncategorized";
            const key = category.toLowerCase();
            if (!categories.has(key)) categories.set(key, category);
        });

        categoryFilter.innerHTML = "";
        categoryFilter.add(new Option("All categories", "all"));
        Array.from(categories.entries())
            .sort((a, b) => a[1].localeCompare(b[1]))
            .forEach(([value, label]) => categoryFilter.add(new Option(label, value)));

        categoryFilter.value = categories.has(selectedCategory) ? selectedCategory : "all";
    }

    async function loadComplaints() {
        try {
            const res = await fetch(scApiUrl("get_complaints"), { credentials: "include" });
            const rawText = await res.text();
            let data;
            try {
                data = JSON.parse(rawText);
            } catch (err) {
                if (adminComplaintsBody) {
                    adminComplaintsBody.innerHTML = `<tr><td colspan="8" class="text-center">Invalid response from server.</td></tr>`;
                } else {
                    showAlert("Invalid response from the complaint service.");
                }
                return;
            }

            if (res.status === 401) {
                window.location.replace("admin-login.html");
                return;
            }

            if (res.status === 403 || (data.role && String(data.role).toLowerCase() !== "admin")) {
                showAlert("Admin session required. Please log in with an admin account.");
                return;
            }

            if (!res.ok || data.status !== "success") {
                const message = data.message || "Failed to load complaints.";
                if (adminComplaintsBody) {
                    adminComplaintsBody.innerHTML = `<tr><td colspan="8" class="text-center">${escapeHtml(message)}</td></tr>`;
                } else {
                    showAlert(message);
                }
                return;
            }

            allComplaints = Array.isArray(data.complaints) ? data.complaints : [];
            updateCategoryOptions(allComplaints);
            updateStats(allComplaints);
            renderAnalytics(allComplaints);
            applyFilters();
        } catch (err) {
            if (adminComplaintsBody) {
                adminComplaintsBody.innerHTML = `<tr><td colspan="8" class="text-center">Error loading complaints.</td></tr>`;
            } else {
                showAlert("Error loading complaint data.");
            }
        }
    }

    if (logoutBtn) {
        logoutBtn.addEventListener("click", async () => {
            const originalButtonText = logoutBtn.textContent;
            logoutBtn.disabled = true;
            logoutBtn.textContent = "Logging out...";
            try {
                const response = await fetch(scApiUrl("logout"), {
                    method: "POST",
                    credentials: "include"
                });
                const data = await response.json();
                if (!response.ok || data.status !== "success") {
                    throw new Error(data.message || "Could not log out.");
                }
                window.location.replace("admin-login.html");
            } catch (error) {
                showAlert(error.message || "Could not log out. Please try again.");
                logoutBtn.disabled = false;
                logoutBtn.textContent = originalButtonText;
            }
        });
    }

    if (adminStudentPasswordResetForm) {
        adminStudentPasswordResetForm.addEventListener("submit", async event => {
            event.preventDefault();
            const button = adminStudentPasswordResetForm.querySelector("button[type='submit']");
            const originalText = button.textContent;
            button.disabled = true;
            button.textContent = "Setting password...";
            try {
                const response = await fetch(scApiUrl("admin/reset-student-password"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    credentials: "include",
                    body: JSON.stringify({
                        identifier: document.getElementById("resetStudentIdentifier").value.trim(),
                        password: document.getElementById("resetStudentPassword").value
                    })
                });
                const data = await response.json();
                if (!response.ok || data.status !== "success") {
                    throw new Error(data.message || "Could not reset the student password.");
                }
                showAlert(data.message, "success");
                adminStudentPasswordResetForm.reset();
            } catch (error) {
                showAlert(error.message || "Could not reset the student password.");
            } finally {
                button.disabled = false;
                button.textContent = originalText;
            }
        });
    }

    if (adminChangePasswordForm) {
        adminChangePasswordForm.addEventListener("submit", async event => {
            event.preventDefault();
            const button = adminChangePasswordForm.querySelector("button[type='submit']");
            const originalText = button.textContent;
            button.disabled = true;
            button.textContent = "Changing password...";
            try {
                const response = await fetch(scApiUrl("change-password"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    credentials: "include",
                    body: JSON.stringify({
                        current_password: document.getElementById("currentAdminPassword").value,
                        new_password: document.getElementById("newAdminPassword").value
                    })
                });
                const data = await response.json();
                if (!response.ok || data.status !== "success") {
                    throw new Error(data.message || "Could not change your password.");
                }
                showAlert(data.message, "success");
                adminChangePasswordForm.reset();
            } catch (error) {
                showAlert(error.message || "Could not change your password.");
            } finally {
                button.disabled = false;
                button.textContent = originalText;
            }
        });
    }

    if (adminComplaintsBody) {
        adminComplaintsBody.addEventListener("click", async (e) => {
            const btn = e.target.closest(".save-update-btn");
            if (!btn) return;

            const complaintId = btn.dataset.id;
            const row = adminComplaintsBody.querySelector(`tr[data-id="${complaintId}"]`);
            if (!row) return;

            const statusSelect = row.querySelector(".status-select");
            const remarkInput = row.querySelector(".remark-input");
            const originalButtonText = btn.textContent;
            btn.disabled = true;
            btn.textContent = "Saving...";

            try {
                const res = await fetch(scApiUrl("update_complaint"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    credentials: "include",
                    body: JSON.stringify({
                        complaint_id: Number(complaintId),
                        status: statusSelect ? statusSelect.value : "Pending",
                        admin_remark: remarkInput ? remarkInput.value.trim() : ""
                    })
                });
                const data = await res.json();

                if (!res.ok || data.status !== "success") {
                    showAlert(data.message || "Could not update complaint.");
                    return;
                }

                showAlert(`Complaint #${complaintId} updated!`, "success");
                loadComplaints();
            } catch (err) {
                showAlert("Error updating complaint.");
            } finally {
                btn.disabled = false;
                btn.textContent = originalButtonText;
            }
        });
    }

    if (statusFilter) {
        statusFilter.addEventListener("change", applyFilters);
    }

    if (categoryFilter) {
        categoryFilter.addEventListener("change", applyFilters);
    }

    if (searchInput) {
        searchInput.addEventListener("input", applyFilters);
    }

    if (refreshComplaintsBtn) {
        refreshComplaintsBtn.addEventListener("click", async () => {
            const label = document.getElementById("refreshComplaintsLabel");
            refreshComplaintsBtn.disabled = true;
            refreshComplaintsBtn.classList.add("is-refreshing");
            if (label) label.textContent = "Refreshing...";
            try {
                await loadComplaints();
            } finally {
                refreshComplaintsBtn.disabled = false;
                refreshComplaintsBtn.classList.remove("is-refreshing");
                if (label) label.textContent = "Refresh";
            }
        });
    }

    window.addEventListener("pageshow", event => {
        if (event.persisted) loadComplaints();
    });
    loadComplaints();
});