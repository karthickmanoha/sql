document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-copy-target]").forEach((btn) => {
        btn.addEventListener("click", async () => {
            const selector = btn.getAttribute("data-copy-target");
            const input = document.querySelector(selector);
            if (!input) return;

            try {
                await navigator.clipboard.writeText(input.value);
            } catch {
                input.select();
                document.execCommand("copy");
            }

            const feedback = document.getElementById("copyFeedback");
            if (feedback) {
                feedback.classList.remove("d-none");
                setTimeout(() => feedback.classList.add("d-none"), 2200);
            }
        });
    });
});
