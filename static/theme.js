(() => {
    const stylesheet = document.getElementById("dark-theme");
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const key = "patchproof-theme";
    let preference;
    try {
        preference = localStorage.getItem(key);
    } catch {}
    const selected = () => preference === "dark" || preference === "light";
    const isDark = () => selected() ? preference === "dark" : system.matches;
    const apply = () => {
        stylesheet.media = selected() ? (isDark() ? "all" : "not all") : system.media;
        const button = document.getElementById("theme-toggle");
        if (button) button.textContent = isDark() ? "Light mode" : "Dark mode";
    };
    apply();
    document.addEventListener("DOMContentLoaded", () => {
        const button = document.getElementById("theme-toggle");
        apply();
        button.hidden = false;
        button.addEventListener("click", () => {
            preference = isDark() ? "light" : "dark";
            try {
                localStorage.setItem(key, preference);
            } catch {}
            apply();
        });
    });
    system.addEventListener("change", apply);
})();
