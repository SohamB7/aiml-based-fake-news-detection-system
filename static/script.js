// Check flow. Text, Link and File tabs work for guests and login;
var form = document.getElementById("predict-form");
if (!form) { /* landing page: nothing to wire up */ }
else (function () {
var csrfToken = document.querySelector('meta[name="csrf-token"]').content;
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
// Shortcut hint shown under the claim box.
textBox.addEventListener("keydown", function (event) {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    form.requestSubmit();
  }
});

// Tabs: paste text OR fetch from a URL.
var tabText = document.getElementById("tab-text");
var tabUrl = document.getElementById("tab-url");
var tabBatch = document.getElementById("tab-batch");
var batchForm = document.getElementById("batch-form");
function showTab(mode) {
  form.hidden = mode !== "text";
  urlForm.hidden = mode !== "url";
  batchForm.hidden = mode !== "batch";
  var shown = mode === "text" ? form : mode === "url" ? urlForm : batchForm;
  shown.classList.remove("panel-in"); void shown.offsetWidth;
  shown.classList.add("panel-in");
  [["text", tabText], ["url", tabUrl], ["batch", tabBatch]].forEach(
    function (pair) {
      pair[1].classList.toggle("active", mode === pair[0]);
      pair[1].setAttribute("aria-selected",
        mode === pair[0] ? "true" : "false");
    });
}
if (tabText) tabText.addEventListener("click", function () { showTab("text"); });
if (tabUrl) tabUrl.addEventListener("click", function () { showTab("url"); });
if (tabBatch) tabBatch.addEventListener("click", function () { showTab("batch"); });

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
  button.classList.toggle("is-loading", loading);
  button.setAttribute("aria-busy", loading ? "true" : "false");
  button.querySelector(".spinner").hidden = !loading;
  button.querySelector(".btn-label").textContent =
    loading ? "Checking news and live sources…" : button.dataset.label;
}

