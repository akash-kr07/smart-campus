if (window.location.port === "5500" || window.location.port === "5501") {
    window.SC_API_BASE = "http://127.0.0.1:8000/api";
} else {
    window.SC_API_BASE = window.location.origin + "/api";
}

window.scApiUrl = function (endpoint) {
    return window.SC_API_BASE + "/" + endpoint.replace(/^\/+/, "");
};
