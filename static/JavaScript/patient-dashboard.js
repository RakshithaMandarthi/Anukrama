document.addEventListener("DOMContentLoaded", function () {
    const body = document.body;
    const patientId = body.dataset.patientId;
    const storageKey = "anukrama.queue.v1";
    const profileKey = "anukrama.profile." + patientId;
    const departmentData = {
        "General Medicine": {
            service: "General Consultation",
            doctors: ["Dr. Ananya Rao", "Dr. Vikram Shah", "Dr. Kiran"]
        },
        Cardiology: {
            service: "Cardiology",
            doctors: ["Dr. Meera Nair", "Dr. Arjun Menon"]
        },
        Dermatology: {
            service: "Dermatology",
            doctors: ["Dr. Kavya Iyer", "Dr. Rohan Das"]
        },
        Pediatrics: {
            service: "Pediatrics",
            doctors: ["Dr. Neha Kapoor", "Dr. Sandeep Rao"]
        },
        Orthopedics: {
            service: "Orthopedics",
            doctors: ["Dr. Aditya Kulkarni", "Dr. Farah Khan"]
        }
    };
    const timeSlots = ["09:00 AM", "09:30 AM", "10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM", "01:00 PM", "01:30 PM", "02:00 PM", "02:30 PM", "03:00 PM", "03:30 PM"];
    const initialProfile = {
        name: body.dataset.patientName || "",
        phone: body.dataset.patientPhone || "",
        age: ageFromDate(body.dataset.patientDob),
        gender: body.dataset.patientGender || ""
    };
    let profile = initialProfile;
    let queue = [];
    let liveQueueRecords = [];
    let liveQueueSummary = null;
    let liveQueueState = "loading";
    let liveQueueRefreshInFlight = false;
    let storageReady = true;
    let toastTimeout;

    function ageFromDate(value) {
        if (!value) return "";
        const birthDate = new Date(value + "T00:00:00");
        if (Number.isNaN(birthDate.getTime())) return "";
        const today = new Date();
        let age = today.getFullYear() - birthDate.getFullYear();
        if (today.getMonth() < birthDate.getMonth() ||
            (today.getMonth() === birthDate.getMonth() && today.getDate() < birthDate.getDate())) {
            age -= 1;
        }
        return age >= 0 ? String(age) : "";
    }

    function showToast(message, isError) {
        const region = document.querySelector("[data-toast-region]");
        if (!region) return;
        window.clearTimeout(toastTimeout);
        region.replaceChildren();
        const toast = document.createElement("div");
        toast.className = "toast" + (isError ? " error" : "");
        toast.setAttribute("role", isError ? "alert" : "status");
        toast.textContent = message;
        region.appendChild(toast);
        toastTimeout = window.setTimeout(function () {
            toast.remove();
        }, 4800);
    }

    function readQueue() {
        const stored = window.localStorage.getItem(storageKey);
        if (stored === null) {
            return [
                { token: "Q-024", patientName: "Ravi", department: "General Medicine", service: "General Consultation", doctor: "Dr. Ananya Rao", date: new Date().toISOString().slice(0, 10), time: "09:00 AM", status: "Serving", patientId: "sample-serving", age: 28 },
                { token: "Q-025", patientName: "Rahul", department: "General Medicine", service: "General Consultation", doctor: "Dr. Kiran", date: new Date().toISOString().slice(0, 10), time: "09:30 AM", status: "Serving", patientId: "sample-rahul", age: 22 },
                { token: "Q-026", patientName: "Hari", department: "General Medicine", service: "General Consultation", doctor: "Dr. Kiran", date: new Date().toISOString().slice(0, 10), time: "10:00 AM", status: "Waiting", patientId: "sample-hari", age: 35 },
                { token: "Q-027", patientName: "Priya", department: "Dermatology", service: "Dermatology", doctor: "Dr. Kavya Iyer", date: new Date().toISOString().slice(0, 10), time: "10:30 AM", status: "Waiting", patientId: "sample-priya", age: 31 },
                { token: "Q-028", patientName: "Asha", department: "Pediatrics", service: "Pediatrics", doctor: "Dr. Neha Kapoor", date: new Date().toISOString().slice(0, 10), time: "11:00 AM", status: "Waiting", patientId: "sample-asha", age: 8 },
                { token: "Q-001", patientName: "Rohan", department: "General Medicine", service: "Fever", doctor: "Dr. Kiran", date: new Date().toISOString().slice(0, 10), time: "08:00 AM", status: "Completed", patientId: "sample-rohan", age: 34, completedAt: new Date().toISOString() },
                { token: "Q-002", patientName: "Meera", department: "General Medicine", service: "BP", doctor: "Dr. Kiran", date: new Date().toISOString().slice(0, 10), time: "08:30 AM", status: "Completed", patientId: "sample-meera", age: 48, completedAt: new Date().toISOString() }
            ];
        }
        const parsed = JSON.parse(stored);
        if (!Array.isArray(parsed) || parsed.some(function (item) {
            return !item || typeof item.token !== "string" || typeof item.status !== "string";
        })) {
            throw new Error("Saved queue data has an invalid format.");
        }
        return parsed;
    }

    function saveQueue() {
        if (!storageReady) return false;
        try {
            window.localStorage.setItem(storageKey, JSON.stringify(queue));
            return true;
        } catch (error) {
            storageReady = false;
            showToast("Your changes could not be saved in this browser. Check your storage settings and try again.", true);
            return false;
        }
    }

    function saveProfile() {
        if (!storageReady) return false;
        try {
            window.localStorage.setItem(profileKey, JSON.stringify(profile));
            return true;
        } catch (error) {
            storageReady = false;
            showToast("Your profile could not be saved in this browser. Check your storage settings and try again.", true);
            return false;
        }
    }

    function loadData() {
        try {
            queue = readQueue();
            if (window.localStorage.getItem(storageKey) === null) saveQueue();
            const storedProfile = window.localStorage.getItem(profileKey);
            if (storedProfile !== null) {
                const parsedProfile = JSON.parse(storedProfile);
                if (!parsedProfile || typeof parsedProfile.name !== "string") {
                    throw new Error("Saved profile data has an invalid format.");
                }
                profile = Object.assign({}, initialProfile, parsedProfile);
            }
        } catch (error) {
            storageReady = false;
            queue = [];
            showToast("Saved patient data could not be read. Your changes are disabled to protect your existing data.", true);
        }
    }

    function activeQueue() {
        return queue.filter(function (item) {
            return item.status === "Waiting" || item.status === "Serving";
        });
    }

    function activeAppointments() {
        return queue.filter(function (item) {
            return item.patientId === patientId && (item.status === "Waiting" || item.status === "Serving");
        });
    }

    function setText(selector, value) {
        document.querySelectorAll(selector).forEach(function (element) {
            element.textContent = value;
        });
    }

    function initials(name) {
        return name.trim().split(/\s+/).slice(0, 2).map(function (part) {
            return part.charAt(0);
        }).join("").toUpperCase() || "P";
    }

    function formatDate(value) {
        if (!value) return "—";
        const date = new Date(value + "T00:00:00");
        return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric" }).format(date);
    }

    function renderProfile() {
        setText("[data-profile-name]", profile.name);
        setText("[data-avatar-initials]", initials(profile.name));
        const detailContainer = document.querySelector("[data-profile-details]");
        if (!detailContainer) return;
        const detailRows = [
            { field: "full-name", label: "Full Name", value: profile.name || "Not provided", icon: "icon-user" },
            { field: "date-of-birth", label: "Date of Birth", value: body.dataset.patientDob ? formatDate(body.dataset.patientDob) : "Not provided", icon: "icon-calendar" },
            { field: "age", label: "Age", value: profile.age ? profile.age + " years" : "Not provided", icon: "icon-clock" },
            { field: "phone", label: "Phone Number", value: profile.phone || "Not provided", icon: "icon-phone" },
            { field: "patient-id", label: "Patient ID", value: patientId || "Not provided", icon: "icon-ticket" },
            { field: "gender", label: "Gender", value: profile.gender || "Not provided", icon: "icon-users" },
            { field: "guardian-name", label: "Guardian Name", value: body.dataset.patientGuardianName || "Not provided", icon: "icon-users" },
            { field: "guardian-phone", label: "Guardian Phone Number", value: body.dataset.patientGuardianPhone || "Not provided", icon: "icon-phone" }
        ];
        detailContainer.replaceChildren();
        detailRows.forEach(function (row) {
            const item = document.createElement("div");
            item.className = "profile-detail" + (row.field === "patient-id" ? " profile-detail-patient-id" : "");
            const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
            icon.setAttribute("class", "icon profile-detail-icon");
            icon.setAttribute("aria-hidden", "true");
            const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
            use.setAttribute("href", "#" + row.icon);
            icon.appendChild(use);
            const copy = document.createElement("div");
            copy.className = "profile-detail-copy";
            const label = document.createElement("span");
            label.className = "profile-detail-label";
            label.textContent = row.label;
            const value = document.createElement("strong");
            value.className = "profile-detail-value";
            value.textContent = row.value;
            copy.append(label, value);
            item.append(icon, copy);
            detailContainer.appendChild(item);
        });
    }

    function renderOverview() {
        const active = activeAppointments();
        const serving = activeQueue().find(function (item) {
            return item.status === "Serving";
        });
        const waitingCount = queue.filter(function (item) {
            return item.status === "Waiting";
        }).length;
        setText("[data-stat-appointments]", String(active.length));
        setText("[data-stat-waiting]", String(waitingCount));
        setText("[data-stat-serving]", serving ? "#" + String(Number(serving.token.split("-")[1])) : "—");
        setText("[data-serving-caption]", serving ? serving.service : "No token is being served");
        setText("[data-today]", new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" }).format(new Date()));
    }

    function statusClass(status) {
        if (status === "Serving") return "status-serving";
        if (status === "Completed") return "status-completed";
        return "status-waiting";
    }

    function liveQueueStatusClass(status) {
        if (status === "in_consultation") return "status-serving";
        if (status === "waiting") return "status-waiting";
        if (status === "completed") return "status-completed";
        if (status === "called") return "queue-status-called";
        return "queue-status-skipped";
    }

    function renderQueue() {
        const rows = document.querySelector("[data-queue-rows]");
        const empty = document.querySelector("[data-queue-empty]");
        const table = document.querySelector("[data-queue-table]");
        const loading = document.querySelector("[data-queue-loading]");
        const error = document.querySelector("[data-queue-error]");
        if (rows) rows.replaceChildren();

        if (liveQueueState === "loading") {
            setText("[data-queue-serving]", "—");
            setText("[data-queue-department]", "Loading queue");
            setText("[data-queue-waiting]", "—");
            setText("[data-queue-wait-time]", "—");
            setText("[data-queue-count]", "Loading…");
            table.hidden = true;
            empty.hidden = true;
            loading.hidden = false;
            error.hidden = true;
            return;
        }
        if (liveQueueState === "error" || !liveQueueSummary) {
            setText("[data-queue-serving]", "—");
            setText("[data-queue-department]", "Unavailable");
            setText("[data-queue-waiting]", "—");
            setText("[data-queue-wait-time]", "—");
            setText("[data-queue-count]", "Unavailable");
            table.hidden = true;
            empty.hidden = true;
            loading.hidden = true;
            error.hidden = false;
            return;
        }

        const summary = liveQueueSummary;
        const servingTokens = summary.currently_serving;
        const departments = summary.serving_departments;
        setText("[data-queue-serving]", servingTokens.length ? servingTokens.join(", ") : "—");
        setText(
            "[data-queue-department]",
            departments.length
                ? "Department: " + departments.join(", ")
                : "No token is being served"
        );
        setText("[data-queue-waiting]", String(summary.waiting_count));
        setText(
            "[data-queue-wait-time]",
            summary.estimated_wait_minutes === null
                ? "—"
                : summary.estimated_wait_minutes + " min"
        );
        setText(
            "[data-queue-wait-note]",
            summary.patients_ahead === null
                ? "Approximate estimate; actual waiting time may vary."
                : summary.patients_ahead + (summary.patients_ahead === 1 ? " patient ahead. " : " patients ahead. ") +
                    "Approximate estimate; actual waiting time may vary."
        );
        setText(
            "[data-queue-count]",
            summary.record_count + (summary.record_count === 1 ? " patient" : " patients")
        );
        table.hidden = liveQueueRecords.length === 0;
        empty.hidden = liveQueueRecords.length !== 0;
        loading.hidden = true;
        error.hidden = true;
        if (!rows) return;

        liveQueueRecords.forEach(function (item) {
            const row = document.createElement("tr");
            [item.token, item.patient_name || "Private", item.department].forEach(function (value, index) {
                const cell = document.createElement("td");
                cell.textContent = value;
                if (index === 1 && !item.patient_name) {
                    cell.setAttribute("aria-label", "Name hidden for privacy");
                }
                row.appendChild(cell);
            });
            const statusCell = document.createElement("td");
            const badge = document.createElement("span");
            badge.className = "status-badge " + liveQueueStatusClass(item.status_key);
            badge.textContent = item.status;
            statusCell.appendChild(badge);
            row.appendChild(statusCell);
            rows.appendChild(row);
        });
    }

    async function refreshLiveQueue() {
        if (liveQueueRefreshInFlight) return;
        liveQueueRefreshInFlight = true;
        try {
            const response = await fetch("/patient/api/live-queue", {
                credentials: "same-origin",
                cache: "no-store",
                headers: { Accept: "application/json" }
            });
            const payload = await response.json();
            if (!response.ok || !payload || payload.status !== "ok" ||
                !Array.isArray(payload.records) || !payload.summary) {
                throw new Error("The live queue response was invalid.");
            }
            const validRecords = payload.records.every(function (item) {
                return item && typeof item.token === "string" &&
                    (item.patient_name === null || typeof item.patient_name === "string") &&
                    typeof item.department === "string" &&
                    typeof item.status === "string" &&
                    typeof item.status_key === "string";
            });
            if (!validRecords ||
                !Array.isArray(payload.summary.currently_serving) ||
                !Array.isArray(payload.summary.serving_departments) ||
                typeof payload.summary.waiting_count !== "number" ||
                typeof payload.summary.record_count !== "number" ||
                !(payload.summary.patients_ahead === null ||
                    typeof payload.summary.patients_ahead === "number") ||
                !(payload.summary.estimated_wait_minutes === null ||
                    typeof payload.summary.estimated_wait_minutes === "number")) {
                throw new Error("The live queue response was invalid.");
            }
            liveQueueRecords = payload.records;
            liveQueueSummary = payload.summary;
            liveQueueState = "ready";
        } catch (error) {
            liveQueueRecords = [];
            liveQueueSummary = null;
            liveQueueState = "error";
        } finally {
            liveQueueRefreshInFlight = false;
            renderQueue();
        }
    }

    function elementWithText(tag, className, text) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        element.textContent = text;
        return element;
    }

    function renderToken() {
        const container = document.querySelector("[data-token-content]");
        if (!container) return;
        container.replaceChildren();
        const token = activeAppointments().sort(function (a, b) {
            return b.token.localeCompare(a.token);
        })[0];
        if (!token) {
            const empty = document.createElement("div");
            empty.className = "empty-state";
            empty.append(
                elementWithText("span", "empty-icon", "＋"),
                elementWithText("strong", "", "You don't have any active tokens."),
                elementWithText("p", "", "Book an appointment to receive your digital queue token.")
            );
            const button = elementWithText("button", "button button-primary", "Book a token");
            button.type = "button";
            button.dataset.nav = "book";
            empty.appendChild(button);
            container.appendChild(empty);
            return;
        }

        const card = document.createElement("article");
        card.className = "token-card";
        const top = document.createElement("div");
        top.className = "token-top";
        const title = document.createElement("div");
        title.append(elementWithText("h2", "", "Current token details"), elementWithText("p", "", "Your appointment is confirmed."));
        top.appendChild(title);
        const status = elementWithText("span", "status-badge " + statusClass(token.status), token.status);
        top.appendChild(status);
        const numberWrap = document.createElement("div");
        numberWrap.className = "token-number-wrap";
        const numberLabel = document.createElement("div");
        numberLabel.append(elementWithText("span", "token-number-label", "YOUR TOKEN NUMBER"), elementWithText("strong", "token-number", token.token));
        numberWrap.appendChild(numberLabel);
        numberWrap.appendChild(elementWithText("span", "summary-icon blue", "✓"));
        const detailGrid = document.createElement("div");
        detailGrid.className = "token-details";
        [
            ["Patient name", token.patientName],
            ["Department", token.department],
            ["Doctor", token.doctor],
            ["Appointment date", formatDate(token.date)],
            ["Appointment time", token.time],
            ["Service", token.service]
        ].forEach(function (entry) {
            const detail = document.createElement("div");
            detail.className = "detail-item";
            detail.append(elementWithText("span", "", entry[0]), elementWithText("strong", "", entry[1]));
            detailGrid.appendChild(detail);
        });
        const actions = document.createElement("div");
        actions.className = "token-actions";
        const cancel = elementWithText("button", "button button-danger", "Cancel token");
        cancel.type = "button";
        cancel.dataset.cancelToken = token.token;
        actions.appendChild(cancel);
        card.append(top, numberWrap, detailGrid, actions);
        container.appendChild(card);
    }

    function renderAll() {
        renderProfile();
        renderOverview();
        renderQueue();
        renderToken();
    }

    function navigateTo(page, updateHash) {
        const targetPage = document.querySelector('[data-page="' + page + '"]');
        if (!targetPage) return;
        document.querySelectorAll("[data-page]").forEach(function (section) {
            section.classList.toggle("is-visible", section === targetPage);
        });
        document.querySelectorAll(".nav-item[data-nav]").forEach(function (item) {
            item.classList.toggle("is-active", item.dataset.nav === page);
        });
        document.querySelector(".main-content").classList.toggle("queue-background-active", page === "queue");
        if (updateHash !== false && window.location.hash !== "#" + page) {
            window.history.pushState(null, "", "#" + page);
        }
        if (page === "queue") refreshLiveQueue();
        if (page === "token") renderToken();
        if (page === "queue") renderQueue();
        if (page === "profile") renderProfile();
    }

    function availableDates() {
        const dates = [];
        const date = new Date();
        date.setHours(12, 0, 0, 0);
        while (dates.length < 10) {
            date.setDate(date.getDate() + 1);
            if (date.getDay() !== 0) dates.push(date.toISOString().slice(0, 10));
        }
        return dates;
    }

    function setOptions(select, placeholder, options) {
        select.replaceChildren(new Option(placeholder, ""));
        options.forEach(function (option) {
            select.add(new Option(option.label || option, option.value || option));
        });
        select.disabled = options.length === 0;
    }

    function refreshDateOptions() {
        const department = document.querySelector("#department").value;
        const doctor = document.querySelector("#doctor").value;
        const dateSelect = document.querySelector("#appointment-date");
        const dates = department && doctor ? availableDates().filter(function (date) {
            return timeSlots.some(function (time) {
                return !queue.some(function (item) {
                    return item.status !== "Cancelled" && item.status !== "Completed" &&
                        item.doctor === doctor && item.date === date && item.time === time;
                });
            });
        }).map(function (date) {
            return { value: date, label: formatDate(date) };
        }) : [];
        setOptions(dateSelect, dates.length ? "Select a date" : "Select department and doctor first", dates);
        refreshTimeSlots();
    }

    function refreshTimeSlots() {
        const doctor = document.querySelector("#doctor").value;
        const date = document.querySelector("#appointment-date").value;
        const holder = document.querySelector("[data-time-slots]");
        const selectedTime = document.querySelector("[data-selected-time]");
        holder.replaceChildren();
        selectedTime.value = "";
        if (!doctor || !date) {
            holder.appendChild(elementWithText("span", "field-hint", "Choose a department, doctor and date first."));
            return;
        }
        const openSlots = timeSlots.filter(function (time) {
            return !queue.some(function (item) {
                return item.status !== "Cancelled" && item.status !== "Completed" &&
                    item.doctor === doctor && item.date === date && item.time === time;
            });
        });
        if (openSlots.length === 0) {
            holder.appendChild(elementWithText("span", "field-hint", "No appointments remain for this date. Please choose another."));
            return;
        }
        openSlots.forEach(function (time) {
            const button = elementWithText("button", "time-slot", time);
            button.type = "button";
            button.addEventListener("click", function () {
                holder.querySelectorAll(".time-slot").forEach(function (slot) { slot.classList.remove("is-selected"); });
                button.classList.add("is-selected");
                selectedTime.value = time;
            });
            holder.appendChild(button);
        });
    }

    function updateDepartmentOptions() {
        const department = document.querySelector("#department").value;
        const serviceSelect = document.querySelector("#service");
        const doctorSelect = document.querySelector("#doctor");
        const data = departmentData[department];
        setOptions(serviceSelect, data ? "Select a service" : "Select department first", data ? [data.service] : []);
        if (data) serviceSelect.value = data.service;
        setOptions(doctorSelect, data ? "Select a doctor" : "Select department first", data ? data.doctors : []);
        const dates = document.querySelector("#appointment-date");
        setOptions(dates, "Select department and doctor first", []);
        document.querySelector("[data-time-slots]").replaceChildren(elementWithText("span", "field-hint", "Choose a department, doctor and date first."));
        document.querySelector("[data-selected-time]").value = "";
        if (data) refreshDateOptions();
    }

    function nextToken() {
        const largest = queue.reduce(function (max, item) {
            const number = Number(item.token.replace(/^Q-/, ""));
            return Number.isFinite(number) ? Math.max(max, number) : max;
        }, 0);
        return "Q-" + String(largest + 1).padStart(3, "0");
    }

    function showFormError(message) {
        const alert = document.querySelector("[data-form-alert]");
        alert.textContent = message;
        alert.hidden = false;
    }

    function clearFormError() {
        const alert = document.querySelector("[data-form-alert]");
        alert.textContent = "";
        alert.hidden = true;
    }

    function showBookingConfirmation(token) {
        const confirmation = document.querySelector("[data-booking-confirmation]");
        confirmation.replaceChildren();
        const message = document.createElement("span");
        message.append("Your appointment is booked. Your digital token number is ");
        message.appendChild(elementWithText("strong", "", token));
        confirmation.appendChild(message);
        const link = elementWithText("button", "", "View token");
        link.type = "button";
        link.addEventListener("click", function () { navigateTo("token"); });
        confirmation.appendChild(link);
        confirmation.hidden = false;
    }

    function bookingSubmit(event) {
        event.preventDefault();
        clearFormError();
        const form = event.currentTarget;
        const nameInput = form.elements.patientName;
        const doctor = form.elements.doctor.value;
        const date = form.elements.date.value;
        const time = form.elements.time.value;
        if (!storageReady) {
            showFormError("Bookings are unavailable because saved browser data could not be accessed.");
            return;
        }
        if (!nameInput.value.trim()) {
            showFormError("Enter the patient's name to continue.");
            nameInput.focus();
            return;
        }
        if (!form.elements.department.value || !form.elements.service.value || !doctor || !date || !time) {
            showFormError("Select a department, service, doctor, date and available time slot.");
            return;
        }
        if (!availableDates().includes(date) || !timeSlots.includes(time)) {
            showFormError("Choose an available appointment date and time slot.");
            refreshDateOptions();
            return;
        }
        if (!form.checkValidity()) {
            form.reportValidity();
            return;
        }
        const slotTaken = queue.some(function (item) {
            return item.status !== "Cancelled" && item.status !== "Completed" &&
                item.doctor === doctor && item.date === date && item.time === time;
        });
        if (slotTaken) {
            showFormError("That appointment slot was just booked. Please choose another time.");
            refreshDateOptions();
            return;
        }
        const tokenNumber = nextToken();
        const record = {
            token: tokenNumber,
            patientId: patientId,
            patientName: nameInput.value.trim(),
            department: form.elements.department.value,
            service: form.elements.service.value,
            doctor: doctor,
            age: profile.age || "",
            date: date,
            time: time,
            status: "Waiting",
            createdAt: new Date().toISOString()
        };
        queue.push(record);
        if (!saveQueue()) {
            queue.pop();
            return;
        }
        profile.name = record.patientName;
        saveProfile();
        renderAll();
        showBookingConfirmation(tokenNumber);
        form.reset();
        nameInput.value = profile.name;
        updateDepartmentOptions();
        showToast("Your token " + tokenNumber + " has been booked successfully.");
    }

    function cancelToken(tokenNumber) {
        const record = queue.find(function (item) {
            return item.token === tokenNumber && item.patientId === patientId && (item.status === "Waiting" || item.status === "Serving");
        });
        if (!record) {
            showToast("This token is no longer active.", true);
            renderAll();
            return;
        }
        if (!window.confirm("Cancel token " + tokenNumber + "? This will release your appointment slot.")) return;
        const previousStatus = record.status;
        record.status = "Cancelled";
        if (!saveQueue()) {
            record.status = previousStatus;
            return;
        }
        renderAll();
        showToast("Token " + tokenNumber + " has been cancelled.");
        refreshDateOptions();
    }

    function openProfileDialog() {
        const dialog = document.querySelector("[data-profile-dialog]");
        const form = document.querySelector("[data-profile-form]");
        form.elements.name.value = profile.name;
        form.elements.phone.value = profile.phone;
        form.elements.age.value = profile.age;
        form.elements.gender.value = profile.gender;
        if (typeof dialog.showModal === "function") dialog.showModal();
        else showToast("Profile editing is not supported by this browser.", true);
    }

    function saveProfileForm(event) {
        event.preventDefault();
        const form = event.currentTarget;
        if (!form.reportValidity()) return;
        const previous = profile;
        profile = {
            name: form.elements.name.value.trim(),
            phone: form.elements.phone.value.trim(),
            age: form.elements.age.value,
            gender: form.elements.gender.value
        };
        if (!saveProfile()) {
            profile = previous;
            return;
        }
        renderProfile();
        document.querySelector("[data-profile-dialog]").close();
        showToast("Your profile has been updated on this device.");
    }

    loadData();
    renderAll();
    refreshLiveQueue();
    window.setInterval(refreshLiveQueue, 15000);
    const bookingName = document.querySelector("#booking-name");
    bookingName.value = profile.name;

    document.addEventListener("click", function (event) {
        const nav = event.target.closest("[data-nav]");
        if (nav) navigateTo(nav.dataset.nav);
        const serviceButton = event.target.closest("[data-book-service]");
        if (serviceButton) {
            const serviceName = serviceButton.dataset.bookService;
            const department = Object.keys(departmentData).find(function (key) {
                return departmentData[key].service === serviceName;
            });
            navigateTo("book");
            document.querySelector("#department").value = department || "";
            updateDepartmentOptions();
            document.querySelector("#service").value = serviceName;
            document.querySelector("#booking-name").focus();
        }
        const cancelButton = event.target.closest("[data-cancel-token]");
        if (cancelButton) cancelToken(cancelButton.dataset.cancelToken);
        if (event.target.closest("[data-edit-profile]")) openProfileDialog();
        if (event.target.closest("[data-close-dialog]")) document.querySelector("[data-profile-dialog]").close();
        if (event.target.closest(".notification-button")) showToast("You're all caught up. We'll let you know when your appointment changes.");
    });

    document.querySelector("#department").addEventListener("change", updateDepartmentOptions);
    document.querySelector("#doctor").addEventListener("change", refreshDateOptions);
    document.querySelector("#appointment-date").addEventListener("change", refreshTimeSlots);
    document.querySelector("[data-booking-form]").addEventListener("submit", bookingSubmit);
    document.querySelector("[data-profile-form]").addEventListener("submit", saveProfileForm);
    window.addEventListener("hashchange", function () {
        navigateTo(window.location.hash.slice(1) || "overview", false);
    });
    window.addEventListener("storage", function (event) {
        if (event.key === storageKey && event.newValue) {
            try {
                const updatedQueue = JSON.parse(event.newValue);
                if (!Array.isArray(updatedQueue)) throw new Error("Saved queue data has an invalid format.");
                queue = updatedQueue;
                renderAll();
                refreshDateOptions();
            } catch (error) {
                showToast("Queue updates from another tab could not be read.", true);
            }
        }
        if (event.key === profileKey && event.newValue) {
            try {
                const updatedProfile = JSON.parse(event.newValue);
                if (!updatedProfile || typeof updatedProfile.name !== "string") throw new Error("Saved profile data has an invalid format.");
                profile = Object.assign({}, initialProfile, updatedProfile);
                renderAll();
            } catch (error) {
                showToast("Profile updates from another tab could not be read.", true);
            }
        }
    });

    const initialPage = window.location.hash.slice(1);
    if (initialPage) navigateTo(initialPage, false);
});
