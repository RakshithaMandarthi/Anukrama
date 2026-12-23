document.addEventListener("DOMContentLoaded", function () {
    const toggle = document.querySelector("[data-password-toggle]");
    const password = document.getElementById("password");

    if (!toggle || !password) {
        return;
    }

    toggle.addEventListener("click", function () {
        const shouldShow = password.type === "password";
        password.type = shouldShow ? "text" : "password";
        toggle.textContent = shouldShow ? "Hide" : "Show";
        toggle.setAttribute("aria-label", shouldShow ? "Hide password" : "Show password");
        toggle.setAttribute("aria-pressed", String(shouldShow));
    });
});
