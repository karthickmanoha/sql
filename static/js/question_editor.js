document.addEventListener("DOMContentLoaded", () => {
    const getCsrfToken = () => {
        const input = document.querySelector("[name=csrfmiddlewaretoken]");
        if (input) return input.value;
        const match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : "";
    };

    // 1. Initialize CodeMirror PostgreSQL editors on SQL textareas
    const editors = new Map();
    const initCodeMirror = (textarea) => {
        if (!window.CodeMirror || editors.has(textarea)) return null;
        const cm = window.CodeMirror.fromTextArea(textarea, {
            mode: "text/x-pgsql",
            theme: "eclipse",
            lineNumbers: true,
            indentWithTabs: false,
            tabSize: 2,
            lineWrapping: true,
        });
        cm.setSize(null, "180px");
        editors.set(textarea, cm);
        return cm;
    };

    document.querySelectorAll(".sql-editor-textarea").forEach((el) => {
        initCodeMirror(el);
    });

    const form = document.getElementById("questionForm");
    if (form) {
        form.addEventListener("submit", () => {
            editors.forEach((cm) => cm.save());
        });
    }

    // 2. Dynamic Dataset Formset Addition
    const addDatasetBtn = document.getElementById("addDatasetBtn");
    const datasetContainer = document.getElementById("datasetFormsContainer");
    const emptyTemplate = document.getElementById("emptyDatasetTemplate");
    const totalFormsInput = document.getElementById("id_datasets-TOTAL_FORMS");

    if (addDatasetBtn && datasetContainer && emptyTemplate && totalFormsInput) {
        addDatasetBtn.addEventListener("click", () => {
            const index = parseInt(totalFormsInput.value, 10);
            const html = emptyTemplate.innerHTML
                .replaceAll("__prefix__", String(index))
                .replaceAll("__NUM__", String(index + 1));

            const wrapper = document.createElement("div");
            wrapper.innerHTML = html.trim();
            const card = wrapper.firstElementChild;
            const orderInput = card.querySelector('input[name$="-display_order"]');
            if (orderInput && !orderInput.value) {
                orderInput.value = String(index + 1);
            }

            datasetContainer.appendChild(card);
            totalFormsInput.value = String(index + 1);

            card.querySelectorAll(".sql-editor-textarea").forEach((ta) => {
                initCodeMirror(ta);
            });
        });
    }

    // 3. Drag-and-drop question reordering on Examination Detail page
    const questionTable = document.getElementById("questionListTable");
    const sortableBody = document.getElementById("questionSortableBody");
    if (questionTable && sortableBody) {
        let draggedRow = null;
        const reorderUrl = questionTable.dataset.reorderUrl;

        sortableBody.querySelectorAll("tr[data-question-id]").forEach((row) => {
            row.addEventListener("dragstart", () => {
                draggedRow = row;
                row.classList.add("table-active");
            });

            row.addEventListener("dragend", async () => {
                row.classList.remove("table-active");
                draggedRow = null;

                const orderedIds = Array.from(
                    sortableBody.querySelectorAll("tr[data-question-id]")
                ).map((r) => parseInt(r.dataset.questionId, 10));

                const resp = await fetch(reorderUrl, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": getCsrfToken(),
                    },
                    body: JSON.stringify({ ordered_ids: orderedIds }),
                });

                if (resp.ok) {
                    sortableBody
                        .querySelectorAll("tr[data-question-id]")
                        .forEach((r, idx) => {
                            const badge = r.querySelector("td .badge");
                            if (badge) badge.textContent = `#${idx + 1}`;
                        });
                }
            });

            row.addEventListener("dragover", (event) => {
                event.preventDefault();
                if (!draggedRow || draggedRow === row) return;
                const rect = row.getBoundingClientRect();
                const after = event.clientY - rect.top > rect.height / 2;
                if (after) {
                    row.after(draggedRow);
                } else {
                    row.before(draggedRow);
                }
            });
        });
    }

    // 4. Question Preview Test Runner & Save Expected Output
    const runBtn = document.getElementById("runPreviewQueryBtn");
    const sqlTextarea = document.getElementById("previewSqlInput");
    const errorBox = document.getElementById("previewErrorBox");
    const resultWrapper = document.getElementById("previewResultWrapper");
    const resultTable = document.getElementById("previewResultTable");
    const metaStatus = document.getElementById("previewMetaStatus");
    const saveExpectedBtn = document.getElementById("saveAsExpectedBtn");
    const savedExpectedPre = document.getElementById("savedExpectedOutputPre");
    const expectedOutputBadge = document.getElementById("expectedOutputBadge");

    let lastResultPayload = null;

    if (runBtn && sqlTextarea) {
        runBtn.addEventListener("click", async () => {
            const cm = editors.get(sqlTextarea);
            const sql = cm ? cm.getValue() : sqlTextarea.value;

            errorBox.classList.add("d-none");
            resultWrapper.classList.add("d-none");
            saveExpectedBtn.classList.add("d-none");
            metaStatus.textContent = "Executing query in isolated sandbox...";
            runBtn.disabled = true;

            try {
                const resp = await fetch(runBtn.dataset.testUrl, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": getCsrfToken(),
                    },
                    body: JSON.stringify({ sql }),
                });
                const data = await resp.json();

                if (!resp.ok || !data.success) {
                    errorBox.textContent = data.error || "Query execution failed.";
                    errorBox.classList.remove("d-none");
                    metaStatus.textContent = "Execution failed.";
                    return;
                }

                lastResultPayload = { columns: data.columns, rows: data.rows };
                const thead = resultTable.querySelector("thead");
                const tbody = resultTable.querySelector("tbody");
                thead.innerHTML = "";
                tbody.innerHTML = "";

                const headRow = document.createElement("tr");
                data.columns.forEach((col) => {
                    const th = document.createElement("th");
                    th.textContent = col;
                    headRow.appendChild(th);
                });
                thead.appendChild(headRow);

                data.rows.forEach((row) => {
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

                resultWrapper.classList.remove("d-none");
                saveExpectedBtn.classList.remove("d-none");
                metaStatus.textContent = `${data.row_count} row(s) returned in ${data.execution_time_ms} ms${data.truncated ? " (truncated)" : ""}.`;
            } catch {
                errorBox.textContent = "Network error while executing test query.";
                errorBox.classList.remove("d-none");
                metaStatus.textContent = "Execution error.";
            } finally {
                runBtn.disabled = false;
            }
        });
    }

    if (saveExpectedBtn && runBtn) {
        saveExpectedBtn.addEventListener("click", async () => {
            if (!lastResultPayload) return;
            saveExpectedBtn.disabled = true;

            try {
                const resp = await fetch(runBtn.dataset.saveExpectedUrl, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": getCsrfToken(),
                    },
                    body: JSON.stringify(lastResultPayload),
                });
                const data = await resp.json();
                if (resp.ok && data.ok) {
                    if (savedExpectedPre) {
                        savedExpectedPre.textContent = JSON.stringify(
                            data.expected_output,
                            null,
                            2
                        );
                    }
                    if (expectedOutputBadge) {
                        expectedOutputBadge.className = "badge bg-success-subtle text-success";
                        expectedOutputBadge.textContent = `${data.row_count} row${data.row_count === 1 ? "" : "s"}`;
                    }
                    metaStatus.textContent = "Expected output saved to question!";
                }
            } finally {
                saveExpectedBtn.disabled = false;
            }
        });
    }
});
