document.addEventListener("DOMContentLoaded", function () {
    const dateOfBirth = document.getElementById("date_of_birth");
    const ageField = document.getElementById("age");
    const address = document.getElementById("address");
    const addressCount = document.getElementById("address-count");
    const registrationForm = document.getElementById("patient-registration-form");
    const password = document.getElementById("password");
    const confirmPassword = document.getElementById("confirm_password");

    function updateAge() {
        if (!dateOfBirth || !ageField || !dateOfBirth.value) {
            if (ageField) {
                ageField.value = "";
            }
            return;
        }

        const birthDate = new Date(`${dateOfBirth.value}T00:00:00`);
        if (Number.isNaN(birthDate.getTime())) {
            ageField.value = "";
            return;
        }

        const today = new Date();
        let age = today.getFullYear() - birthDate.getFullYear();
        const birthdayHasNotOccurred =
            today.getMonth() < birthDate.getMonth() ||
            (today.getMonth() === birthDate.getMonth() &&
                today.getDate() < birthDate.getDate());

        if (birthdayHasNotOccurred) {
            age -= 1;
        }

        ageField.value = age >= 0 ? String(age) : "";
    }

    function updateAddressCount() {
        if (address && addressCount) {
            addressCount.textContent = String(address.value.length);
        }
    }

    function validatePasswordConfirmation() {
        if (password && confirmPassword) {
            confirmPassword.setCustomValidity(
                confirmPassword.value && confirmPassword.value !== password.value
                    ? "Passwords do not match."
                    : ""
            );
        }
    }

    if (dateOfBirth) {
        dateOfBirth.addEventListener("change", updateAge);
        updateAge();
    }

    if (address) {
        address.addEventListener("input", updateAddressCount);
        updateAddressCount();
    }

    if (password && confirmPassword) {
        password.addEventListener("input", validatePasswordConfirmation);
        confirmPassword.addEventListener("input", validatePasswordConfirmation);
    }

    if (registrationForm) {
        registrationForm.addEventListener("submit", validatePasswordConfirmation);
    }
});
