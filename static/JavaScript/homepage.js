(() => {
    const revealElements = document.querySelectorAll("[data-reveal]");

    if (
        !("IntersectionObserver" in window) ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
        return;
    }

    document.documentElement.classList.add("motion-ready");

    const observer = new IntersectionObserver(
        (entries, activeObserver) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    entry.target.classList.add("is-visible");
                    activeObserver.unobserve(entry.target);
                }
            });
        },
        { threshold: 0.12, rootMargin: "0px 0px -24px 0px" }
    );

    revealElements.forEach((element) => observer.observe(element));
})();
