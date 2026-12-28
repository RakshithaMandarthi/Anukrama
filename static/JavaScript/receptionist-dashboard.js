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
});
