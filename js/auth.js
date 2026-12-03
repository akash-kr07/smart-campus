document.addEventListener("DOMContentLoaded", () => {
    const loginForm = document.getElementById("adminLoginForm") || document.getElementById("loginForm") || document.querySelector("form");
    const registerForm = document.getElementById("registerForm");
    const loginRole = document.body.getAttribute("data-login-portal") || "admin";

    function showAlert(message, type = "error") {
        const alertBox =
            document.getElementById("adminAlertBox") ||
            document.getElementById("alertBox");
        if (!alertBox) {
            alert(message);
            return;
        }
        alertBox.textContent = message;
        alertBox.className = `alert alert-${type}`;
        alertBox.classList.remove("hidden");
    }

    if (loginForm) {
        loginForm.addEventListener("submit", async (e) => {
            e.preventDefault();

            const emailInput = loginForm.querySelector("#adminEmail, #loginEmail, input[name='email'], input[type='email']");
            const passwordInput = loginForm.querySelector("#adminPassword, #loginPassword, input[name='password'], input[type='password']");

            const email = emailInput ? emailInput.value.trim() : "";
            const password = passwordInput ? passwordInput.value : "";

            if (!email || !password) {
                showAlert("Please enter both email and password.");
                return;
            }

            const submitButton = loginForm.querySelector("button[type='submit']");
            const originalButtonText = submitButton ? submitButton.textContent : "";
            if (submitButton) {
                submitButton.disabled = true;
                submitButton.textContent = "Signing in...";
            }

            try {
                const res = await fetch(scApiUrl("login"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        email,
                        password,
                        portal: loginRole
                    }),
                    credentials: "include"
                });

                const rawText = await res.text();
                let data;
                try {
                    data = JSON.parse(rawText);
                } catch (err) {
                    showAlert("Server error: " + rawText.slice(0, 200));
                    return;
                }

                if (!res.ok || data.status !== "success") {
                    showAlert(data.message || "Invalid credentials.");
                    return;
                }

                const role = String(data.role || data.user?.role || "").toLowerCase();
                if (role !== loginRole) {
                    showAlert("This account is not a " + loginRole + " account. Please use the correct login portal.");
                    return;
                }
                window.location.href = loginRole === "student"
                    ? "student-dashboard.html"
                    : "admin-dashboard.html";
            } catch (err) {
                showAlert("Could not reach the Smart Campus API at 127.0.0.1:8000. Start XAMPP MySQL and run `python app.py`.");
            } finally {
                if (submitButton) {
                    submitButton.disabled = false;
                    submitButton.textContent = originalButtonText;
                }
            }
        });
    }

    if (registerForm) {
        registerForm.addEventListener("submit", async (e) => {
            e.preventDefault();

            const formData = new FormData(registerForm);
            const payload = Object.fromEntries(formData.entries());

            try {
                const res = await fetch(scApiUrl("register"), {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                    credentials: "include"
                });

                const rawText = await res.text();
                let data;
                try {
                    data = JSON.parse(rawText);
                } catch (err) {
                    showAlert("Server error: " + rawText.slice(0, 200));
                    return;
                }

                if (!res.ok || data.status !== "success") {
                    showAlert(data.message || "Registration failed.");
                    return;
                }

                showAlert("Registered successfully! You can log in now.", "success");
                registerForm.reset();
            } catch (err) {
                showAlert("Could not reach the Smart Campus API at 127.0.0.1:8000. Start XAMPP MySQL and run `python app.py`.");
            }
        });
    }
});