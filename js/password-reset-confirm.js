document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("token") || "";
    const portal = params.get("portal") || "";
    const form = document.getElementById("passwordResetConfirmForm");
    const alertBox = document.getElementById("passwordResetAlert");
    const loginLink = document.getElementById("passwordResetLoginLink");

    if (portal === "admin" || portal === "student") {
        loginLink.href = portal + "-login.html";
    }

    function showMessage(message, isSuccess = false) {
        alertBox.textContent = message;
        alertBox.className = "alert " + (isSuccess ? "alert-success" : "alert-error");
        alertBox.classList.remove("hidden");
    }

    if (!token || !["admin", "student"].includes(portal)) {
        form.querySelector("button[type='submit']").disabled = true;
        showMessage("This password reset link is invalid or expired.");
        return;
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        alertBox.classList.add("hidden");
        const password = document.getElementById("newPassword").value;
        const confirmation = document.getElementById("confirmPassword").value;
        if (password !== confirmation) {
            showMessage("The passwords do not match.");
            return;
        }

        const button = form.querySelector("button[type='submit']");
        const originalText = button.textContent;
        button.disabled = true;
        button.textContent = "Updating...";
        try {
            const response = await fetch(scApiUrl("password-reset/confirm"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ token, portal, password }),
                credentials: "include"
            });
            const data = await response.json();
            if (!response.ok || data.status !== "success") {
                throw new Error(data.message || "Could not update the password.");
            }
            showMessage(data.message, true);
            form.reset();
            setTimeout(() => {
                window.location.href = loginLink.href;
            }, 1200);
        } catch (error) {
            showMessage(error.message || "Could not update the password.");
        } finally {
            button.disabled = false;
            button.textContent = originalText;
        }
    });
});
