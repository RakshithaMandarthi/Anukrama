document.addEventListener("DOMContentLoaded", function () {
    const toggle = document.querySelector("[data-password-toggle]");
    const password = document.getElementById("password");

    if (!toggle || !password) {
        return;
    }

    toggle.addEventListener("click", function () {
        const shouldShow = password.type === "password";
        password.type = shouldShow ? "text" : "password";
        const label = toggle.querySelector("[data-password-toggle-label]");
        if (label) label.textContent = shouldShow ? "Hide" : "Show";
        else toggle.textContent = shouldShow ? "Hide" : "Show";
        toggle.setAttribute("aria-label", shouldShow ? "Hide password" : "Show password");
        toggle.setAttribute("aria-pressed", String(shouldShow));
    });

    const doctorForm = document.querySelector("[data-doctor-login-form]");
    if (doctorForm) {
        let isSubmitting = false;
        doctorForm.addEventListener("submit", function (event) {
            if (isSubmitting) {
                event.preventDefault();
                return;
            }

            isSubmitting = true;
            const submitButton = doctorForm.querySelector('button[type="submit"]');
            if (!submitButton) return;
            submitButton.disabled = true;
            submitButton.setAttribute("aria-busy", "true");
            submitButton.classList.add("is-submitting");
            const label = submitButton.querySelector("[data-submit-label]");
            if (label) label.textContent = "Signing in...";
        });
    }
});
