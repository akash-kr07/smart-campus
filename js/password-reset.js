document.addEventListener("DOMContentLoaded", () => {
    const requestForm = document.getElementById("passwordResetRequestForm");
    const showButton = document.getElementById("showPasswordReset");
    const hideButton = document.getElementById("hidePasswordReset");
    const alertBox =
        document.getElementById("studentAlertBox") ||
        document.getElementById("adminAlertBox") ||
        document.getElementById("alertBox");

    if (!requestForm || !showButton || !hideButton || !alertBox) {
        return;
    }

    function showMessage(message, isSuccess = false) {
        alertBox.textContent = message;
        alertBox.className = "alert " + (isSuccess ? "alert-success" : "alert-error");
        alertBox.classList.remove("hidden");
    }

    function closeResetForm() {
        requestForm.classList.add("hidden");
        showButton.classList.remove("hidden");
    }

    showButton.addEventListener("click", () => {
        requestForm.classList.remove("hidden");
        showButton.classList.add("hidden");
        alertBox.classList.add("hidden");
        document.getElementById("passwordResetIdentifier").focus();
    });

    hideButton.addEventListener("click", () => {
        closeResetForm();
        alertBox.classList.add("hidden");
    });

    const registerButton = document.getElementById("tabRegisterBtn");
    if (registerButton) {
        registerButton.addEventListener("click", closeResetForm);
    }
    const loginButton = document.getElementById("tabLoginBtn");
    if (loginButton) {
        loginButton.addEventListener("click", closeResetForm);
    }

    requestForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        alertBox.classList.add("hidden");
        const submitButton = requestForm.querySelector("button[type='submit']");
        const originalText = submitButton.textContent;
        submitButton.disabled = true;
        submitButton.textContent = "Sending...";
        try {
            const response = await fetch(scApiUrl("password-reset/request"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    identifier: document.getElementById("passwordResetIdentifier").value.trim(),
                    mobile_number: document.getElementById("passwordResetMobile").value.trim()
                }),
                credentials: "include"
            });
            const data = await response.json();
            if (!response.ok || data.status !== "success") {
                throw new Error(data.message || "Could not request a password reset.");
            }
            showMessage(data.message, true);
            requestForm.reset();
        } catch (error) {
            showMessage(error.message || "Could not request a password reset.");
        } finally {
            submitButton.disabled = false;
            submitButton.textContent = originalText;
        }
    });
});
