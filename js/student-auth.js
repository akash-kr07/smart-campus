document.addEventListener("DOMContentLoaded", () => {
    const tabLoginBtn = document.getElementById("tabLoginBtn");
    const tabRegisterBtn = document.getElementById("tabRegisterBtn");
    const loginForm = document.getElementById("loginForm");
    const registerForm = document.getElementById("registerForm");
    const alertBox = document.getElementById("studentAlertBox");
    const resetTrigger = document.getElementById("showPasswordReset");

    function showMessage(message, isSuccess = false) {
        alertBox.textContent = message;
        alertBox.className = "alert " + (isSuccess ? "alert-success" : "alert-error");
        alertBox.classList.remove("hidden");
    }

    function hideMessage() {
        alertBox.textContent = "";
        alertBox.classList.add("hidden");
    }

    function openLogin() {
        hideMessage();
        tabLoginBtn.classList.add("active");
        tabRegisterBtn.classList.remove("active");
        tabLoginBtn.setAttribute("aria-pressed", "true");
        tabRegisterBtn.setAttribute("aria-pressed", "false");
        loginForm.classList.remove("hidden");
        registerForm.classList.add("hidden");
        resetTrigger.classList.remove("hidden");
    }

    function openRegister() {
        hideMessage();
        tabRegisterBtn.classList.add("active");
        tabLoginBtn.classList.remove("active");
        tabRegisterBtn.setAttribute("aria-pressed", "true");
        tabLoginBtn.setAttribute("aria-pressed", "false");
        registerForm.classList.remove("hidden");
        loginForm.classList.add("hidden");
        resetTrigger.classList.add("hidden");
    }

    tabLoginBtn.addEventListener("click", openLogin);
    tabRegisterBtn.addEventListener("click", openRegister);

    async function sendJson(url, payload) {
        const response = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            credentials: "include"
        });
        const rawText = await response.text();
        let data;
        try {
            data = JSON.parse(rawText);
        } catch {
            throw new Error(rawText.replace(/<[^>]*>/g, " ").trim() || "Invalid server response.");
        }
        if (!response.ok || data.status === "error") {
            throw new Error(data.message || "Request failed.");
        }
        return data;
    }

    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideMessage();

        const payload = {
            email: document.getElementById("loginEmail").value.trim(),
            password: document.getElementById("loginPassword").value,
            portal: "student"
        };
        if (!payload.email || !payload.password) {
            showMessage("Please enter both email and password.");
            return;
        }

        const button = loginForm.querySelector("button[type='submit']");
        const originalButtonHtml = button.innerHTML;
        button.disabled = true;
        button.textContent = "Signing in...";
        try {
            const data = await sendJson(scApiUrl("login"), payload);
            showMessage(data.message || "Login successful! Redirecting...", true);
            setTimeout(() => {
                window.location.href = "student-dashboard.html";
            }, 400);
        } catch (error) {
            showMessage(error.message || "Login failed.");
        } finally {
            button.disabled = false;
            button.innerHTML = originalButtonHtml;
        }
    });

    registerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideMessage();

        const payload = {
            full_name: document.getElementById("regFullName").value.trim(),
            email: document.getElementById("regEmail").value.trim(),
            enrollment_no: document.getElementById("regEnrollment").value.trim(),
            department: document.getElementById("regDepartment").value.trim(),
            password: document.getElementById("regPassword").value
        };
        if (!payload.full_name || !payload.email || !payload.password) {
            showMessage("Please fill Full Name, Email, and Password.");
            return;
        }

        const button = registerForm.querySelector("button[type='submit']");
        const originalButtonText = button.textContent;
        button.disabled = true;
        button.textContent = "Creating account...";
        try {
            const data = await sendJson(scApiUrl("register"), payload);
            showMessage(data.message || "Student account created! Switching to login...", true);
            registerForm.reset();
            setTimeout(() => {
                openLogin();
                document.getElementById("loginEmail").value = payload.email;
            }, 700);
        } catch (error) {
            showMessage(error.message || "Registration failed.");
        } finally {
            button.disabled = false;
            button.textContent = originalButtonText;
        }
    });
});
