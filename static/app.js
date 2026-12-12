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
        timer.hidden = false;
        const updateTimer = () => {
            const seconds = Math.max(0, Date.now() - timing.start) / 1000;
            timer.textContent = timing.label + " " + seconds.toFixed(1) + " seconds";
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
if (status) {
    async function poll() {
        try {
            const response = await fetch(status.dataset.poll, { cache: "no-store" });
            if (!response.ok) throw new Error("Status request failed");
            const result = await response.json();
            if (status.textContent !== result.message) status.textContent = result.message;
            for (const step of document.querySelectorAll("[data-step]")) {
                if (step.dataset.step === result.message) step.setAttribute("aria-current", "step");
                else step.removeAttribute("aria-current");
            }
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

const draftButton = document.getElementById("show-draft");
draftButton?.addEventListener("click", () => {
    const draft = document.getElementById("email-draft");
    draft.hidden = !draft.hidden;
    draftButton.setAttribute("aria-expanded", String(!draft.hidden));
});
