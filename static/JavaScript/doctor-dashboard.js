document.addEventListener("DOMContentLoaded", function () {
    const body = document.body;
    const doctorId = body.dataset.doctorId;
    const queueDoctorName = body.dataset.doctorDefaultName || "";
    const queueKey = "anukrama.queue.v1";
    const initialProfile = {
        doctor_id: doctorId || "",
        name: body.dataset.doctorDefaultName || "",
        qualification: body.dataset.doctorQualification || "",
        experience_years: body.dataset.doctorExperienceYears || "",
        department: body.dataset.doctorDepartment || "",
        contact_no: body.dataset.doctorContactNo || "",
        address: body.dataset.doctorAddress || ""
    };
    let profile = initialProfile;
    let queue = [];
    let storageReady = true;
    let toastTimeout;

    function localDate() {
        const date = new Date();
        const month = String(date.getMonth() + 1).padStart(2, "0");
        const day = String(date.getDate()).padStart(2, "0");
        return date.getFullYear() + "-" + month + "-" + day;
    }

    function starterQueue() {
        const today = new Date().toISOString().slice(0, 10);
        const now = new Date().toISOString();
        return [
            { token: "Q-024", patientName: "Ravi", department: "General Medicine", service: "General Consultation", doctor: "Dr. Ananya Rao", date: today, time: "09:00 AM", status: "Serving", patientId: "sample-serving", age: 28 },
            { token: "Q-025", patientName: "Rahul", department: "General Medicine", service: "General Consultation", doctor: "Dr. Kiran", date: today, time: "09:30 AM", status: "Serving", patientId: "sample-rahul", age: 22 },
            { token: "Q-026", patientName: "Hari", department: "General Medicine", service: "General Consultation", doctor: "Dr. Kiran", date: today, time: "10:00 AM", status: "Waiting", patientId: "sample-hari", age: 35 },
            { token: "Q-027", patientName: "Priya", department: "Dermatology", service: "Dermatology", doctor: "Dr. Kavya Iyer", date: today, time: "10:30 AM", status: "Waiting", patientId: "sample-priya", age: 31 },
            { token: "Q-028", patientName: "Asha", department: "Pediatrics", service: "Pediatrics", doctor: "Dr. Neha Kapoor", date: today, time: "11:00 AM", status: "Waiting", patientId: "sample-asha", age: 8 },
            { token: "Q-001", patientName: "Rohan", department: "General Medicine", service: "Fever", doctor: "Dr. Kiran", date: today, time: "08:00 AM", status: "Completed", patientId: "sample-rohan", age: 34, completedAt: now },
            { token: "Q-002", patientName: "Meera", department: "General Medicine", service: "BP", doctor: "Dr. Kiran", date: today, time: "08:30 AM", status: "Completed", patientId: "sample-meera", age: 48, completedAt: now }
        ];
    }

    function normalizeProfile(value) {
        if (!value || typeof value !== "object") {
            throw new Error("The server returned an invalid doctor profile.");
        }
        const fields = [
            "doctor_id",
            "name",
            "qualification",
            "experience_years",
            "department",
            "contact_no",
            "address"
        ];
        fields.forEach(function (field) {
            if (!Object.prototype.hasOwnProperty.call(value, field)) {
                throw new Error("The server returned an incomplete doctor profile.");
            }
            if (value[field] !== null && typeof value[field] !== "string" && typeof value[field] !== "number") {
                throw new Error("The server returned an invalid doctor profile.");
            }
        });
        if (String(value.doctor_id) !== String(doctorId)) {
            throw new Error("The server returned a profile for a different doctor.");
        }
        return {
            doctor_id: String(value.doctor_id),
            name: value.name === null ? "" : String(value.name),
            qualification: value.qualification === null ? "" : String(value.qualification),
            experience_years: value.experience_years == null ? "" : String(value.experience_years),
            department: value.department === null ? "" : String(value.department),
            contact_no: value.contact_no == null ? "" : String(value.contact_no),
            address: value.address === null ? "" : String(value.address)
        };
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

    function loadData() {
        try {
            const storedQueue = window.localStorage.getItem(queueKey);
            queue = storedQueue === null ? starterQueue() : JSON.parse(storedQueue);
            if (!Array.isArray(queue) || queue.some(function (item) {
                return !item || typeof item.token !== "string" || typeof item.status !== "string";
            })) {
                throw new Error("Saved queue data has an invalid format.");
            }
            if (storedQueue === null) window.localStorage.setItem(queueKey, JSON.stringify(queue));
        } catch (error) {
            storageReady = false;
            queue = [];
            showToast("Saved dashboard data could not be read. Queue actions are disabled to protect the existing data.", true);
        }
    }

    function saveQueue() {
        if (!storageReady) return false;
        try {
            window.localStorage.setItem(queueKey, JSON.stringify(queue));
            return true;
        } catch (error) {
            storageReady = false;
            showToast("The queue change could not be saved in this browser. Check storage settings and try again.", true);
            return false;
        }
    }

    function tokenOrder(first, second) {
        const firstNumber = Number(first.token.replace(/^Q-/, ""));
        const secondNumber = Number(second.token.replace(/^Q-/, ""));
        return firstNumber - secondNumber;
    }

    function timeOrder(value) {
        const match = /^(\d{1,2}):(\d{2})\s(AM|PM)$/i.exec(value || "");
        if (!match) return 0;
        let hour = Number(match[1]) % 12;
        if (match[3].toUpperCase() === "PM") hour += 12;
        return hour * 60 + Number(match[2]);
    }

    function orderedRecords(records) {
        return records.slice().sort(function (first, second) {
            return String(first.date || "").localeCompare(String(second.date || "")) ||
                timeOrder(first.time) - timeOrder(second.time) || tokenOrder(first, second);
        });
    }

    function doctorRecords() {
        return queue.filter(function (item) {
            return item.doctor === queueDoctorName;
        });
    }

    function activeRecords() {
        return orderedRecords(doctorRecords().filter(function (item) {
            return item.status === "Waiting" || item.status === "Serving";
        }));
    }

    function currentRecord() {
        return activeRecords().find(function (item) {
            return item.status === "Serving";
        }) || null;
    }

    function waitingRecords() {
        return activeRecords().filter(function (item) {
            return item.status === "Waiting";
        });
    }

    function initials(name) {
        return name.trim().split(/\s+/).slice(0, 2).map(function (part) {
            return part.charAt(0);
        }).join("").toUpperCase() || "DR";
    }

    function setText(selector, value) {
        document.querySelectorAll(selector).forEach(function (element) {
            element.textContent = value;
        });
    }

    function createTextElement(tag, className, text) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        element.textContent = text;
        return element;
    }

    function patientAge(record) {
        if (record.age !== undefined && record.age !== null && record.age !== "") return String(record.age);
        if (!record.patientId) return "Not provided";
        try {
            const stored = window.localStorage.getItem("anukrama.profile." + record.patientId);
            if (!stored) return "Not provided";
            const patientProfile = JSON.parse(stored);
            return patientProfile && patientProfile.age ? String(patientProfile.age) : "Not provided";
        } catch (error) {
            return "Not provided";
        }
    }

    function renderPatientCard(container, record, queuePosition, emptyMessage, isCurrent) {
        container.replaceChildren();
        if (!record) {
            container.classList.add("patient-card-empty");
            container.appendChild(createTextElement("p", "empty-patient-message", emptyMessage));
            return;
        }
        container.classList.remove("patient-card-empty");
        const heading = document.createElement("div");
        heading.className = "patient-heading";
        heading.appendChild(createTextElement("span", "patient-avatar", initials(record.patientName || "Patient")));
        const name = document.createElement("div");
        name.className = "patient-name";
        name.append(
            createTextElement("strong", "", record.patientName || "Patient"),
            createTextElement("span", "", (record.service || record.department || "Consultation") + " · " + (record.patientId && !record.patientId.startsWith("sample-") ? "Patient " + record.patientId : ""))
        );
        heading.appendChild(name);
        heading.appendChild(createTextElement("span", "token-number", record.token));
        const meta = document.createElement("div");
        meta.className = "patient-meta";
        [
            ["Age", patientAge(record) === "Not provided" ? "Not provided" : patientAge(record) + " years"],
            ["Queue position", isCurrent ? "Now serving" : String(queuePosition)],
            ["Appointment", (record.date ? formatDate(record.date) + " · " : "") + (record.time || "—")]
        ].forEach(function (entry) {
            const item = document.createElement("div");
            item.className = "patient-meta-item";
            item.append(createTextElement("span", "", entry[0]), createTextElement("strong", "", entry[1]));
            meta.appendChild(item);
        });
        container.append(heading, meta);
    }

    function formatDate(value) {
        if (!value) return "—";
        const date = new Date(value + "T00:00:00");
        return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short" }).format(date);
    }

    function renderQueue() {
        const records = doctorRecords();
        const current = currentRecord();
        const waiting = waitingRecords();
        const todayRecords = records.filter(function (item) {
            return item.date === localDate();
        });
        const todayCompleted = todayRecords.filter(function (item) {
            return item.status === "Completed";
        }).length;
        const todayWaiting = todayRecords.filter(function (item) {
            return item.status === "Waiting";
        }).length;
        const todayServing = todayRecords.filter(function (item) {
            return item.status === "Serving";
        }).length;
        setText("[data-total-today]", String(todayRecords.length));
        setText("[data-completed-today]", String(todayCompleted));
        setText("[data-waiting-count]", String(todayWaiting));
        setText("[data-serving-count]", String(todayServing));

        const currentContainer = document.querySelector("[data-current-patient]");
        const nextContainer = document.querySelector("[data-next-patient]");
        renderPatientCard(currentContainer, current, 0, "No patient is currently being served.", true);
        renderPatientCard(nextContainer, waiting[0] || null, current ? 2 : 1, "No patients waiting", false);
        const completeButton = document.querySelector("[data-complete-consultation]");
        const callButton = document.querySelector("[data-call-next]");
        completeButton.disabled = !current || !storageReady;
        callButton.disabled = waiting.length === 0 || !storageReady;
        setText("[data-complete-hint]", current ? "Mark this visit complete to advance the queue." : "There is no active consultation.");
        setText("[data-call-hint]", waiting.length === 0 ? "No patients waiting." : current ? "Complete the current consultation before calling another patient." : "The next patient will be moved to consultation.");
        document.querySelector("[data-current-status]").hidden = !current;
        document.querySelector("[data-next-status]").hidden = waiting.length === 0;
    }

    function statusClass(status) {
        if (status === "Serving") return "status-serving";
        if (status === "Completed") return "status-completed";
        if (status === "Cancelled") return "status-cancelled";
        return "status-waiting";
    }

    function renderHistory() {
        const search = document.querySelector("[data-history-search]").value.trim().toLowerCase();
        const statusFilter = document.querySelector("[data-history-filter]").value;
        const records = orderedRecords(doctorRecords().filter(function (item) {
            const matchesSearch = !search ||
                String(item.patientName || "").toLowerCase().includes(search) ||
                String(item.token || "").toLowerCase().includes(search);
            const matchesStatus = statusFilter === "all" || item.status === statusFilter;
            return matchesSearch && matchesStatus;
        })).reverse();
        const rows = document.querySelector("[data-history-rows]");
        rows.replaceChildren();
        records.forEach(function (item) {
            const row = document.createElement("tr");
            [item.token, item.patientName || "Patient", item.service || item.department || "Consultation"].forEach(function (value) {
                row.appendChild(createTextElement("td", "", value));
            });
            const statusCell = document.createElement("td");
            const badge = createTextElement("span", "table-status " + statusClass(item.status), item.status === "Serving" ? "Currently Serving" : item.status);
            statusCell.appendChild(badge);
            row.appendChild(statusCell);
            rows.appendChild(row);
        });
        setText("[data-history-count]", records.length + (records.length === 1 ? " record" : " records"));
        document.querySelector("[data-history-empty]").hidden = records.length > 0;
        document.querySelector("[data-history-table-wrap]").hidden = records.length === 0;
    }

    function renderProfile() {
        setText("[data-doctor-name]", profile.name.trim() || "Not provided");
        setText("[data-doctor-initials]", initials(profile.name.replace(/^Dr\.?\s*/i, "")));
        const details = document.querySelector("[data-profile-details]");
        details.replaceChildren();
        [
            ["Doctor name", profile.name],
            ["Doctor ID", doctorId],
            ["Qualification", profile.qualification],
            ["Experience", profile.experience_years],
            ["Department", profile.department],
            ["Contact number", profile.contact_no],
            ["Address", profile.address]
        ].forEach(function (entry) {
            const item = document.createElement("div");
            item.className = "detail-item";
            const value = entry[1];
            item.append(
                createTextElement("span", "", entry[0]),
                createTextElement(
                    "strong",
                    "",
                    value == null || String(value).trim() === "" ? "Not provided" : String(value)
                )
            );
            details.appendChild(item);
        });
    }

    function renderAll() {
        renderQueue();
        renderHistory();
        renderProfile();
    }

    function updateClock() {
        const label = new Intl.DateTimeFormat("en-IN", {
            weekday: "short",
            day: "numeric",
            month: "short",
            year: "numeric",
            hour: "numeric",
            minute: "2-digit"
        }).format(new Date());
        setText("[data-current-datetime]", label);
    }

    function navigateTo(page, updateHash) {
        const section = document.querySelector('[data-page="' + page + '"]');
        if (!section) return;
        document.querySelectorAll("[data-page]").forEach(function (item) {
            item.classList.toggle("is-visible", item === section);
        });
        document.querySelectorAll(".doctor-nav-item[data-nav]").forEach(function (item) {
            item.classList.toggle("is-active", item.dataset.nav === page);
        });
        if (updateHash !== false && window.location.hash !== "#" + page) {
            window.history.pushState(null, "", "#" + page);
        }
        if (page === "history") renderHistory();
        if (page === "profile") renderProfile();
    }

    function completeConsultation() {
        const current = currentRecord();
        if (!current) {
            showToast("There is no patient currently being served.", true);
            return;
        }
        const previousStatus = current.status;
        const next = waitingRecords()[0] || null;
        current.status = "Completed";
        current.completedAt = new Date().toISOString();
        if (next) next.status = "Serving";
        if (!saveQueue()) {
            current.status = previousStatus;
            delete current.completedAt;
            if (next) next.status = "Waiting";
            return;
        }
        renderAll();
        showToast(current.token + " consultation completed." + (next ? " " + next.patientName + " is now being served." : " No patients waiting."));
    }

    function callNextPatient() {
        if (currentRecord()) {
            showToast("Complete the current consultation before calling the next patient.", true);
            return;
        }
        const next = waitingRecords()[0];
        if (!next) {
            showToast("No patients waiting.");
            return;
        }
        next.status = "Serving";
        if (!saveQueue()) {
            next.status = "Waiting";
            return;
        }
        renderAll();
        showToast(next.patientName + " (" + next.token + ") is now being served.");
    }

    function openProfileEditor() {
        const form = document.querySelector("[data-profile-form]");
        form.elements.name.value = profile.name;
        form.elements.qualification.value = profile.qualification;
        form.elements.department.value = profile.department;
        form.elements.contact_no.value = profile.contact_no;
        form.elements.address.value = profile.address;
        form.hidden = false;
        document.querySelector("[data-edit-profile]").hidden = true;
        form.elements.name.focus();
    }

    function closeProfileEditor() {
        document.querySelector("[data-profile-form]").hidden = true;
        document.querySelector("[data-edit-profile]").hidden = false;
        renderProfile();
    }

    async function saveProfileChanges(event) {
        event.preventDefault();
        const form = event.currentTarget;
        if (!form.reportValidity()) return;
        const submitButton = form.querySelector('button[type="submit"]');
        submitButton.disabled = true;
        try {
            const response = await fetch(form.action, {
                method: "POST",
                body: new FormData(form),
                credentials: "same-origin",
                headers: { Accept: "application/json" }
            });
            const contentType = response.headers.get("content-type") || "";
            if (contentType.indexOf("application/json") === -1) {
                throw new Error("The server did not return the saved doctor profile.");
            }
            const result = await response.json();
            if (!response.ok) {
                throw new Error(result.error || "Doctor profile changes could not be saved.");
            }
            if (!result.profile || typeof result.profile !== "object") {
                throw new Error("The server did not return the saved doctor profile.");
            }
            profile = normalizeProfile(result.profile);
            closeProfileEditor();
            showToast("Your profile has been saved.");
        } catch (error) {
            showToast(
                error instanceof Error ? error.message : "Doctor profile changes could not be saved.",
                true
            );
        } finally {
            submitButton.disabled = false;
        }
    }

    loadData();
    renderAll();
    updateClock();
    window.setInterval(updateClock, 30000);

    document.addEventListener("click", function (event) {
        const nav = event.target.closest("[data-nav]");
        if (nav) navigateTo(nav.dataset.nav);
        if (event.target.closest("[data-complete-consultation]")) completeConsultation();
        if (event.target.closest("[data-call-next]")) callNextPatient();
        if (event.target.closest("[data-edit-profile]")) openProfileEditor();
        if (event.target.closest("[data-cancel-profile]")) closeProfileEditor();
    });
    document.querySelector("[data-history-search]").addEventListener("input", renderHistory);
    document.querySelector("[data-history-filter]").addEventListener("change", renderHistory);
    document.querySelector("[data-profile-form]").addEventListener("submit", saveProfileChanges);
    window.addEventListener("hashchange", function () {
        navigateTo(window.location.hash.slice(1) || "overview", false);
    });
    window.addEventListener("storage", function (event) {
        if (event.key === queueKey && event.newValue) {
            try {
                const updatedQueue = JSON.parse(event.newValue);
                if (!Array.isArray(updatedQueue) || updatedQueue.some(function (item) {
                    return !item || typeof item.token !== "string" || typeof item.status !== "string";
                })) {
                    throw new Error("Saved queue data has an invalid format.");
                }
                queue = updatedQueue;
                renderAll();
            } catch (error) {
                showToast("Queue updates from another tab could not be read.", true);
            }
        }
    });
    if (window.location.hash) navigateTo(window.location.hash.slice(1), false);
});
