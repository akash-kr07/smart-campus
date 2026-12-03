(function () {
    const photo = document.getElementById("complaintPhoto");
    const message = document.getElementById("photoViewerMessage");
    const backLink = document.getElementById("backToComplaints");
    const query = new URLSearchParams(window.location.search);
    const source = query.get("src") || "";
    const returnToStudent = query.get("from") === "student";
    const allowedPhotoPath = /^uploads\/[^/]+\.(?:jpe?g|png|webp)$/i;

    const referrer = document.referrer ? new URL(document.referrer) : null;
    const cameFromDashboard = referrer
        && referrer.origin === window.location.origin
        && (referrer.pathname.endsWith("/admin-complaints.html")
            || referrer.pathname.endsWith("/admin-dashboard.html")
            || referrer.pathname.endsWith("/student-dashboard.html"));
    backLink.href = returnToStudent
        ? "student-dashboard.html"
        : "admin-complaints.html";

    backLink.addEventListener("click", event => {
        if (cameFromDashboard) {
            event.preventDefault();
            window.history.back();
        }
    });

    function showMessage(text) {
        message.textContent = text;
        message.hidden = false;
    }

    if (!allowedPhotoPath.test(source)) {
        showMessage("This photo link is invalid.");
        return;
    }

    photo.addEventListener("load", () => {
        photo.hidden = false;
    });
    photo.addEventListener("error", () => {
        showMessage("The attached photo could not be loaded.");
    });
    photo.src = source;
})();
