/* ANUKRAMA Admin Panel Shared Interactions */
document.addEventListener("DOMContentLoaded", function () {
    const body = document.body;
    const collapseBtn = document.querySelector("[data-sidebar-collapse]");
    const mobileMenuBtn = document.querySelector("[data-mobile-menu]");
    const backdrop = document.querySelector("[data-sidebar-backdrop]");
    const collapseKey = "anukrama.admin.sidebarCollapsed";

    // Restore collapsed sidebar preference on desktop
    try {
        if (window.innerWidth > 900 && window.localStorage.getItem(collapseKey) === "1") {
            body.classList.add("sidebar-collapsed");
        }
    } catch (e) { /* ignore storage errors */ }

    if (collapseBtn) {
        collapseBtn.addEventListener("click", function () {
            const collapsed = body.classList.toggle("sidebar-collapsed");
            collapseBtn.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
            collapseBtn.setAttribute("title", collapsed ? "Expand sidebar" : "Collapse sidebar");
            try { window.localStorage.setItem(collapseKey, collapsed ? "1" : "0"); } catch (e) {}
        });
    }

    function closeMobileSidebar() {
        body.classList.remove("sidebar-mobile-open");
    }
    if (mobileMenuBtn) {
        mobileMenuBtn.addEventListener("click", function () {
            body.classList.toggle("sidebar-mobile-open");
        });
    }
    if (backdrop) {
        backdrop.addEventListener("click", closeMobileSidebar);
    }

    // Toast helper
    window.anukramaToast = function (message, variant) {
        const region = document.querySelector("[data-toast-region]");
        if (!region) return;
        const el = document.createElement("div");
        el.className = "toast" + (variant ? " is-" + variant : "");
        el.setAttribute("role", variant === "error" ? "alert" : "status");
        el.textContent = message;
        region.appendChild(el);
        window.setTimeout(function () { el.remove(); }, 4200);
    };

    // Dropdown toggles (notifications & profile)
    function closeAllDropdowns(exceptName) {
        document.querySelectorAll("[data-dropdown-panel]").forEach(function (panel) {
            if (panel.dataset.dropdownPanel !== exceptName) {
                panel.hidden = true;
            }
        });
        document.querySelectorAll("[data-dropdown-toggle]").forEach(function (btn) {
            if (btn.dataset.dropdownToggle !== exceptName) {
                btn.setAttribute("aria-expanded", "false");
            }
        });
    }

    document.querySelectorAll("[data-dropdown-toggle]").forEach(function (btn) {
        btn.addEventListener("click", function (event) {
            event.stopPropagation();
            const name = btn.dataset.dropdownToggle;
            const panel = document.querySelector('[data-dropdown-panel="' + name + '"]');
            if (!panel) return;
            const willOpen = panel.hidden;
            closeAllDropdowns(name);
            panel.hidden = !willOpen;
            btn.setAttribute("aria-expanded", String(willOpen));
            if (willOpen && name === "notifications") {
                loadNotifications();
            }
        });
    });

    document.addEventListener("click", function (event) {
        if (!event.target.closest("[data-dropdown]")) {
            closeAllDropdowns(null);
        }
    });

    // Alert dismiss
    document.querySelectorAll("[data-dismiss-alert]").forEach(function (btn) {
        btn.addEventListener("click", function () {
            const alert = btn.closest(".alert");
            if (alert) alert.remove();
        });
    });

    // Modal helpers
    function openModal(id) {
        const dialog = document.getElementById(id);
        if (dialog && typeof dialog.showModal === "function") {
            closeAllDropdowns(null);
            dialog.showModal();
        }
    }
    function closeModal(id) {
        const dialog = document.getElementById(id);
        if (dialog && dialog.open) dialog.close();
    }
    window.anukramaOpenModal = openModal;
    window.anukramaCloseModal = closeModal;

    document.addEventListener("click", function (event) {
        const openTrigger = event.target.closest("[data-open-modal]");
        if (openTrigger) {
            openModal(openTrigger.dataset.openModal);
            return;
        }
        const closeTrigger = event.target.closest("[data-close-modal]");
        if (closeTrigger) {
            closeModal(closeTrigger.dataset.closeModal);
            return;
        }
        if (event.target.closest("[data-open-logout]")) {
            openModal("logout-modal");
            return;
        }
        const confirmTrigger = event.target.closest("[data-confirm-action]");
        if (confirmTrigger) {
            const form = document.querySelector("[data-confirm-form]");
            const title = document.querySelector("[data-confirm-title]");
            const msg = document.querySelector("[data-confirm-message]");
            const submitBtn = document.querySelector("[data-confirm-submit]");
            if (form) form.action = confirmTrigger.dataset.confirmAction;
            if (title) title.textContent = confirmTrigger.dataset.confirmTitle || "Confirm Action";
            if (msg) msg.textContent = confirmTrigger.dataset.confirmMessage || "Are you sure you want to continue?";
            if (submitBtn) submitBtn.textContent = confirmTrigger.dataset.confirmLabel || "Confirm";
            openModal("confirm-modal");
        }
    });

    document.querySelectorAll("dialog.admin-modal").forEach(function (dialog) {
        dialog.addEventListener("click", function (event) {
            if (event.target === dialog) dialog.close();
        });
    });

    // Escape key closes dropdowns
    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
            closeAllDropdowns(null);
            closeMobileSidebar();
        }
    });

    // Instant client-side search filter for tables marked with [data-table-search]
    document.querySelectorAll("[data-table-search]").forEach(function (input) {
        const targetSelector = input.dataset.tableSearch;
        input.addEventListener("input", function () {
            const q = input.value.trim().toLowerCase();
            const tbody = document.querySelector(targetSelector);
            if (!tbody) return;
            tbody.querySelectorAll("tr[data-search-row]").forEach(function (row) {
                const hay = (row.textContent || "").toLowerCase();
                row.style.display = !q || hay.includes(q) ? "" : "none";
            });
        });
    });

    // Notifications loader
    async function loadNotifications() {
        const list = document.querySelector("[data-notif-list]");
        const badge = document.querySelector("[data-notif-badge]");
        if (!window.ANUKRAMA_NOTIF_URL || !list) return;
        try {
            const res = await fetch(window.ANUKRAMA_NOTIF_URL, {
                credentials: "same-origin",
                cache: "no-store",
                headers: { Accept: "application/json" }
            });
            if (!res.ok) throw new Error("Failed");
            const data = await res.json();
            if (badge) {
                const count = Number(data.unread_count || 0);
                badge.textContent = count > 99 ? "99+" : String(count);
                badge.hidden = count <= 0;
            }
            list.replaceChildren();
            const items = Array.isArray(data.items) ? data.items : [];
            if (!items.length) {
                const empty = document.createElement("p");
                empty.className = "notif-empty";
                empty.textContent = data.message || "No recent notifications.";
                list.appendChild(empty);
                return;
            }
            items.slice(0, 8).forEach(function (item) {
                const el = document.createElement("div");
                el.className = "notif-item" + (item.is_read ? "" : " is-unread");
                const title = document.createElement("strong");
                title.textContent = item.title || item.type || "System event";
                const text = document.createElement("p");
                text.textContent = item.message || "";
                const time = document.createElement("small");
                time.textContent = item.timestamp || "";
                el.append(title, text, time);
                list.appendChild(el);
            });
        } catch (e) {
            list.replaceChildren();
            const err = document.createElement("p");
            err.className = "notif-empty";
            err.textContent = "Notifications are currently unavailable.";
            list.appendChild(err);
        }
    }

    const markAllBtn = document.querySelector("[data-mark-all-read]");
    if (markAllBtn && window.ANUKRAMA_NOTIF_READ_URL) {
        markAllBtn.addEventListener("click", async function () {
            try {
                const res = await fetch(window.ANUKRAMA_NOTIF_READ_URL, {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRF-Token": window.ANUKRAMA_CSRF || ""
                    },
                    body: JSON.stringify({ mark_all: true })
                });
                if (!res.ok) throw new Error("Request failed");
                window.anukramaToast("All notifications marked as read.", "success");
                loadNotifications();
            } catch (e) {
                window.anukramaToast("Could not update notification status.", "error");
            }
        });
    }

    // Initial badge check
    if (window.ANUKRAMA_NOTIF_URL) {
        loadNotifications();
    }
});
