document.addEventListener("DOMContentLoaded", function () {
    const body = document.body;
    const sections = Array.from(document.querySelectorAll("[data-page]"));
    const navItems = Array.from(document.querySelectorAll("[data-nav]"));
    const initialPage = body.dataset.initialPage || "overview";

    function showPage(name) {
        sections.forEach(function (section) {
            section.classList.toggle("is-visible", section.dataset.page === name);
        });
        document.querySelectorAll(".receptionist-sidebar [data-nav]").forEach(function (item) {
            item.classList.toggle("is-active", item.dataset.nav === name);
        });
    }

    navItems.forEach(function (item) {
        item.addEventListener("click", function () {
            showPage(item.dataset.nav);
        });
    });
    showPage(initialPage);

    const birthDate = document.getElementById("date_of_birth");
    const age = document.getElementById("age");
    function updateAge() {
        if (!birthDate || !age || !birthDate.value) {
            if (age) age.value = "";
            return;
        }
        const birth = new Date(birthDate.value + "T00:00:00");
        if (Number.isNaN(birth.getTime())) return;
        const today = new Date();
        let calculated = today.getFullYear() - birth.getFullYear();
        if (today.getMonth() < birth.getMonth() ||
            (today.getMonth() === birth.getMonth() && today.getDate() < birth.getDate())) {
            calculated -= 1;
        }
        age.value = calculated >= 0 ? String(calculated) : "";
    }
    if (birthDate) {
        birthDate.addEventListener("change", updateAge);
        updateAge();
    }

    const form = document.getElementById("receptionist-registration-form");
    if (form) {
        form.addEventListener("submit", function () {
            if (!form.checkValidity()) return;
            const button = form.querySelector(".submit-registration");
            if (button) {
                button.disabled = true;
                button.textContent = "Registering...";
            }
        });
    }

    const appointmentForm = document.getElementById("receptionist-appointment-form");
    if (appointmentForm) {
        const patientName = document.getElementById("appointment-patient-name");
        const patientId = document.getElementById("appointment-patient-id");
        const patientSuggestions = document.getElementById("appointment-patient-suggestions");
        const patientLookupMessage = document.querySelector("[data-patient-lookup-message]");
        const registerPatientLink = document.querySelector("[data-register-patient-link]");
        const department = document.getElementById("appointment-department");
        const service = document.getElementById("appointment-service");
        const doctor = document.getElementById("appointment-doctor");
        const appointmentDate = document.getElementById("appointment-date");
        const dateHint = document.querySelector("[data-appointment-date-hint]");
        const appointmentMessage = document.querySelector("[data-appointment-message]");
        const appointmentSuccess = document.querySelector("[data-appointment-success]");
        const submitButton = appointmentForm.querySelector(".submit-appointment");
        let searchTimer;
        let searchController;

        function showAppointmentMessage(message) {
            appointmentSuccess.hidden = true;
            appointmentMessage.textContent = message;
            appointmentMessage.hidden = false;
        }

        function clearAppointmentMessage() {
            appointmentMessage.textContent = "";
            appointmentMessage.hidden = true;
        }

        function minimumAppointmentDate() {
            const tomorrow = new Date();
            tomorrow.setDate(tomorrow.getDate() + 1);
            return [
                tomorrow.getFullYear(),
                String(tomorrow.getMonth() + 1).padStart(2, "0"),
                String(tomorrow.getDate()).padStart(2, "0")
            ].join("-");
        }

        appointmentDate.min = minimumAppointmentDate();

        function closePatientSuggestions() {
            patientSuggestions.hidden = true;
            patientName.setAttribute("aria-expanded", "false");
        }

        function renderPatientSuggestions(patients) {
            patientSuggestions.replaceChildren();
            if (!patients.length) {
                closePatientSuggestions();
                patientLookupMessage.textContent = "No registered patients match that search.";
                patientLookupMessage.hidden = false;
                registerPatientLink.hidden = false;
                return;
            }

            patientLookupMessage.hidden = true;
            registerPatientLink.hidden = true;
            patients.forEach(function (patient) {
                const option = document.createElement("button");
                option.type = "button";
                option.className = "patient-suggestion";
                option.setAttribute("role", "option");
                option.setAttribute(
                    "aria-label",
                    patient.name + ", patient ID " + patient.patient_id +
                    (patient.phone ? ", phone " + patient.phone : "")
                );
                const name = document.createElement("strong");
                name.textContent = patient.name;
                const details = document.createElement("small");
                details.textContent = patient.patient_id +
                    (patient.phone ? " · " + patient.phone : "");
                option.append(name, details);
                option.addEventListener("click", function () {
                    patientName.value = patient.name;
                    patientId.value = patient.patient_id;
                    patientLookupMessage.textContent =
                        "Selected patient ID: " + patient.patient_id;
                    patientLookupMessage.hidden = false;
                    registerPatientLink.hidden = true;
                    closePatientSuggestions();
                });
                patientSuggestions.appendChild(option);
            });
            patientSuggestions.hidden = false;
            patientName.setAttribute("aria-expanded", "true");
        }

        patientName.addEventListener("input", function () {
            patientId.value = "";
            patientLookupMessage.hidden = true;
            registerPatientLink.hidden = true;
            clearAppointmentMessage();
            window.clearTimeout(searchTimer);
            if (searchController) searchController.abort();

            const query = patientName.value.trim();
            if (query.length < 2) {
                patientSuggestions.replaceChildren();
                closePatientSuggestions();
                return;
            }

            searchTimer = window.setTimeout(async function () {
                searchController = new AbortController();
                try {
                    const response = await fetch(
                        "/receptionist/api/appointments/patients?q=" +
                            encodeURIComponent(query),
                        {
                            headers: { Accept: "application/json" },
                            credentials: "same-origin",
                            signal: searchController.signal
                        }
                    );
                    const payload = await response.json();
                    if (!response.ok) {
                        throw new Error(payload.error || "Patient search is unavailable.");
                    }
                    renderPatientSuggestions(payload.patients);
                } catch (error) {
                    if (error.name === "AbortError") return;
                    closePatientSuggestions();
                    patientLookupMessage.textContent =
                        "Patient search is temporarily unavailable. Please try again.";
                    patientLookupMessage.hidden = false;
                }
            }, 250);
        });

        patientName.addEventListener("keydown", function (event) {
            if (event.key === "Escape") closePatientSuggestions();
        });

        patientId.addEventListener("input", function () {
            patientId.value = patientId.value.trim().toUpperCase();
            patientName.value = "";
            patientLookupMessage.hidden = true;
            registerPatientLink.hidden = true;
            clearAppointmentMessage();
            window.clearTimeout(searchTimer);
            if (searchController) searchController.abort();

            const query = patientId.value.trim();
            if (query.length < 2) {
                patientSuggestions.replaceChildren();
                closePatientSuggestions();
                return;
            }

            searchTimer = window.setTimeout(async function () {
                searchController = new AbortController();
                try {
                    const response = await fetch(
                        "/receptionist/api/appointments/patients?q=" +
                            encodeURIComponent(query),
                        {
                            headers: { Accept: "application/json" },
                            credentials: "same-origin",
                            signal: searchController.signal
                        }
                    );
                    const payload = await response.json();
                    if (!response.ok) {
                        throw new Error(payload.error || "Patient search is unavailable.");
                    }
                    const exactMatch = payload.patients.find(function (patient) {
                        return patient.patient_id.toUpperCase() === query;
                    });
                    if (exactMatch) {
                        patientName.value = exactMatch.name;
                        patientId.value = exactMatch.patient_id;
                        patientLookupMessage.textContent =
                            "Selected patient ID: " + exactMatch.patient_id;
                        patientLookupMessage.hidden = false;
                        closePatientSuggestions();
                    } else {
                        renderPatientSuggestions(payload.patients);
                    }
                } catch (error) {
                    if (error.name === "AbortError") return;
                    closePatientSuggestions();
                    patientLookupMessage.textContent =
                        "Patient search is temporarily unavailable. Please try again.";
                    patientLookupMessage.hidden = false;
                }
            }, 250);
        });

        document.addEventListener("click", function (event) {
            if (!event.target.closest(".patient-lookup")) closePatientSuggestions();
        });

        async function loadDepartments() {
            try {
                const response = await fetch("/receptionist/api/appointments/departments", {
                    headers: { Accept: "application/json" },
                    credentials: "same-origin"
                });
                const payload = await response.json();
                if (!response.ok) {
                    throw new Error(payload.error || "Departments are unavailable.");
                }
                payload.departments.forEach(function (item) {
                    const option = document.createElement("option");
                    option.value = item.department_id;
                    option.textContent = item.department_name;
                    department.appendChild(option);
                });
            } catch (error) {
                showAppointmentMessage(
                    "Departments could not be loaded. Refresh the page and try again."
                );
            }
        }

        department.addEventListener("change", async function () {
            clearAppointmentMessage();
            service.value = "";
            doctor.replaceChildren();
            doctor.disabled = true;
            const initialDoctorOption = document.createElement("option");
            initialDoctorOption.value = "";
            initialDoctorOption.textContent = "Select department first";
            doctor.appendChild(initialDoctorOption);
            appointmentDate.value = "";
            appointmentDate.disabled = !department.value;
            dateHint.textContent = department.value
                ? "Choose a future appointment date."
                : "Select department first";

            if (!department.value) {
                service.placeholder = "Select department first";
                return;
            }

            const selectedDepartmentId = department.value;
            const selectedDepartment = department.options[department.selectedIndex];
            service.value = selectedDepartment.textContent;
            doctor.options[0].textContent = "Loading doctors...";
            try {
                const response = await fetch(
                    "/receptionist/api/appointments/doctors?department_id=" +
                        encodeURIComponent(department.value),
                    {
                        headers: { Accept: "application/json" },
                        credentials: "same-origin"
                    }
                );
                const payload = await response.json();
                if (!response.ok) {
                    throw new Error(payload.error || "Doctors are unavailable.");
                }
                if (department.value !== selectedDepartmentId) return;
                doctor.replaceChildren();
                const placeholder = document.createElement("option");
                placeholder.value = "";
                placeholder.textContent = payload.doctors.length
                    ? "Select doctor"
                    : "No doctors available";
                doctor.appendChild(placeholder);
                payload.doctors.forEach(function (item) {
                    const option = document.createElement("option");
                    option.value = item.doctor_id;
                    option.textContent = item.name;
                    doctor.appendChild(option);
                });
                doctor.disabled = payload.doctors.length === 0;
            } catch (error) {
                if (department.value !== selectedDepartmentId) return;
                doctor.replaceChildren();
                const failedOption = document.createElement("option");
                failedOption.value = "";
                failedOption.textContent = "Doctors could not be loaded";
                doctor.appendChild(failedOption);
                showAppointmentMessage(
                    "Doctors could not be loaded. Please try selecting the department again."
                );
            }
        });

        appointmentForm.addEventListener("submit", async function (event) {
            event.preventDefault();
            clearAppointmentMessage();
            appointmentSuccess.hidden = true;
            if (!patientId.value) {
                showAppointmentMessage("Select a registered patient from the search results.");
                patientName.focus();
                return;
            }
            if (!appointmentForm.reportValidity()) return;
            if (!appointmentDate.value || appointmentDate.value < minimumAppointmentDate()) {
                showAppointmentMessage("Choose an appointment date in the future.");
                appointmentDate.focus();
                return;
            }

            const originalButton = submitButton.innerHTML;
            submitButton.disabled = true;
            submitButton.textContent = "Generating...";
            try {
                const response = await fetch(appointmentForm.action, {
                    method: "POST",
                    body: new FormData(appointmentForm),
                    headers: { Accept: "application/json" },
                    credentials: "same-origin"
                });
                const payload = await response.json();
                if (!response.ok) {
                    throw new Error(payload.error || "The appointment could not be booked.");
                }
                appointmentMessage.hidden = true;
                appointmentSuccess.textContent =
                    "Appointment booked successfully. Your token number is " +
                    payload.token + ".";
                appointmentSuccess.hidden = false;
                appointmentForm.reset();
                patientId.value = "";
                patientSuggestions.replaceChildren();
                closePatientSuggestions();
                patientLookupMessage.hidden = true;
                registerPatientLink.hidden = true;
                service.value = "";
                service.placeholder = "Select department first";
                doctor.replaceChildren();
                const resetDoctorOption = document.createElement("option");
                resetDoctorOption.value = "";
                resetDoctorOption.textContent = "Select department first";
                doctor.appendChild(resetDoctorOption);
                doctor.disabled = true;
                appointmentDate.min = minimumAppointmentDate();
                appointmentDate.disabled = true;
                dateHint.textContent = "Select department first";
            } catch (error) {
                showAppointmentMessage(error.message);
            } finally {
                submitButton.innerHTML = originalButton;
                submitButton.disabled = false;
            }
        });

        loadDepartments();
    }

    const profileForm = document.querySelector("[data-receptionist-profile-form]");
    if (profileForm) {
        const profileEditButton = profileForm.querySelector("[data-profile-edit-button]");
        const profileMessage = profileForm.querySelector("[data-profile-message]");
        const profileInputs = Array.from(profileForm.querySelectorAll("[data-profile-input]"));
        let isEditingProfile = false;

        function setProfileEditing(enabled) {
            isEditingProfile = enabled;
            profileInputs.forEach(function (input) {
                input.hidden = !enabled;
                profileForm.querySelector(
                    '[data-profile-value="' + input.dataset.profileInput + '"]'
                ).hidden = enabled;
            });
            profileEditButton.querySelector("span").textContent =
                enabled ? "Save Profile" : "Edit Profile";
        }

        function setProfileMessage(message, isError) {
            profileMessage.textContent = message;
            profileMessage.dataset.error = isError ? "true" : "false";
            profileMessage.hidden = false;
        }

        profileForm.addEventListener("submit", async function (event) {
            event.preventDefault();
            if (!isEditingProfile) {
                profileMessage.hidden = true;
                setProfileEditing(true);
                const nameInput = profileForm.querySelector('[data-profile-input="full_name"]');
                nameInput.focus();
                return;
            }
            if (!profileForm.reportValidity()) return;

            profileEditButton.disabled = true;
            profileEditButton.querySelector("span").textContent = "Saving...";
            try {
                const response = await fetch(profileForm.action, {
                    method: "POST",
                    body: new FormData(profileForm),
                    headers: { Accept: "application/json" },
                    credentials: "same-origin"
                });
                const payload = await response.json();
                if (!response.ok) {
                    throw new Error(payload.error || "Profile changes could not be saved.");
                }

                const profile = payload.profile;
                profileInputs.forEach(function (input) {
                    const value = profile[input.dataset.profileInput] || "";
                    input.value = value;
                    profileForm.querySelector(
                        '[data-profile-value="' + input.dataset.profileInput + '"]'
                    ).textContent = value || "Not provided";
                });
                const fullName = profile.full_name || "";
                const nameParts = fullName.trim().split(/\s+/).filter(Boolean);
                const initials = nameParts.length > 1
                    ? nameParts[0][0] + nameParts[nameParts.length - 1][0]
                    : fullName.trim().slice(0, 2);
                profileForm.querySelector("[data-profile-avatar]").textContent =
                    initials.toUpperCase() || "—";
                profileForm.querySelector("[data-profile-name]").textContent =
                    fullName || "Not provided";
                profileForm.querySelector("[data-profile-designation]").textContent =
                    profile.designation || "Not provided";
                profileForm.querySelector(
                    '[data-profile-value="joining_date"]'
                ).textContent = profile.joining_date || "Not provided";
                setProfileEditing(false);
                setProfileMessage("Your profile has been updated.", false);
            } catch (error) {
                setProfileMessage(error.message, true);
                profileEditButton.querySelector("span").textContent = "Save Profile";
            } finally {
                profileEditButton.disabled = false;
            }
        });
    }
});
