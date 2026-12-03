document.addEventListener("DOMContentLoaded", function () {
    var alertBox = document.getElementById("alertBox");
    var complaintForm = document.getElementById("complaintForm");
    var complaintsList = document.getElementById("studentComplaintsBody");
    var welcomeText =
        document.getElementById("studentWelcome") ||
        document.getElementById("welcomeUser") ||
        document.getElementById("userName") ||
        document.getElementById("welcomeText");
    var logoutBtn = document.getElementById("logoutBtn");
    var departmentSelect = document.getElementById("complaintDepartment");
    var photoInput = document.getElementById("problemPhoto");
    var photoSelection = document.getElementById("photoSelection");
    var photoFileName = document.getElementById("photoFileName");
    var removePhotoBtn = document.getElementById("removeProblemPhoto");
    var titleInput = document.getElementById("complaintTitle");
    var descriptionInput = document.getElementById("complaintDescription");
    var categorySelect = document.getElementById("complaintCategory");
    var categorySuggestion = document.getElementById("categorySuggestion");
    var categorySuggestionText = document.getElementById("categorySuggestionText");
    var applyCategorySuggestion = document.getElementById("applyCategorySuggestion");
    var categorySuggestionTimer = null;
    var categorySuggestionRequest = 0;
    var suggestedCategory = "";

    function updatePhotoSelection() {
        if (!photoInput || !photoSelection || !photoFileName) {
            return;
        }
        var selectedFile = photoInput.files && photoInput.files[0];
        photoFileName.textContent = selectedFile ? selectedFile.name : "";
        photoSelection.classList.toggle("hidden", !selectedFile);
    }

    if (photoInput) {
        photoInput.addEventListener("change", updatePhotoSelection);
    }
    if (removePhotoBtn && photoInput) {
        removePhotoBtn.addEventListener("click", function () {
            photoInput.value = "";
            updatePhotoSelection();
            photoInput.focus();
        });
    }

    function showAlert(msg, type) {
        if (!alertBox) {
            window.alert(msg);
            return;
        }
        alertBox.textContent = msg;
        alertBox.className = "alert " + (type === "success" ? "alert-success" : "alert-error");
        alertBox.classList.remove("hidden");
    }

    function hideAlert() {
        if (!alertBox) {
            return;
        }
        alertBox.textContent = "";
        alertBox.classList.add("hidden");
    }

    function setStat(id, val) {
        var el = document.getElementById(id);
        if (el) {
            el.textContent = val;
        }
    }

    function escapeHtml(str) {
        var s = str === null || str === undefined ? "" : String(str);
        return s
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function getStatusBadge(status) {
        var normalized = String(status || "Pending").trim().toLowerCase();
        var badgeClass = "badge-pending";
        if (normalized === "reviewed") badgeClass = "badge-reviewed";
        if (normalized === "assigned") badgeClass = "badge-assigned";
        if (normalized === "in progress") badgeClass = "badge-in-progress";
        if (normalized === "resolved") badgeClass = "badge-resolved";
        if (normalized === "rejected") badgeClass = "badge-rejected";
        return '<span class="badge ' + badgeClass + '">' + escapeHtml(status || "Pending") + "</span>";
    }

    function formatTimelineDate(value) {
        var date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return escapeHtml(value);
        }
        return escapeHtml(date.toLocaleDateString([], {
            day: "numeric",
            month: "short"
        }));
    }

    function renderComplaintFeedback(complaint) {
        var feedback = complaint.feedback;
        if (feedback) {
            return '<div class="feedback-submitted"><strong>Your rating: ' +
                escapeHtml(feedback.rating) + "/5</strong>" +
                (feedback.comment
                    ? '<p class="feedback-comment">' + escapeHtml(feedback.comment) + "</p>"
                    : "") +
                "</div>";
        }
        if (String(complaint.status || "").toLowerCase() !== "resolved") {
            return '<span class="feedback-availability">Available after resolution</span>';
        }

        var complaintId = escapeHtml(complaint.id);
        return '<details class="feedback-details">' +
            "<summary>Share feedback</summary>" +
            '<form class="complaint-feedback-form" data-id="' + complaintId + '">' +
            '<label for="feedbackRating-' + complaintId + '">Rating</label>' +
            '<select id="feedbackRating-' + complaintId + '" name="rating" class="form-control" required>' +
            '<option value="">Choose rating</option>' +
            '<option value="5">5 - Excellent</option>' +
            '<option value="4">4 - Good</option>' +
            '<option value="3">3 - Okay</option>' +
            '<option value="2">2 - Poor</option>' +
            '<option value="1">1 - Very poor</option>' +
            "</select>" +
            '<label for="feedbackComment-' + complaintId + '">Comment (optional)</label>' +
            '<textarea id="feedbackComment-' + complaintId + '" name="comment" class="form-control" rows="2" maxlength="1000" placeholder="Tell us about your experience"></textarea>' +
            '<button type="submit" class="btn btn-primary btn-sm">Send feedback</button>' +
            "</form></details>";
    }

    function renderComplaintTimelineRow(complaint) {
        var timeline = Array.isArray(complaint.timeline) ? complaint.timeline : [];
        var hasSubmissionEvent = timeline.some(function (event) {
            return event.event_type === "submitted" || event.event_type === "legacy_submitted";
        });
        if (!hasSubmissionEvent) {
            timeline.unshift({
                status: "Submitted",
                admin_remark: "Complaint registered",
                event_type: "submitted",
                changed_at: complaint.created_at || ""
            });
        }

        var eventRows = timeline.map(function (event) {
            var isSubmission = event.event_type === "submitted" || event.event_type === "legacy_submitted";
            var status = isSubmission ? "Submitted" : event.status;
            var remark = event.admin_remark || (isSubmission ? "Complaint registered" : "—");
            var date = event.changed_at
                ? '<time datetime="' + escapeHtml(event.changed_at) + '">' + formatTimelineDate(event.changed_at) + "</time>"
                : "—";
            return "<tr>" +
                "<td>" + getStatusBadge(status) + "</td>" +
                "<td>" + escapeHtml(remark) + "</td>" +
                "<td>" + date + "</td>" +
                "</tr>";
        });

        var complaintId = escapeHtml(complaint.id);
        var hasIncompleteHistory = !hasSubmissionEvent || timeline.some(function (event) {
            return event.event_type === "legacy_submitted" || event.event_type === "legacy_snapshot";
        });
        var historyNote = hasIncompleteHistory
            ? '<p class="timeline-history-note">Earlier status changes were not recorded. Available dates and current status are shown.</p>'
            : "";
        return '<tr class="complaint-timeline-row" id="complaintTimeline-' + complaintId + '" hidden>' +
            '<td colspan="8"><section class="complaint-timeline-panel" aria-label="Complaint timeline">' +
            "<h3>Complaint timeline</h3>" +
            historyNote +
            '<div class="table-responsive"><table class="data-table complaint-timeline-table">' +
            "<thead><tr><th>Status</th><th>Remarks</th><th>Date</th></tr></thead>" +
            "<tbody>" + eventRows.join("") + "</tbody>" +
            "</table></div></section></td></tr>";
    }

    async function loadDepartments() {
        if (!departmentSelect) return;
        try {
            var data = await apiRequest(scApiUrl("get_departments"), { method: "GET" });
            departmentSelect.innerHTML = '<option value="">Select Department</option>';
            var departments = Array.isArray(data.departments) ? data.departments : [];
            departments.forEach(function (department) {
                var option = document.createElement("option");
                option.value = department.id;
                option.textContent = department.name;
                departmentSelect.appendChild(option);
            });
            if (departments.length === 0) {
                departmentSelect.innerHTML = '<option value="">No departments available</option>';
                showAlert("No departments are configured. Please contact an administrator.", "error");
            }
        } catch (err) {
            departmentSelect.innerHTML = '<option value="">Could not load departments</option>';
            showAlert((err && err.message) || "Could not load departments.", "error");
        }
    }

    async function apiRequest(url, options) {
        var opts = options || {};
        opts.credentials = "include";
        var res = await fetch(url, opts);
        var raw = await res.text();
        var data = null;
        try {
            data = JSON.parse(raw);
        } catch (parseErr) {
            var cleanText = raw.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
            throw new Error(cleanText || "Server error (HTTP " + res.status + ")");
        }
        if (res.status === 401) {
            window.location.href = "index.html";
            throw new Error((data && data.message) || "Please log in first.");
        }
        if (!res.ok || (data && data.status === "error")) {
            throw new Error((data && data.message) || "Request failed (HTTP " + res.status + ")");
        }
        return data;
    }

    async function requestCategorySuggestion(requestNumber) {
        try {
            var data = await apiRequest(scApiUrl("suggest_category"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    title: titleInput ? titleInput.value.trim() : "",
                    description: descriptionInput ? descriptionInput.value.trim() : ""
                })
            });
            if (requestNumber !== categorySuggestionRequest) return;

            var suggestion = data && data.suggestion;
            if (!suggestion || !suggestion.category) {
                throw new Error("The category model returned no suggestion.");
            }
            suggestedCategory = suggestion.category;
            categorySuggestionText.textContent =
                "Suggested category: " + suggestedCategory + ". You can apply it or keep your choice.";
            applyCategorySuggestion.disabled = !Array.from(categorySelect.options).some(function (option) {
                return option.value === suggestedCategory;
            });
        } catch (_error) {
            if (requestNumber !== categorySuggestionRequest) return;
            suggestedCategory = "";
            categorySuggestionText.textContent =
                "Suggestion unavailable right now. You can still choose a category manually.";
            applyCategorySuggestion.disabled = true;
        }
    }

    function scheduleCategorySuggestion() {
        if (!categorySuggestion || !categorySuggestionText || !applyCategorySuggestion) return;
        window.clearTimeout(categorySuggestionTimer);
        categorySuggestionRequest += 1;
        suggestedCategory = "";
        applyCategorySuggestion.disabled = true;

        var title = titleInput ? titleInput.value.trim() : "";
        var description = descriptionInput ? descriptionInput.value.trim() : "";
        if (!title && !description) {
            categorySuggestion.classList.add("hidden");
            return;
        }

        categorySuggestion.classList.remove("hidden");
        categorySuggestionText.textContent = "Analyzing your issue...";
        var requestNumber = categorySuggestionRequest;
        categorySuggestionTimer = window.setTimeout(function () {
            requestCategorySuggestion(requestNumber);
        }, 500);
    }

    function clearCategorySuggestion() {
        window.clearTimeout(categorySuggestionTimer);
        categorySuggestionRequest += 1;
        suggestedCategory = "";
        if (categorySuggestion) categorySuggestion.classList.add("hidden");
        if (applyCategorySuggestion) applyCategorySuggestion.disabled = true;
    }

    if (titleInput) titleInput.addEventListener("input", scheduleCategorySuggestion);
    if (descriptionInput) descriptionInput.addEventListener("input", scheduleCategorySuggestion);
    if (applyCategorySuggestion && categorySelect) {
        applyCategorySuggestion.addEventListener("click", function () {
            if (!suggestedCategory) return;
            categorySelect.value = suggestedCategory;
            categorySelect.dispatchEvent(new Event("change", { bubbles: true }));
            applyCategorySuggestion.disabled = true;
        });
    }

    async function loadComplaints() {
        try {
            var data = await apiRequest(scApiUrl("get_complaints"), { method: "GET" });
            hideAlert();

            if (welcomeText) {
                var userName = (data && data.user_name) || (data && data.user && data.user.full_name);
                if (userName) welcomeText.textContent = "Welcome, " + userName;
            }

            var complaints = data && Array.isArray(data.complaints) ? data.complaints : [];
            var stats = data && data.stats ? data.stats : null;
            var pendingCount = stats ? (stats.pending || 0) : complaints.filter(function (c) {
                return String(c.status || "Pending").trim().toLowerCase() === "pending";
            }).length;
            var progressCount = stats ? (stats.in_progress || 0) : complaints.filter(function (c) {
                return ["reviewed", "assigned", "in progress"].indexOf(
                    String(c.status || "").trim().toLowerCase()
                ) !== -1;
            }).length;
            var resolvedCount = stats ? (stats.resolved || 0) : complaints.filter(function (c) {
                return String(c.status || "").trim().toLowerCase() === "resolved";
            }).length;
            setStat("statTotal", stats ? (stats.total || complaints.length) : complaints.length);
            setStat("statPending", pendingCount);
            setStat("statInProgress", progressCount);
            setStat("statResolved", resolvedCount);

            if (complaintsList) {
                if (complaints.length === 0) {
                    complaintsList.innerHTML = '<tr><td colspan="8" class="text-center">No complaints submitted yet.</td></tr>';
                } else {
                    var html = "";
                    for (var i = 0; i < complaints.length; i++) {
                        var c = complaints[i];
                        var photoHtml = c.photo_path
                            ? '<div style="margin-top:6px;"><a href="photo-viewer.html?src=' + encodeURIComponent(c.photo_path) + '&amp;from=student">View photo</a></div>'
                            : "";
                        html += '<tr id="complaint-' + escapeHtml(c.id) + '" data-id="' + escapeHtml(c.id) + '">' +
                            "<td>#" + escapeHtml(c.id) + "</td>" +
                            "<td><strong>" + escapeHtml(c.title) + "</strong>" +
                            '<div class="text-muted">' + escapeHtml(c.description) + "</div>" +
                            photoHtml + "</td>" +
                            "<td>" + escapeHtml(c.department || "General") + "</td>" +
                            "<td>" + escapeHtml(c.category || "General") + "</td>" +
                            "<td>" + getStatusBadge(c.status) + "</td>" +
                            "<td>" + escapeHtml(c.admin_remark || "-") + "</td>" +
                            "<td>" + renderComplaintFeedback(c) + "</td>" +
                            '<td><button type="button" class="btn btn-outline btn-sm complaint-timeline-toggle" data-timeline-id="complaintTimeline-' +
                            escapeHtml(c.id) + '" aria-controls="complaintTimeline-' + escapeHtml(c.id) +
                            '" aria-expanded="false">View timeline</button></td>' +
                            "</tr>";
                        html += renderComplaintTimelineRow(c);
                    }
                    complaintsList.innerHTML = html;
                }
            }
            return true;
        } catch (err) {
            showAlert((err && err.message) || "Could not load complaints.", "error");
            return false;
        }
    }

    if (complaintForm) {
        complaintForm.addEventListener("submit", async function (e) {
            e.preventDefault();
            hideAlert();

            var titleEl =
                document.getElementById("title") ||
                document.getElementById("complaintTitle") ||
                complaintForm.querySelector("[name='title']");
            var deptSelect =
                document.getElementById("complaintDepartment") ||
                document.getElementById("department") ||
                complaintForm.querySelector("[name='department']");
            var descEl =
                document.getElementById("description") ||
                document.getElementById("complaintDescription") ||
                complaintForm.querySelector("[name='description']");
            var categoryEl =
                document.getElementById("complaintCategory") ||
                complaintForm.querySelector("[name='category']");
            var photoEl =
                document.getElementById("problemPhoto") ||
                complaintForm.querySelector("[name='problem_photo']");

            var departmentId = deptSelect && deptSelect.value ? deptSelect.value.trim() : "";

            var title = titleEl && titleEl.value ? titleEl.value.trim() : "";
            var description = descEl && descEl.value ? descEl.value.trim() : "";
            var category = categoryEl && categoryEl.value ? categoryEl.value.trim() : "";

            if (!title || !description) {
                showAlert("Please enter complaint title and description.", "error");
                return;
            }
            if (!departmentId) {
                showAlert("Please select a department.", "error");
                return;
            }
            if (!category) {
                showAlert("Please select a category.", "error");
                return;
            }

            var btn = complaintForm.querySelector("button[type='submit']");
            if (btn) {
                btn.disabled = true;
            }

            try {
                var formData = new FormData();
                formData.append("title", title);
                formData.append("department_id", departmentId);
                formData.append("category", category);
                formData.append("description", description);
                if (photoEl && photoEl.files && photoEl.files[0]) {
                    formData.append("problem_photo", photoEl.files[0]);
                }
                var data = await apiRequest(scApiUrl("create_complaint"), {
                    method: "POST",
                    body: formData
                });
                var successMessage = (data && data.message) || "Complaint submitted successfully!";
                if (data && data.priority) {
                    successMessage += " Priority: " + data.priority + ".";
                }
                complaintForm.reset();
                updatePhotoSelection();
                clearCategorySuggestion();
                if (await loadComplaints()) {
                    showAlert(successMessage, "success");
                }
                document.dispatchEvent(new Event("scms:notification-refresh"));
            } catch (err) {
                showAlert((err && err.message) || "Failed to submit complaint.", "error");
            } finally {
                if (btn) {
                    btn.disabled = false;
                }
            }
        });
    }

    if (logoutBtn) {
        logoutBtn.addEventListener("click", async function (e) {
            e.preventDefault();
            var originalButtonText = logoutBtn.textContent;
            logoutBtn.disabled = true;
            logoutBtn.textContent = "Logging out...";
            try {
                var response = await fetch(scApiUrl("logout"), {
                    method: "POST",
                    credentials: "include"
                });
                var data = await response.json();
                if (!response.ok || data.status !== "success") {
                    throw new Error(data.message || "Could not log out.");
                }
                window.location.replace("index.html");
            } catch (err) {
                showAlert((err && err.message) || "Could not log out. Please try again.", "error");
                logoutBtn.disabled = false;
                logoutBtn.textContent = originalButtonText;
            }
        });
    }

    if (complaintsList) {
        complaintsList.addEventListener("submit", async function (event) {
            var form = event.target.closest(".complaint-feedback-form");
            if (!form) return;
            event.preventDefault();
            var button = form.querySelector('button[type="submit"]');
            var feedback = new FormData(form);
            if (button) button.disabled = true;
            try {
                await apiRequest(scApiUrl("submit_feedback"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        complaint_id: Number(form.getAttribute("data-id")),
                        rating: Number(feedback.get("rating")),
                        comment: String(feedback.get("comment") || "").trim()
                    })
                });
                if (await loadComplaints()) {
                    showAlert("Thank you for sharing your feedback.", "success");
                }
                document.dispatchEvent(new Event("scms:notification-refresh"));
            } catch (err) {
                showAlert((err && err.message) || "Could not submit feedback.", "error");
                if (button) button.disabled = false;
            }
        });

        complaintsList.addEventListener("click", function (event) {
            var toggle = event.target.closest(".complaint-timeline-toggle");
            if (!toggle) return;
            var timelineRow = document.getElementById(toggle.getAttribute("data-timeline-id"));
            if (!timelineRow) return;
            var expanded = toggle.getAttribute("aria-expanded") === "true";
            toggle.setAttribute("aria-expanded", String(!expanded));
            toggle.textContent = expanded ? "View timeline" : "Hide timeline";
            timelineRow.hidden = expanded;
        });
    }

    window.addEventListener("pageshow", function (event) {
        if (event.persisted) loadComplaints();
    });
    loadDepartments();
    loadComplaints();
});