function fillWordList(elementId, words) {
  var list = document.getElementById(elementId);
  list.replaceChildren();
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

// Mark influential words in the submitted text. XSS-safe: the user text is
// only ever added as text nodes / textContent, never via innerHTML.
function highlightText(text, fakeWords, realWords) {
  var box = document.getElementById("highlighted-text");
  box.replaceChildren();
  if (!text) { box.hidden = true; return; }
  function scoreMap(words) {
    var map = {};
    (words || []).forEach(function (w) {
      if (!w.word.includes(" ")) map[w.word.toLowerCase()] = Math.abs(w.score || 0);
    });
    return map;
  }
  var fakeMap = scoreMap(fakeWords), realMap = scoreMap(realWords);
  text.split(/(\W+)/).forEach(function (part) {
    var key = part.toLowerCase();
    var fake = key in fakeMap, real = key in realMap;
    if (fake && real) { fake = fakeMap[key] >= realMap[key]; real = !fake; }
    if (fake || real) {
      var mark = document.createElement("mark");
      mark.className = fake ? "hl-fake" : "hl-real";
      mark.title = fake ? "Leans fake" : "Leans real";
      mark.textContent = part;
      box.appendChild(mark);
    } else {
      box.appendChild(document.createTextNode(part));
    }
  });
  box.hidden = false;
}

// Rating box label for screen readers.
function updateRating(data) {
  var box = document.getElementById("rating-box");
  if (!box) return;
  box.setAttribute("aria-label",
    "Rating: " + data.fake_probability + " percent fake, " +
    data.real_probability + " percent real" +
    (data.uncertain ? ", uncertain" : ""));
}


// Unified result overview: real outputs only, text nodes throughout.
function renderDashboard(data) {
  var lf = data.linguistic_features || {};
  function set(id, value) {
    var el = document.getElementById(id);
    if (el) el.textContent = value == null || value === "" ? "Not available" : String(value);
  }
  set("dash-avg-sentence", lf.avg_sentence_length == null ? null : lf.avg_sentence_length + " words");
  set("dash-avg-word", lf.avg_word_length == null ? null : lf.avg_word_length + " letters");
  set("dash-capitals", lf.capital_letter_ratio == null ? null : lf.capital_letter_ratio + "%");
  set("dash-exclamations", lf.exclamation_count);
  set("dash-unique", lf.unique_word_ratio == null ? null : lf.unique_word_ratio + "%");
  var live = data.live_check || {};
  var results = live.results || [];
  set("dash-sources", live.total_sources);
  set("dash-trusted", live.trusted_count);
  set("dash-fact-checks", live.fact_check_count);
  set("dash-other", results.filter(function (item) {
    return item.source_type === "other";
  }).length);
  set("dash-domains", live.trusted_sources && live.trusted_sources.length
    ? "Trusted domains: " + live.trusted_sources.join(", ") + "."
    : live.status === "ok"
      ? "No trusted domain in the live results."
      : "Live source check unavailable for this result.");
  var combined = data.combined_assessment || {};
  set("dash-cross-label", combined.label);
  set("dash-cross-text", combined.text);
  [["dash-fake-words", data.top_fake_words],
   ["dash-real-words", data.top_real_words]].forEach(function (pair) {
    var list = document.getElementById(pair[0]);
    if (!list) return;
    list.replaceChildren();
    var words = (pair[1] || []).slice(0, 3);
    if (!words.length) {
      var empty = document.createElement("li");
      empty.textContent = "(no strong words on this side)";
      list.appendChild(empty);
      return;
    }
    words.forEach(function (item) {
      var li = document.createElement("li");
      li.textContent = item.word + " ";
      var score = document.createElement("span");
      score.className = "score";
      score.textContent = "(" + item.score + ")";
      li.appendChild(score);
      list.appendChild(li);
    });
  });
}

function showResult(data, submittedText, sourceLabel) {
  errorBox.hidden = true;
  resultBox.hidden = false;
  resultBox.classList.remove("result-in"); void resultBox.offsetWidth;
  resultBox.classList.add("result-in");
  var sourceLine = document.getElementById("result-source");
  if (sourceLine) {
    sourceLine.textContent = sourceLabel || "";
    sourceLine.hidden = !sourceLabel;
  }
  var fetched = document.getElementById("fetched-article");
  if (fetched) {
    var isLink = data.source === "url" || data.article_final_url;
    fetched.hidden = !isLink;
    if (isLink) {
      if (sourceLine) sourceLine.hidden = true;
      document.getElementById("fetched-title").textContent =
        data.article_title || "(no headline found on the page)";
      document.getElementById("fetched-domain").textContent =
        data.article_domain || "";
      document.getElementById("fetched-date").textContent =
        data.article_published_date
          ? " · Published " + data.article_published_date
          : " · No publish date shown on the page";
      var fetchedUrl = document.getElementById("fetched-url");
      var finalUrl = data.article_final_url || "";
      fetchedUrl.textContent = finalUrl;
      fetchedUrl.href = /^https?:\/\//i.test(finalUrl) ? finalUrl : "#";
      var extract = data.article_extract ||
        (submittedText || "").replace(/\s+/g, " ").slice(0, 320);
      document.getElementById("fetched-extract").textContent =
        extract + (extract.length >= 320 ? "…" : "");
    }
  }
  currentCheckId = data.id || null;
  currentText = submittedText || "";
  // Live sources arrive with the verdict: no extra click.
  if (data.live_check) renderLiveCheck(data.live_check, data.combined_assessment, data.person_context);
  renderDashboard(data);

  var verdictBox = document.getElementById("verdict-box");
  verdictBox.className = "verdict stamp-in " + data.verdict + (data.uncertain ? " uncertain" : "");
  document.getElementById("verdict-label").textContent =
    data.uncertain ? "Uncertain - verify live" : data.verdict_label;
  document.getElementById("confidence").textContent = data.uncertain
    ? "model leans " + data.verdict + " at " + data.confidence + "%"
    : data.confidence + "% confidence";
  var uncertainNote = document.getElementById("uncertain-note");
  uncertainNote.hidden = !data.uncertain;
  uncertainNote.textContent = data.uncertainty_reason || "";

  // Reset to 0 first so the bar animates to the new value.
  var confidenceBar = document.getElementById("confidence-bar");
  confidenceBar.className = "confidence-fill " + data.verdict;
  confidenceBar.style.transform = "scaleX(0)";
  requestAnimationFrame(function () {
    confidenceBar.style.transform = "scaleX(" + data.confidence / 100 + ")";
    document.getElementById("real-bar").style.transform =
      "scaleX(" + data.real_probability / 100 + ")";
    document.getElementById("fake-bar").style.transform =
      "scaleX(" + data.fake_probability / 100 + ")";
  });
  document.getElementById("real-pct").textContent = data.real_probability + "%";
  document.getElementById("stacked-real").style.width = data.real_probability + "%";
  document.getElementById("stacked-fake").style.width = data.fake_probability + "%";
  document.getElementById("fake-pct").textContent = data.fake_probability + "%";
  updateRating(data);

  fillWordList("fake-words", data.top_fake_words);
  fillWordList("real-words", data.top_real_words);
  highlightText(submittedText, data.top_fake_words, data.top_real_words);

  document.getElementById("stats").textContent =
    "Words: " + data.stats.words +
    " · Characters: " + data.stats.characters +
    " · Sentences: " + data.stats.sentences;

  var reportLink = document.getElementById("report-link");
  if (reportLink && currentCheckId) {
    reportLink.href = "/api/v1/report/" + currentCheckId;
    reportLink.hidden = false;
  } else if (reportLink) {
    reportLink.hidden = true;
  }
  var feedbackMsg = document.getElementById("feedback-message");
  if (feedbackMsg) feedbackMsg.textContent = "";
  verdictBox.setAttribute("tabindex","-1"); verdictBox.scrollIntoView({block:"start",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"}); verdictBox.focus({preventScroll:true});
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

var fetchError = document.getElementById("fetch-error");
function showFetchError(message) {
  resultBox.hidden = true;  // a failed fetch never shows a verdict
  errorBox.hidden = true;
  document.getElementById("fetch-error-message").textContent = message;
  fetchError.hidden = false;
}
var pasteFallback = document.getElementById("paste-fallback-btn");
if (pasteFallback) pasteFallback.addEventListener("click", function () {
  fetchError.hidden = true;
  showTab("text");
  textBox.focus();
});
var urlBtn = document.getElementById("url-btn");
if (urlBtn) urlBtn.dataset.label = "Fetch & Check";
if (urlForm) urlForm.addEventListener("submit", function (event) {
  event.preventDefault();
  var url = urlBox.value.trim();
  if (!url) { showFetchError("Please paste a news article link first."); return; }
  fetchError.hidden = true;
  setLoading(urlBtn, true);
  postJson("/api/v1/predict-url", { url: url })
    .then(function (data) {
      // Show extracted text so the user sees what the model judged.
      textBox.value = data.extracted_text || "";
      updateCharCount();
      showResult(data, data.extracted_text || "",
        data.article_title ? "From link: " + data.article_title
                           : "From link: " + url);
      refreshPanels();
    })
    .catch(function (err) { showFetchError(err.message); })
    .finally(function () { setLoading(urlBtn, false); });
});

// Person context: verified source snippets only, DOM text nodes.
function renderPersonContext(personContext) {
  var box = document.getElementById("person-context");
  var list = document.getElementById("person-context-list");
  if (!box || !list) return;
  list.innerHTML = "";
  var people = (personContext && personContext.people) || [];
  box.hidden = !people.length;
  document.getElementById("person-context-disclaimer").textContent =
    (personContext && personContext.disclaimer) || "";
  function line(parent, text, url, label) {
    var p = document.createElement("p");
    p.className = "small";
    if (text) p.appendChild(document.createTextNode(text));
    if (url && /^https?:\/\//i.test(url)) {
      var a = document.createElement("a");
      a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
      a.textContent = label || url;
      p.appendChild(a);
    }
    parent.appendChild(p);
  }
  people.forEach(function (person) {
    var card = document.createElement("div");
    card.className = "live-result";
    var name = document.createElement("strong");
    name.textContent = person.name || "";
    card.appendChild(name);
    if (person.description) {
      var desc = document.createElement("p");
      desc.textContent = person.description +
        (person.description_source ? " (" + person.description_source + ")" : "");
      card.appendChild(desc);
    }
    if (person.wikipedia) {
      var snippet = document.createElement("p");
      snippet.textContent = person.wikipedia.snippet || "";
      card.appendChild(snippet);
      line(card, "", person.wikipedia.url, "Wikipedia");
      if (person.wikidata_url) line(card, "", person.wikidata_url, "Wikidata");
    }
    (person.claim_sources || []).forEach(function (source) {
      line(card, (source.source_type === "fact_check" ? "Fact-check: " : "Trusted: "),
           source.url, source.title);
    });
    (person.fact_checks || []).forEach(function (review) {
      line(card, "Fact-check" + (review.publisher ? " by " + review.publisher : "") +
           (review.rating ? ": " + review.rating + ": " : ": "),
           review.url, review.title || review.claim);
    });
    list.appendChild(card);
  });
}

// Live evidence. Never changes the verdict.
function renderLiveCheck(data, combined, personContext) {
  renderPersonContext(personContext || data.person_context);
  var combinedBox = document.getElementById("combined-assessment");
  if (combinedBox && combined) {
    combinedBox.hidden = false;
    document.getElementById("combined-label").textContent = combined.label || "";
    document.getElementById("combined-text").textContent = combined.text || "";
  }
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
      "Live check unavailable - check your internet connection and try again.";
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
    var card = document.createElement("li");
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
// Feedback.
function sendFeedback(correct) {
  if (!currentCheckId) return;
  postJson("/api/v1/feedback", { id: currentCheckId, correct: correct })
    .then(function () {
      document.getElementById("feedback-message").textContent =
        "Thanks - feedback saved.";
      refreshPanels();
    })
    .catch(function (err) {
      document.getElementById("feedback-message").textContent = err.message;
    });
}
var feedbackCorrect = document.getElementById("feedback-correct");
var feedbackIncorrect = document.getElementById("feedback-incorrect");
if (feedbackCorrect) feedbackCorrect.addEventListener("click", function () { sendFeedback(true); });
if (feedbackIncorrect) feedbackIncorrect.addEventListener("click", function () { sendFeedback(false); });

// History + stats strip, loaded from the API.
function refreshPanels() {
  if (!document.getElementById("history-list")) return;
  if (document.getElementById("stat-total")) fetch("/api/v1/stats").then(function (r) { return r.json(); }).then(function (s) {
    document.getElementById("stat-total").textContent = s.total_checks;
    document.getElementById("stat-fake").textContent = s.fake_count;
    document.getElementById("stat-real").textContent = s.real_count;
  }).catch(function () { /* stats are decorative; ignore offline errors */ });

  var historyList = document.getElementById("history-list");
  historyList.setAttribute("aria-busy", "true");
  historyList.replaceChildren();
  for (var i = 0; i < 3; i++) {
    var skeleton = document.createElement("div");
    skeleton.className = "skeleton-row";
    skeleton.setAttribute("aria-hidden", "true");
    ["mid", "", "short"].forEach(function (size) {
      var line = document.createElement("div");
      line.className = "skeleton-line" + (size ? " " + size : "");
      skeleton.appendChild(line);
    });
    historyList.appendChild(skeleton);
  }
  fetch("/api/v1/history").then(function (r) { return r.json(); }).then(function (data) {
    var list = document.getElementById("history-list");
    list.removeAttribute("aria-busy");
    list.innerHTML = "";
    if (!data.history.length) {
      list.innerHTML = '<p class="small">No checks yet. <a href="#analyzer">Check your first news story</a>.</p>';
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
    var list = document.getElementById("history-list");
    list.removeAttribute("aria-busy");
    list.innerHTML = '<p class="small">History could not be loaded.</p>';
  });
}
// Batch file check.
var batchBtn = document.getElementById("batch-btn");
if (batchBtn) batchBtn.dataset.label = "Check File";
var lastBatch = null;
var fileError = document.getElementById("file-error");
function showFileError(message) {
  resultBox.hidden = true;
  errorBox.hidden = true;
  document.getElementById("file-error-message").textContent = message;
  fileError.hidden = false;
}
var batchFileInput = document.getElementById("batch-file");
if (batchFileInput) batchFileInput.addEventListener("change", function () {
  var nameLine = document.getElementById("file-name");
  if (batchFileInput.files.length) {
    var chosen = batchFileInput.files[0];
    nameLine.textContent = "Selected: " + chosen.name + " (" +
      Math.max(1, Math.round(chosen.size / 1024)) + " KB)";
    fileError.hidden = true;
  } else {
    nameLine.textContent = "";
  }
});
if (batchForm) batchForm.addEventListener("submit", function (event) {
  event.preventDefault();
  var fileInput = document.getElementById("batch-file");
  if (!fileInput.files.length) { showFileError("Please choose an article file first."); return; }
  var chosenFile = fileInput.files[0];
  var modeSelectEarly = document.getElementById("file-mode");
  var chosenMode = modeSelectEarly ? modeSelectEarly.value : "single";
  if (chosenMode === "single" && !/\.(txt|pdf|docx)$/i.test(chosenFile.name)) {
    showFileError("For a single article please upload a .txt, .pdf or .docx file. For .csv, choose Batch mode."); return;
  }
  if (chosenMode === "batch" && !/\.(txt|csv)$/i.test(chosenFile.name)) {
    showFileError("For batch mode please upload a .txt or .csv file. PDF and Word files are checked as a single article."); return;
  }
  if (chosenFile.size > 1024 * 1024) {
    showFileError("That file is too large. Please upload at most 1 MB."); return;
  }
  fileError.hidden = true;
  var modeSelect = document.getElementById("file-mode");
  var mode = modeSelect ? modeSelect.value : "batch";
  var formData = new FormData();
  formData.append("file", fileInput.files[0]);
  formData.append("mode", mode);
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
    if (mode === "single") {
      lastBatch = null;
      document.getElementById("batch-results").innerHTML = "";
      document.getElementById("batch-download").hidden = true;
      textBox.value = data.extracted_text || "";
      updateCharCount();
      showResult(data, data.extracted_text || "",
        "From file: " + fileInput.files[0].name);
      refreshPanels();
      return;
    }
    lastBatch = data;
    errorBox.hidden = true;
    var box = document.getElementById("batch-results");
    box.innerHTML = "";
    var summary = document.createElement("p");
    summary.textContent = "Checked " + data.total + " items: " +
      data.fake_count + " likely fake, " + data.real_count +
      " likely real, " + data.error_count + " could not be checked." +
      (data.live_check && data.live_check.reason
        ? " " + data.live_check.reason : "") +
      (data.guest ? " Checked as guest: nothing was saved." : "");
    box.appendChild(summary);
    var failed = data.results.filter(function (item) { return item.error; });
    if (failed.length) {
      var errorList = document.createElement("ul");
      errorList.className = "batch-errors";
      failed.forEach(function (item) {
        var li = document.createElement("li");
        li.textContent = "Row " + item.row + ": " + item.error;
        errorList.appendChild(li);
      });
      box.appendChild(errorList);
    }
    var table = document.createElement("table");
    var head = document.createElement("tr");
    ["#", "Verdict", "Confidence", "Text", "Error"].forEach(function (label, i) {
      var th = document.createElement("th"); th.textContent = label;
      if (i === 0 || i === 2) th.className = "num";
      head.appendChild(th);
    });
    table.appendChild(head);
    data.results.forEach(function (item) {
      var row = document.createElement("tr");
      if (item.error) row.className = "batch-row-error";
      [item.row, item.error ? "Not checked" : item.verdict_label,
       item.error ? "-" : item.confidence + "%",
       item.text_snippet, item.error || ""].forEach(function (value, i) {
        var td = document.createElement("td"); td.textContent = value;
        if (i === 0 || i === 2) td.className = "num";
        row.appendChild(td);
      });
      table.appendChild(row);
    });
    box.appendChild(table);
    document.getElementById("batch-download").hidden = false;
    refreshPanels();
  }).catch(function (err) { showFileError(err.message); })
    .finally(function () { setLoading(batchBtn, false); });
});
var batchDownload = document.getElementById("batch-download");
if (batchDownload) batchDownload.addEventListener("click", function () {
  if (!lastBatch) return;
  var lines = ["row,check_id,verdict,confidence_percent,text_snippet,error"];
  lastBatch.results.forEach(function (item) {
    function esc(v) {
      var text = String(v == null ? "" : v);
      // Spreadsheet formula injection: neutralise leading = + - @
      if (/^[\t\r ]*[=+\-@|%]/.test(text)) text = "'" + text;
      return '"' + text.replace(/"/g, '""') + '"';
    }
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
  el.style.transform = "scaleX(" + (parseFloat(el.dataset.width) || 0) / 100 + ")";
});

var refreshHistory = document.getElementById("refresh-history");
if (refreshHistory) refreshHistory.addEventListener("click", refreshPanels);
refreshPanels();
})();
