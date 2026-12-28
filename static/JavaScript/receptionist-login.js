document.addEventListener("DOMContentLoaded", function () {
    const toggle = document.querySelector("[data-password-toggle]");
    const password = document.getElementById("password");
    if (!toggle || !password) return;

    toggle.addEventListener("click", function () {
        const showPassword = password.type === "password";
        password.type = showPassword ? "text" : "password";
        toggle.classList.toggle("is-visible", showPassword);
        toggle.setAttribute("aria-pressed", String(showPassword));
        toggle.setAttribute("aria-label", showPassword ? "Hide password" : "Show password");
    });
});
