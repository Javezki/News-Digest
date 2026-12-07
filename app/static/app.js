// Minimal vanilla JS for the News Digest UI. No framework.

async function postJSON(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json()).detail || detail; } catch (e) { /* ignore */ }
    throw new Error(detail);
  }
  return resp.json();
}

// --- Dashboard: run now / delete / enabled toggle -----------------------

document.querySelectorAll(".run-now").forEach(function (btn) {
  btn.addEventListener("click", async function () {
    const id = btn.dataset.id;
    const row = document.getElementById("run-result-" + id);
    const pre = row.querySelector("pre");
    btn.disabled = true;
    row.hidden = false;
    pre.textContent = "Running digest...";
    try {
      const result = await postJSON("/api/prompts/" + id + "/run");
      pre.textContent = "Summary #" + result.summary_id + " created.\n\n" + result.content;
    } catch (err) {
      pre.textContent = "Error: " + err.message;
    } finally {
      btn.disabled = false;
    }
  });
});

document.querySelectorAll(".delete-prompt").forEach(function (btn) {
  btn.addEventListener("click", async function () {
    if (!confirm("Delete this prompt and its summaries?")) return;
    const id = btn.dataset.id;
    try {
      await postJSON("/api/prompts/" + id + "/delete");
      location.reload();
    } catch (err) {
      alert("Delete failed: " + err.message);
    }
  });
});

document.querySelectorAll(".toggle-enabled").forEach(function (box) {
  box.addEventListener("change", async function () {
    try {
      await postJSON("/api/prompts/" + box.dataset.id + "/toggle");
    } catch (err) {
      alert("Toggle failed: " + err.message);
      box.checked = !box.checked;
    }
  });
});

// --- Sources page: exclude toggle + bias inspect ------------------------

document.querySelectorAll(".toggle-excluded").forEach(function (box) {
  box.addEventListener("change", async function () {
    try {
      // Checkbox checked = included; API takes excluded flag.
      await postJSON("/api/sources/" + encodeURIComponent(box.dataset.domain) + "/exclude",
                     { excluded: !box.checked });
    } catch (err) {
      alert("Update failed: " + err.message);
      box.checked = !box.checked;
    }
  });
});

document.querySelectorAll(".assess-bias").forEach(function (btn) {
  btn.addEventListener("click", async function () {
    const domain = btn.dataset.domain;
    const row = document.getElementById("assess-result-" + domain);
    const pre = row.querySelector("pre");
    btn.disabled = true;
    row.hidden = false;
    pre.textContent = "Assessing bias...";
    try {
      const result = await postJSON("/api/sources/" + encodeURIComponent(domain) + "/assess");
      pre.textContent = JSON.stringify(result, null, 2);
    } catch (err) {
      pre.textContent = "Error: " + err.message;
    } finally {
      btn.disabled = false;
    }
  });
});