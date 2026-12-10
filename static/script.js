// Front-end logic: JSON API calls, page updates without reload.

// The analyzer only exists for logged-in users; guests see the landing page.
var form = document.getElementById("predict-form");
if (!form) { /* landing page: nothing to wire up */ }
else (function () {
var csrfToken = document.querySelector('meta[name="csrf-token"]').content;
var examples = JSON.parse(document.getElementById("example-data").textContent);
var EXAMPLE_FAKE = examples.fake;
var EXAMPLE_REAL = examples.real;
var urlForm = document.getElementById("url-form");
var textBox = document.getElementById("news-text");
var urlBox = document.getElementById("news-url");
var errorBox = document.getElementById("error-box");
var resultBox = document.getElementById("result");
var currentCheckId = null;
var currentText = "";

function updateCharCount() {
  document.getElementById("char-count").textContent =
    textBox.value.length.toLocaleString() + " / 20,000 characters";
}
textBox.addEventListener("input", updateCharCount);
updateCharCount();

// Tabs: paste text OR fetch from a URL.
var tabText = document.getElementById("tab-text");
var tabUrl = document.getElementById("tab-url");
var tabBatch = document.getElementById("tab-batch");
var batchForm = document.getElementById("batch-form");
function showTab(mode) {
  form.hidden = mode !== "text";
  urlForm.hidden = mode !== "url";
  batchForm.hidden = mode !== "batch";
  tabText.classList.toggle("active", mode === "text");
  tabUrl.classList.toggle("active", mode === "url");
  tabBatch.classList.toggle("active", mode === "batch");
}
tabText.addEventListener("click", function () { showTab("text"); });
tabUrl.addEventListener("click", function () { showTab("url"); });
tabBatch.addEventListener("click", function () { showTab("batch"); });

document.getElementById("example-fake").addEventListener("click", function () {
  textBox.value = EXAMPLE_FAKE; updateCharCount(); textBox.focus();
});
document.getElementById("example-real").addEventListener("click", function () {
  textBox.value = EXAMPLE_REAL; updateCharCount(); textBox.focus();
});
document.getElementById("clear-btn").addEventListener("click", function () {
  textBox.value = ""; updateCharCount();
  errorBox.hidden = true; resultBox.hidden = true; textBox.focus();
});

function showError(message) {
  errorBox.textContent = message;
  errorBox.hidden = false;
  resultBox.hidden = true;
}

function setLoading(button, loading) {
  button.disabled = loading;
  button.querySelector(".spinner").hidden = !loading;
  button.querySelector(".btn-label").textContent =
    loading ? "Checking…" : button.dataset.label;
}

function fillWordList(elementId, words) {
  var list = document.getElementById(elementId);
  list.innerHTML = "";
  if (!words || words.length === 0) {
    var empty = document.createElement("li");
    empty.textContent = "(no strong words on this side)";
    list.appendChild(empty);
    return;
  }
  words.forEach(function (item) {
    var li = document.createElement("li");
    li.textContent = item.word + " ";
    var span = document.createElement("span");
    span.className = "score";
    span.textContent = "(" + item.score + ")";
    li.appendChild(span);
    list.appendChild(li);
  });
}

// Highlight influential single words inside the submitted text.
// We build DOM nodes (never innerHTML with user text) to avoid XSS.
function highlightText(text, fakeWords, realWords) {
  var box = document.getElementById("highlighted-text");
  box.innerHTML = "";
  if (!text) { box.hidden = true; return; }

  var fakeSet = {}, realSet = {};
  fakeWords.forEach(function (w) { if (!w.word.includes(" ")) fakeSet[w.word] = true; });
  realWords.forEach(function (w) { if (!w.word.includes(" ")) realSet[w.word] = true; });

  text.split(/(\W+)/).forEach(function (part) {
    var key = part.toLowerCase();
    if (fakeSet[key] || realSet[key]) {
      var mark = document.createElement("mark");
      mark.className = fakeSet[key] ? "hl-fake" : "hl-real";
      mark.textContent = part;
      box.appendChild(mark);
    } else {
      box.appendChild(document.createTextNode(part));
    }
  });
  box.hidden = false;
}

function showResult(data, submittedText) {
  errorBox.hidden = true;
  resultBox.hidden = false;
  currentCheckId = data.id || null;
  currentText = submittedText || "";
  // New verdict: previous web evidence no longer applies.
  document.getElementById("live-check-panel").hidden = true;
  document.getElementById("live-check-results").innerHTML = "";
  document.getElementById("live-check-summary").textContent = "";

  var verdictBox = document.getElementById("verdict-box");
  verdictBox.className = "verdict " + data.verdict;
  document.getElementById("verdict-label").textContent = data.verdict_label;
  document.getElementById("confidence").textContent = data.confidence + "% confidence";

  // Reset to 0 first so the bar animates to the new value.
  var confidenceBar = document.getElementById("confidence-bar");
  confidenceBar.className = "confidence-fill " + data.verdict;
  confidenceBar.style.width = "0%";
  requestAnimationFrame(function () {
    confidenceBar.style.width = data.confidence + "%";
    document.getElementById("real-bar").style.width = data.real_probability + "%";
    document.getElementById("fake-bar").style.width = data.fake_probability + "%";
  });
  document.getElementById("real-pct").textContent = data.real_probability + "%";
  document.getElementById("fake-pct").textContent = data.fake_probability + "%";

  fillWordList("fake-words", data.top_fake_words);
  fillWordList("real-words", data.top_real_words);
  highlightText(submittedText, data.top_fake_words, data.top_real_words);

  var lf = data.linguistic_features || {};
  var grid = document.getElementById("linguistic-grid");
  grid.innerHTML = "";
  [["Avg sentence length", lf.avg_sentence_length + " words"],
   ["Capital letters", lf.capital_letter_ratio + "%"],
   ["Exclamation marks", lf.exclamation_count],
   ["Question marks", lf.question_count],
   ["Unique words", lf.unique_word_ratio + "%"],
   ["Avg word length", lf.avg_word_length]].forEach(function (pair) {
    var cell = document.createElement("div");
    var label = document.createElement("span"); label.textContent = pair[0];
    var value = document.createElement("strong"); value.textContent = pair[1];
    cell.appendChild(label); cell.appendChild(value); grid.appendChild(cell);
  });

  document.getElementById("stats").textContent =
    "Words: " + data.stats.words +
    " · Characters: " + data.stats.characters +
    " · Sentences: " + data.stats.sentences;

  var reportLink = document.getElementById("report-link");
  if (currentCheckId) {
    reportLink.href = "/api/v1/report/" + currentCheckId;
    reportLink.hidden = false;
  } else {
    reportLink.hidden = true;
  }
  document.getElementById("feedback-message").textContent = "";
  resultBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function postJson(url, payload) {
  return fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
    body: JSON.stringify(payload)
  }).then(function (response) {
    return response.json().then(function (data) {
      if (!response.ok) throw new Error(data.error || "Something went wrong.");
      return data;
    });
  });
}

var checkBtn = document.getElementById("check-btn");
checkBtn.dataset.label = "Check News";
form.addEventListener("submit", function (event) {
  event.preventDefault();
  var text = textBox.value.trim();
  if (!text) { showError("Please paste some news text first."); return; }
  setLoading(checkBtn, true);
  postJson("/api/v1/predict", { text: text })
    .then(function (data) { showResult(data, text); refreshPanels(); })
    .catch(function (err) { showError(err.message); })
    .finally(function () { setLoading(checkBtn, false); });
});

var urlBtn = document.getElementById("url-btn");
urlBtn.dataset.label = "Fetch & Check";
urlForm.addEventListener("submit", function (event) {
  event.preventDefault();
  var url = urlBox.value.trim();
  if (!url) { showError("Please paste a news article link first."); return; }
  setLoading(urlBtn, true);
  postJson("/api/v1/predict-url", { url: url })
    .then(function (data) {
      // Show extracted text so the user sees what the model judged.
      textBox.value = data.extracted_text || "";
      updateCharCount();
      showResult(data, data.extracted_text || "");
      refreshPanels();
    })
    .catch(function (err) { showError(err.message); })
    .finally(function () { setLoading(urlBtn, false); });
});

// Live web evidence: separate panel, never changes the model verdict.
// All result text goes through textContent; links are http/https only.
var liveBtn = document.getElementById("live-check-btn");
liveBtn.dataset.label = "Check Live on Web";
function renderLiveCheck(data) {
  var panel = document.getElementById("live-check-panel");
  var summary = document.getElementById("live-check-summary");
  var meta = document.getElementById("live-check-meta");
  var box = document.getElementById("live-check-results");
  panel.hidden = false;
  meta.innerHTML = "";
  box.innerHTML = "";
  document.getElementById("live-check-disclaimer").textContent =
    data.disclaimer || "";

  if (data.status !== "ok") {
    summary.textContent = data.error ||
      "Live check unavailable — check your internet connection and try again.";
    return;
  }
  summary.textContent = data.summary;
  ["Sources found: " + data.total_sources,
   "Trusted outlets: " + data.trusted_count,
   "Fact-checks: " + data.fact_check_count].forEach(function (label) {
    var chip = document.createElement("span");
    chip.textContent = label;
    meta.appendChild(chip);
  });

  if (!data.results.length) {
    var none = document.createElement("p");
    none.className = "small";
    none.textContent = "No matching coverage in the top web results.";
    box.appendChild(none);
    return;
  }
  var chipLabels = { trusted: "Trusted", fact_check: "Fact-check", other: "Other" };
  data.results.forEach(function (item) {
    var card = document.createElement("div");
    card.className = "live-result";
    var head = document.createElement("div");
    head.className = "live-result-head";
    var chip = document.createElement("span");
    chip.className = "source-chip " +
      (item.source_type === "fact_check" ? "fact-check" : item.source_type);
    chip.textContent = chipLabels[item.source_type] || "Other";
    var domain = document.createElement("span");
    domain.className = "domain";
    domain.textContent = item.domain;
    head.appendChild(chip);
    head.appendChild(domain);
    card.appendChild(head);

    if (/^https?:\/\//i.test(item.url || "")) {
      var link = document.createElement("a");
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = item.title;
      card.appendChild(link);
    } else {
      var title = document.createElement("strong");
      title.textContent = item.title;
      card.appendChild(title);
    }
    if (item.snippet) {
      var snippet = document.createElement("p");
      snippet.textContent = item.snippet;
      card.appendChild(snippet);
    }
    box.appendChild(card);
  });
}
liveBtn.addEventListener("click", function () {
  var text = (currentText || textBox.value).trim();
  if (!text) { showError("Please paste some news text first."); return; }
  setLoading(liveBtn, true);
  postJson("/api/v1/live-check", { text: text, check_id: currentCheckId })
    .then(renderLiveCheck)
    .catch(function (err) {
      renderLiveCheck({ status: "unavailable", error: err.message,
        disclaimer: "The model verdict above still stands." });
    })
    .finally(function () { setLoading(liveBtn, false); });
});

// Feedback: stored in SQLite for later analysis (no auto-retraining).
function sendFeedback(correct) {
  if (!currentCheckId) return;
  postJson("/api/v1/feedback", { id: currentCheckId, correct: correct })
    .then(function () {
      document.getElementById("feedback-message").textContent =
        "Thanks — feedback saved.";
      refreshPanels();
    })
    .catch(function (err) {
      document.getElementById("feedback-message").textContent = err.message;
    });
}
document.getElementById("feedback-correct")
  .addEventListener("click", function () { sendFeedback(true); });
document.getElementById("feedback-incorrect")
  .addEventListener("click", function () { sendFeedback(false); });

// History + stats strip, loaded from the API.
function refreshPanels() {
  fetch("/api/v1/stats").then(function (r) { return r.json(); }).then(function (s) {
    document.getElementById("stat-total").textContent = s.total_checks;
    document.getElementById("stat-fake").textContent = s.fake_count;
    document.getElementById("stat-real").textContent = s.real_count;
  }).catch(function () { /* stats are decorative; ignore offline errors */ });

  fetch("/api/v1/history").then(function (r) { return r.json(); }).then(function (data) {
    var list = document.getElementById("history-list");
    list.innerHTML = "";
    if (!data.history.length) {
      list.innerHTML = '<p class="small">No checks yet. Try one of the examples above.</p>';
      return;
    }
    data.history.forEach(function (item) {
      var row = document.createElement("div");
      row.className = "history-item";

      var left = document.createElement("div");
      var title = document.createElement("strong");
      title.textContent = "#" + item.id + " · " + item.confidence + "% confidence" +
        (item.source === "url" ? " · from URL" : "") +
        (item.feedback ? " · marked " + item.feedback : "");
      var snippet = document.createElement("p");
      snippet.textContent = item.text_snippet;
      var when = document.createElement("p");
      when.textContent = new Date(item.created_at).toLocaleString();
      left.appendChild(title); left.appendChild(snippet); left.appendChild(when);

      var badge = document.createElement("span");
      badge.className = "badge " + item.verdict;
      badge.textContent = item.verdict === "fake" ? "Likely Fake" : "Likely Real";

      row.appendChild(left); row.appendChild(badge);
      list.appendChild(row);
    });
  }).catch(function () {
    document.getElementById("history-list").innerHTML =
      '<p class="small">History could not be loaded.</p>';
  });
}
// Batch analysis: upload .txt/.csv, show a results table, offer CSV download.
var batchBtn = document.getElementById("batch-btn");
batchBtn.dataset.label = "Check All";
var lastBatch = null;
batchForm.addEventListener("submit", function (event) {
  event.preventDefault();
  var fileInput = document.getElementById("batch-file");
  if (!fileInput.files.length) { showError("Please choose a .txt or .csv file first."); return; }
  var formData = new FormData();
  formData.append("file", fileInput.files[0]);
  setLoading(batchBtn, true);
  fetch("/api/v1/batch", {
    method: "POST",
    headers: { "X-CSRFToken": csrfToken },
    body: formData
  }).then(function (response) {
    return response.json().then(function (data) {
      if (!response.ok) throw new Error(data.error || "Something went wrong.");
      return data;
    });
  }).then(function (data) {
    lastBatch = data;
    errorBox.hidden = true;
    var box = document.getElementById("batch-results");
    box.innerHTML = "";
    var summary = document.createElement("p");
    summary.textContent = "Checked " + data.total + " items: " +
      data.fake_count + " likely fake, " + data.real_count +
      " likely real, " + data.error_count + " could not be checked.";
    box.appendChild(summary);
    var table = document.createElement("table");
    var head = document.createElement("tr");
    ["#", "Verdict", "Confidence", "Text"].forEach(function (label) {
      var th = document.createElement("th"); th.textContent = label; head.appendChild(th);
    });
    table.appendChild(head);
    data.results.forEach(function (item) {
      var row = document.createElement("tr");
      [item.row, item.error ? "Error" : item.verdict_label,
       item.error ? item.error : item.confidence + "%",
       item.text_snippet].forEach(function (value) {
        var td = document.createElement("td"); td.textContent = value; row.appendChild(td);
      });
      table.appendChild(row);
    });
    box.appendChild(table);
    document.getElementById("batch-download").hidden = false;
    refreshPanels();
  }).catch(function (err) { showError(err.message); })
    .finally(function () { setLoading(batchBtn, false); });
});
document.getElementById("batch-download").addEventListener("click", function () {
  if (!lastBatch) return;
  var lines = ["row,check_id,verdict,confidence_percent,text_snippet,error"];
  lastBatch.results.forEach(function (item) {
    function esc(v) { return '"' + String(v == null ? "" : v).replace(/"/g, '""') + '"'; }
    lines.push([item.row, item.id || "", item.verdict || "",
      item.confidence || "", esc(item.text_snippet), esc(item.error || "")].join(","));
  });
  var blob = new Blob([lines.join("\n")], { type: "text/csv" });
  var link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "batch-results.csv";
  link.click();
  URL.revokeObjectURL(link.href);
});

// Server-rendered result bars use data-width (strict CSP blocks inline styles).
document.querySelectorAll("[data-width]").forEach(function (el) {
  el.style.width = el.dataset.width + "%";
});

document.getElementById("refresh-history").addEventListener("click", refreshPanels);
refreshPanels();
})();
