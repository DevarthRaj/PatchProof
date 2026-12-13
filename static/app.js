const urlField = document.getElementById("url");
let startTime;
let startLabel;
urlField?.addEventListener("paste", () => {
    startTime = Date.now();
    startLabel = "Paste to report shown";
});
urlField?.form.addEventListener("submit", () => {
    sessionStorage.setItem("patchproof-timer", JSON.stringify({
        start: startTime || Date.now(), label: startLabel || "Submit to report shown"
    }));
});
const timer = document.getElementById("stopwatch");
if (timer) {
    const timing = JSON.parse(sessionStorage.getItem("patchproof-timer") || "null");
    if (timing) {
        const scanTimer = timer.closest("[data-scan-progress]");
        timer.hidden = false;
        const updateTimer = () => {
            const seconds = (Math.max(0, Date.now() - timing.start) / 1000).toFixed(1);
            timer.textContent = timing.label + " " + seconds + " seconds";
            if (scanTimer) timer.dataset.elapsedSeconds = seconds;
        };
        updateTimer();
        if (timer.hasAttribute("data-tickets-ready")) sessionStorage.removeItem("patchproof-timer");
        else setInterval(updateTimer, 1000);
    }
}
for (const button of document.querySelectorAll("[data-sample]")) {
    button.hidden = false;
    button.addEventListener("click", () => {
        urlField.value = button.dataset.sample;
        startTime = Date.now();
        startLabel = "Demo click to report shown";
        urlField.form.requestSubmit();
    });
}

const status = document.querySelector("[data-poll]");
const scanProgress = document.querySelector("[data-scan-progress]");
const scanSteps = Array.from(scanProgress?.querySelectorAll("[data-step]") || []);

function presentStatus(message) {
    if (status.textContent !== message) status.textContent = message;
    if (scanProgress && scanSteps.some(step => step.dataset.step === message)) {
        scanProgress.dataset.phase = message;
        for (const step of scanSteps) {
            if (step.dataset.step === message) step.setAttribute("aria-current", "step");
            else step.removeAttribute("aria-current");
        }
    }
}

if (status) {
    async function poll() {
        try {
            const response = await fetch(status.dataset.poll, { cache: "no-store" });
            if (!response.ok) throw new Error("Status request failed");
            const result = await response.json();
            if (!scanProgress || result.message !== "Complete") presentStatus(result.message);
            if (result.done) {
                if (result.next_url) window.location.replace(result.next_url);
                else window.location.reload();
                return;
            }
        } catch {
            const message = "Waiting for the server to respond.";
            if (status.textContent !== message) status.textContent = message;
        }
        window.setTimeout(poll, 1000);
    }
    window.setTimeout(poll, 1000);
}

for (const button of document.querySelectorAll("[data-copy]")) {
    button.addEventListener("click", async () => {
        const feedback = button.parentElement.querySelector(".copy-status");
        try {
            await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
            feedback.textContent = "Copied to clipboard.";
        } catch {
            feedback.textContent = "Select the text and copy it with your keyboard.";
        }
    });
}

for (const section of document.querySelectorAll("[data-report-list]")) {
    const noun = section.dataset.reportList;
    const search = section.querySelector("input[type=search]");
    const toggle = section.querySelector("[data-report-list-toggle]");
    const count = section.querySelector("[data-report-list-count]");
    const empty = section.querySelector("[data-linked-pages-empty]");
    const rows = [...document.getElementById(toggle.getAttribute("aria-controls")).children];
    let expanded = false;

    function filterPages() {
        const query = search?.value.trim().toLowerCase();
        let visible = 0;
        for (const [index, row] of rows.entries()) {
            row.hidden = query ? !row.querySelector(".linked-page-identity").textContent.toLowerCase().includes(query)
                : !expanded && index >= 6;
            if (!row.hidden) visible++;
        }
        count.textContent = visible === rows.length ? `${rows.length} ${noun}` : `${visible} of ${rows.length} ${noun}`;
        if (empty) empty.hidden = visible !== 0;
        toggle.hidden = Boolean(query);
        toggle.setAttribute("aria-expanded", String(expanded));
        toggle.textContent = expanded ? `Show fewer ${noun}` : `Show all ${rows.length} ${noun}`;
    }

    if (search) {
        section.querySelector("[data-linked-pages-search]").hidden = false;
        search.addEventListener("input", filterPages);
    }
    toggle.addEventListener("click", () => {
        expanded = !expanded;
        filterPages();
    });
    filterPages();
}


