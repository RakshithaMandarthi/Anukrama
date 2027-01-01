document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-password-toggle]").forEach(function (toggle) {
        const passwordWrap = toggle.closest(".password-wrap");
        const password = passwordWrap && passwordWrap.querySelector('input[name="password"]');
        if (!password) return;

        toggle.addEventListener("click", function () {
            const showPassword = password.type === "password";
            password.type = showPassword ? "text" : "password";
            toggle.querySelector(".eye-icon").hidden = showPassword;
            toggle.querySelector(".eye-off-icon").hidden = !showPassword;
            toggle.setAttribute("aria-pressed", String(showPassword));
            toggle.setAttribute("aria-label", showPassword ? "Hide password" : "Show password");
        });
    });
});
