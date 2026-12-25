document.addEventListener("DOMContentLoaded", function () {
    const dateOfBirth = document.getElementById("date_of_birth");
    const ageField = document.getElementById("age");
    const address = document.getElementById("address");
    const addressCount = document.getElementById("address-count");
    const registrationForm = document.getElementById("patient-registration-form");
    const phonePattern = /^[6-9][0-9]{9}$/;
    const phoneErrorMessage = "Please enter a valid 10-digit Indian mobile number.";
    const pincodePattern = /^[1-9][0-9]{5}$/;
    const pincodeErrorMessage = "Please enter a valid 6-digit Indian PIN code.";
    const districtErrorMessage = "Please enter a district of no more than 100 characters.";

    function validatePhone(field, errorElement, showEmptyError) {
        if (!field || !errorElement) {
            return true;
        }

        const isValid = phonePattern.test(field.value);
        const shouldShowError = !isValid && (field.value.length > 0 || showEmptyError);
        field.setCustomValidity(isValid || (!field.value && !showEmptyError) ? "" : phoneErrorMessage);
        errorElement.textContent = shouldShowError ? phoneErrorMessage : "";
        errorElement.hidden = !shouldShowError;
        field.setAttribute("aria-invalid", shouldShowError ? "true" : "false");
        return isValid;
    }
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

    if (dateOfBirth) {
        dateOfBirth.addEventListener("change", updateAge);
        updateAge();
    }

    if (address) {
        address.addEventListener("input", updateAddressCount);
        updateAddressCount();
    }

    const patientPhone = document.getElementById("phone");
    const guardianPhone = document.getElementById("guardian_phone");
    const district = document.getElementById("district");
    const pincode = document.getElementById("pincode");
    [
        [patientPhone, document.getElementById("phone-error")],
        [guardianPhone, document.getElementById("guardian-phone-error")],
    ].forEach(([field, errorElement]) => {
        if (!field || !errorElement) {
            return;
        }

        field.addEventListener("input", () => validatePhone(field, errorElement, false));
        field.addEventListener("invalid", () => validatePhone(field, errorElement, true));
        validatePhone(field, errorElement, false);
    });

    function validateDistrict(showEmptyError) {
        if (!district) {
            return true;
        }
        const rawValue = district.value;
        const value = rawValue.trim();
        const isValid = value.length > 0 && value.length <= 100;
        const shouldShowError = !isValid && (rawValue.length > 0 || showEmptyError);
        district.setCustomValidity(isValid || (!rawValue && !showEmptyError) ? "" : districtErrorMessage);
        const errorElement = document.getElementById("district-error");
        errorElement.textContent = shouldShowError ? districtErrorMessage : "";
        errorElement.hidden = !shouldShowError;
        district.setAttribute("aria-invalid", shouldShowError ? "true" : "false");
        return isValid;
    }

    function validatePincode(showEmptyError) {
        if (!pincode) {
            return true;
        }
        const isValid = pincodePattern.test(pincode.value);
        const shouldShowError = !isValid && (pincode.value.length > 0 || showEmptyError);
        pincode.setCustomValidity(isValid || (!pincode.value && !showEmptyError) ? "" : pincodeErrorMessage);
        const errorElement = document.getElementById("pincode-error");
        errorElement.textContent = shouldShowError ? pincodeErrorMessage : "";
        errorElement.hidden = !shouldShowError;
        pincode.setAttribute("aria-invalid", shouldShowError ? "true" : "false");
        return isValid;
    }

    if (district) {
        district.addEventListener("input", () => validateDistrict(false));
        district.addEventListener("invalid", () => validateDistrict(true));
        validateDistrict(false);
    }

    if (pincode) {
        pincode.addEventListener("input", () => validatePincode(false));
        pincode.addEventListener("invalid", () => validatePincode(true));
        validatePincode(false);
    }

    if (registrationForm) {
        registrationForm.addEventListener("submit", (event) => {
            const patientPhoneIsValid = validatePhone(patientPhone, document.getElementById("phone-error"), true);
            const guardianPhoneIsValid = validatePhone(guardianPhone, document.getElementById("guardian-phone-error"), true);
            const districtIsValid = validateDistrict(true);
            const pincodeIsValid = validatePincode(true);
            if (!patientPhoneIsValid || !guardianPhoneIsValid || !districtIsValid || !pincodeIsValid) {
                event.preventDefault();
                const invalidField = !patientPhoneIsValid ? patientPhone
                    : !guardianPhoneIsValid ? guardianPhone
                    : !districtIsValid ? district
                    : pincode;
                invalidField.reportValidity();
            }
        });
    }
});
