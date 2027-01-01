document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-password-toggle]").forEach(function (toggle) {
        const passwordWrap = toggle.closest(".password-wrap");
        const password = passwordWrap && passwordWrap.querySelector('input[name="password"]');
        if (!password) return;

        toggle.addEventListener("click", function () {
            const shouldShow = password.type === "password";
            password.type = shouldShow ? "text" : "password";
            toggle.querySelector(".eye-icon").hidden = shouldShow;
            toggle.querySelector(".eye-off-icon").hidden = !shouldShow;
            toggle.setAttribute("aria-label", shouldShow ? "Hide password" : "Show password");
            toggle.setAttribute("aria-pressed", String(shouldShow));
        });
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
