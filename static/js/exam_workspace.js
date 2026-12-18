document.addEventListener("DOMContentLoaded", () => {
    const getCsrfToken = () => {
        const input = document.querySelector("[name=csrfmiddlewaretoken]");
        if (input) return input.value;
        const match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : "";
    };

    // 1. Initialize CodeMirror PostgreSQL SQL editor
    const editorEl = document.getElementById("participantSqlEditor");
    let cm = null;
    const draftKey = editorEl
        ? `sql_arena_draft_${editorEl.dataset.attemptUid}_${editorEl.dataset.questionId}`
        : null;

    if (editorEl) {
        const savedDraft = draftKey ? sessionStorage.getItem(draftKey) : null;
        if (!editorEl.value.trim() && savedDraft) {
            editorEl.value = savedDraft;
        }

        if (window.CodeMirror) {
            cm = window.CodeMirror.fromTextArea(editorEl, {
                mode: "text/x-pgsql",
                theme: "dracula",
                lineNumbers: true,
                indentWithTabs: false,
                tabSize: 2,
                lineWrapping: true,
                autofocus: true,
            });
            cm.setSize(null, "280px");
            cm.setOption("extraKeys", {
                "Ctrl-Enter": () => {
                    if (executeBtn && !executeBtn.disabled) executeBtn.click();
                },
                "Cmd-Enter": () => {
                    if (executeBtn && !executeBtn.disabled) executeBtn.click();
                },
                "Ctrl-Shift-Enter": () => {
                    if (submitBtn && !submitBtn.disabled) submitBtn.click();
                },
            });
            cm.on("change", () => {
                if (draftKey) {
                    sessionStorage.setItem(draftKey, cm.getValue());
                }
            });
        } else {
            editorEl.addEventListener("input", () => {
                if (draftKey) {
                    sessionStorage.setItem(draftKey, editorEl.value);
                }
            });
        }
    }

    const getCurrentSql = () => (cm ? cm.getValue() : editorEl ? editorEl.value : "");

    // 2. Server-synced countdown timer with auto-submission on expiration
    const timerBadge = document.getElementById("examTimerBadge");
    const timerDisplay = document.getElementById("examTimerDisplay");
    const finishForm = document.getElementById("finishExamForm");
    const autoSubmitInput = document.getElementById("autoSubmitInput");
    let remainingSeconds = timerBadge ? parseInt(timerBadge.dataset.remainingSeconds, 10) : 0;
    let timerInterval = null;
    let isFinishing = false;

    const formatSeconds = (totalSec) => {
        const sec = Math.max(0, totalSec);
        const hrs = Math.floor(sec / 3600);
        const mins = Math.floor((sec % 3600) / 60);
        const rem = sec % 60;
        const pad = (n) => String(n).padStart(2, "0");
        return hrs > 0 ? `${pad(hrs)}:${pad(mins)}:${pad(rem)}` : `${pad(mins)}:${pad(rem)}`;
    };

    const submitFinishForm = (autoSubmit) => {
        if (isFinishing || !finishForm) return;
        isFinishing = true;
        if (timerInterval) clearInterval(timerInterval);
        if (autoSubmitInput) autoSubmitInput.value = autoSubmit ? "1" : "0";
        finishForm.submit();
    };

    const updateTimerUI = () => {
        if (!timerDisplay || !timerBadge) return;
        timerDisplay.textContent = formatSeconds(remainingSeconds);
        timerBadge.classList.remove("bg-secondary", "bg-warning", "text-dark", "bg-danger");
        if (remainingSeconds <= 60) {
            timerBadge.classList.add("bg-danger");
        } else if (remainingSeconds <= 300) {
            timerBadge.classList.add("bg-warning", "text-dark");
        } else {
            timerBadge.classList.add("bg-secondary");
        }
    };

    if (timerBadge && timerDisplay) {
        updateTimerUI();
        if (remainingSeconds <= 0) {
            submitFinishForm(true);
        } else {
            timerInterval = setInterval(() => {
                remainingSeconds -= 1;
                updateTimerUI();
                if (remainingSeconds <= 0) {
                    submitFinishForm(true);
                }
            }, 1000);
        }
    }

    const confirmFinishBtn = document.getElementById("confirmFinishBtn");
    if (confirmFinishBtn) {
        confirmFinishBtn.addEventListener("click", () => submitFinishForm(false));
    }

    // 3. Execute Query & Submit Answer Fetch Handlers
    const executeBtn = document.getElementById("executeQueryBtn");
    const submitBtn = document.getElementById("submitAnswerBtn");
    const outputMetaText = document.getElementById("outputMetaText");
    const submitNoticeBox = document.getElementById("submitNoticeBox");
    const sqlErrorBox = document.getElementById("sqlErrorBox");
    const sqlOutputPlaceholder = document.getElementById("sqlOutputPlaceholder");
    const sqlResultTableWrap = document.getElementById("sqlResultTableWrap");
    const sqlResultTable = document.getElementById("sqlResultTable");
    const answerSavedBadge = document.getElementById("answerSavedBadge");

    const setButtonsDisabled = (disabled) => {
        if (executeBtn) executeBtn.disabled = disabled;
        if (submitBtn) submitBtn.disabled = disabled;
    };

    const renderExecutionResponse = (data, isSubmit) => {
        if (typeof data.remaining_seconds === "number") {
            remainingSeconds = data.remaining_seconds;
            updateTimerUI();
        }

        if (data.expired && data.redirect_url) {
            window.location.href = data.redirect_url;
            return;
        }

        sqlErrorBox.classList.add("d-none");
        submitNoticeBox.classList.add("d-none");
        sqlResultTableWrap.classList.add("d-none");
        if (sqlOutputPlaceholder) sqlOutputPlaceholder.classList.add("d-none");

        if (isSubmit && data.saved) {
            submitNoticeBox.textContent = "Answer submitted and saved successfully.";
            submitNoticeBox.classList.remove("d-none");
            if (answerSavedBadge) {
                answerSavedBadge.className = "badge bg-success-subtle text-success border border-success-subtle";
                answerSavedBadge.textContent = "Answer Saved";
            }
            if (draftKey) sessionStorage.removeItem(draftKey);
        }

        if (!data.success) {
            sqlErrorBox.textContent = data.error || "SQL execution failed.";
            sqlErrorBox.classList.remove("d-none");
            outputMetaText.textContent = isSubmit
                ? `Answer saved with SQL error (${data.execution_time_ms || 0} ms).`
                : `Execution failed (${data.execution_time_ms || 0} ms).`;
            return;
        }

        const thead = sqlResultTable.querySelector("thead");
        const tbody = sqlResultTable.querySelector("tbody");
        thead.innerHTML = "";
        tbody.innerHTML = "";

        const headRow = document.createElement("tr");
        (data.columns || []).forEach((col) => {
            const th = document.createElement("th");
            th.textContent = col;
            headRow.appendChild(th);
        });
        thead.appendChild(headRow);

        (data.rows || []).forEach((row) => {
            const tr = document.createElement("tr");
            row.forEach((cell) => {
                const td = document.createElement("td");
                if (cell === null) {
                    td.innerHTML = '<span class="text-muted fst-italic">NULL</span>';
                } else {
                    td.textContent = String(cell);
                }
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });

        sqlResultTableWrap.classList.remove("d-none");
        const truncNote = data.truncated ? " (row limit reached)" : "";
        outputMetaText.textContent = `${data.row_count} row(s) returned in ${data.execution_time_ms} ms${truncNote}`;
    };

    const callSqlEndpoint = async (url, isSubmit) => {
        const sql = getCurrentSql();
        setButtonsDisabled(true);
        outputMetaText.textContent = isSubmit
            ? "Submitting and evaluating query..."
            : "Executing query...";

        try {
            const resp = await fetch(url, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken(),
                },
                body: JSON.stringify({ sql }),
            });
            const data = await resp.json();
            renderExecutionResponse(data, isSubmit);
        } catch {
            sqlErrorBox.textContent = "Network error communicating with the server.";
            sqlErrorBox.classList.remove("d-none");
            outputMetaText.textContent = "Request failed.";
        } finally {
            setButtonsDisabled(false);
        }
    };

    if (executeBtn) {
        executeBtn.addEventListener("click", () =>
            callSqlEndpoint(executeBtn.dataset.executeUrl, false)
        );
    }
    if (submitBtn) {
        submitBtn.addEventListener("click", () =>
            callSqlEndpoint(submitBtn.dataset.submitUrl, true)
        );
    }
});
