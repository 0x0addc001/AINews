(() => {
  const prefix = document.body.dataset.prefix || "";
  const AI_CONFIG = window.AINEWS_CHAT_CONFIG || {};
  const AI_BASE = String(AI_CONFIG.apiBaseUrl || "").replace(/\/$/, "");
  const DEFAULT_TOPICS = ["cs.AI", "cs.LG", "cs.CL"];
  const TOPICS = [
    { code: "cs.AI", name: "Artificial Intelligence", desc: "agents, reasoning, planning" },
    { code: "cs.LG", name: "Machine Learning", desc: "models, training, optimization" },
    { code: "cs.CL", name: "Computation & Language", desc: "NLP, LLMs, speech" },
    { code: "cs.CV", name: "Computer Vision", desc: "images, video, perception" },
    { code: "cs.RO", name: "Robotics", desc: "control, manipulation, embodied AI" },
    { code: "cs.NE", name: "Neural & Evolutionary Computing", desc: "neuroevolution, optimization" },
    { code: "stat.ML", name: "Machine Learning (Statistics)", desc: "statistical learning theory" },
  ];
  const STORAGE_KEY = "ainews.topics.v2";

  const readTopics = () => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw === null) return [...DEFAULT_TOPICS];
      const value = JSON.parse(raw);
      return Array.isArray(value) ? value : [];
    } catch {
      return [];
    }
  };
  let selectedTopics = new Set(readTopics());

  const subscribeButton = document.querySelector(".subscribe-open");
  const subscribeModal = document.querySelector("#subscribe-modal");
  const topicGrid = document.querySelector("#topic-grid");
  const subscribeSave = document.querySelector("#subscribe-save");

  const updateSubscribeLabel = () => {
    if (!subscribeButton) return;
    subscribeButton.textContent = "Subscriptions";
  };

  const renderTopics = () => {
    if (!topicGrid) return;
    topicGrid.innerHTML = "";
    for (const topic of TOPICS) {
      const label = document.createElement("label");
      label.className = "topic";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = topic.code;
      input.checked = selectedTopics.has(topic.code);
      label.classList.toggle("is-selected", input.checked);
      input.addEventListener("change", () => {
        if (input.checked) selectedTopics.add(topic.code);
        else selectedTopics.delete(topic.code);
        label.classList.toggle("is-selected", input.checked);
        updateSubscribeLabel();
        updateTopicCount();
      });
      const text = document.createElement("span");
      text.className = "topic-text";
      const code = document.createElement("strong");
      code.textContent = topic.code;
      const name = document.createElement("span");
      name.className = "topic-name";
      name.textContent = topic.name;
      const desc = document.createElement("span");
      desc.className = "topic-desc";
      desc.textContent = topic.desc;
      text.append(code, name, desc);
      label.append(input, text);
      topicGrid.append(label);
    }
  };

  const updateTopicCount = () => {
    const count = document.querySelector("#topic-count");
    if (count) count.textContent = selectedTopics.size ? `${selectedTopics.size} selected` : "None selected";
  };

  const openSubscribe = () => {
    selectedTopics = new Set(readTopics());
    renderTopics();
    updateTopicCount();
    subscribeModal?.classList.add("is-open");
    subscribeModal?.setAttribute("aria-hidden", "false");
  };
  const closeSubscribe = () => {
    subscribeModal?.classList.remove("is-open");
    subscribeModal?.setAttribute("aria-hidden", "true");
  };

  subscribeButton?.addEventListener("click", openSubscribe);
  document.querySelector("#subscribe-close")?.addEventListener("click", closeSubscribe);
  subscribeModal?.addEventListener("click", (event) => {
    if (event.target === subscribeModal) closeSubscribe();
  });
  subscribeSave?.addEventListener("click", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify([...selectedTopics]));
    updateSubscribeLabel();
    updateTopicCount();
    closeSubscribe();
  });
  document.querySelector("#subscribe-cancel")?.addEventListener("click", () => {
    selectedTopics = new Set(readTopics());
    closeSubscribe();
  });
  const rssUrl = document.querySelector("#rss-url");
  if (rssUrl) rssUrl.textContent = new URL(`${prefix}feed.xml`, window.location.href).href;
  document.querySelector("#copy-rss")?.addEventListener("click", async () => {
    const value = rssUrl?.textContent || "";
    try {
      await navigator.clipboard.writeText(value);
      const button = document.querySelector("#copy-rss");
      if (button) {
        button.textContent = "Copied";
        setTimeout(() => { button.textContent = "Copy"; }, 1600);
      }
    } catch {}
  });
  updateSubscribeLabel();

  // --- Paper-grounded chat ---
  const drawer = document.querySelector("#chat-drawer");
  const overlay = document.querySelector("#chat-overlay");
  const tabsEl = document.querySelector("#chat-tabs");
  const chatBody = document.querySelector("#chat-body");
  const form = document.querySelector("#chat-form");
  const input = document.querySelector("#chat-input");
  const closeChat = document.querySelector(".chat-close");
  const chats = new Map();
  let activeId = null;

  const openDrawer = () => {
    drawer?.classList.add("is-open");
    overlay?.classList.add("is-open");
    drawer?.setAttribute("aria-hidden", "false");
    overlay?.setAttribute("aria-hidden", "false");
  };
  const hideDrawer = () => {
    drawer?.classList.remove("is-open");
    overlay?.classList.remove("is-open");
    drawer?.setAttribute("aria-hidden", "true");
    overlay?.setAttribute("aria-hidden", "true");
  };

  const renderTabs = () => {
    if (!tabsEl) return;
    tabsEl.innerHTML = "";
    for (const [id, chat] of chats) {
      const tab = document.createElement("div");
      tab.className = `chat-tab${id === activeId ? " is-active" : ""}`;
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = chat.title;
      button.addEventListener("click", () => activateChat(id));
      const close = document.createElement("button");
      close.type = "button";
      close.className = "chat-tab-close";
      close.textContent = "×";
      close.setAttribute("aria-label", `Close ${chat.title}`);
      close.addEventListener("click", (event) => {
        event.stopPropagation();
        chats.delete(id);
        if (activeId === id) activeId = chats.keys().next().value || null;
        renderTabs();
        renderMessages();
        if (!chats.size) hideDrawer();
      });
      tab.append(button, close);
      tabsEl.append(tab);
    }
  };

  const escapeHtml = (value) => String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

  const renderMarkdown = (value) => {
    const codeBlocks = [];
    let text = escapeHtml(value || "");
    text = text.replace(/```(?:[a-z0-9]+)?\n([\s\S]*?)```/gi, (_, code) => {
      codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
      return `@@CODE${codeBlocks.length - 1}@@`;
    });
    text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
    const lines = text.split("\n");
    const out = [];
    let list = false;
    for (const raw of lines) {
      const line = raw.trimEnd();
      if (/^###\s+/.test(line)) { if (list) { out.push("</ul>"); list = false; } out.push(`<h3>${line.replace(/^###\s+/, "")}</h3>`); }
      else if (/^##\s+/.test(line)) { if (list) { out.push("</ul>"); list = false; } out.push(`<h2>${line.replace(/^##\s+/, "")}</h2>`); }
      else if (/^#\s+/.test(line)) { if (list) { out.push("</ul>"); list = false; } out.push(`<h1>${line.replace(/^#\s+/, "")}</h1>`); }
      else if (/^[-*]\s+/.test(line)) { if (!list) { out.push("<ul>"); list = true; } out.push(`<li>${line.replace(/^[-*]\s+/, "")}</li>`); }
      else if (!line.trim()) { if (list) { out.push("</ul>"); list = false; } }
      else { if (list) { out.push("</ul>"); list = false; } out.push(`<p>${line}</p>`); }
    }
    if (list) out.push("</ul>");
    return out.join("").replace(/@@CODE(\d+)@@/g, (_, index) => codeBlocks[Number(index)] || "");
  };

  const readSSE = async (response, onDelta) => {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf("\n\n")) >= 0) {
        const event = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        for (const line of event.split("\n")) {
          if (!line.startsWith("data:")) continue;
          const raw = line.slice(5).trim();
          if (!raw) continue;
          try {
            const data = JSON.parse(raw);
            if (data.delta) onDelta(data.delta);
          } catch {}
        }
      }
    }
  };

  const renderMessages = () => {
    if (!chatBody) return;
    const chat = chats.get(activeId);
    chatBody.innerHTML = "";
    if (!chat) {
      const empty = document.createElement("p");
      empty.className = "chat-empty";
      empty.textContent = "Open a paper and ask a question. Answers are extracted from the paper text.";
      chatBody.append(empty);
      return;
    }
    for (const message of chat.messages) {
      const bubble = document.createElement("div");
      bubble.className = `message ${message.role}`;
      const text = document.createElement("div");
      text.className = "message-body";
      if (message.role === "assistant") text.innerHTML = renderMarkdown(message.text);
      else text.textContent = message.text;
      bubble.append(text);
      if (message.cite) {
        const cite = document.createElement("small");
        cite.textContent = message.cite;
        bubble.append(cite);
      }
      chatBody.append(bubble);
    }
    chatBody.scrollTop = chatBody.scrollHeight;
  };

  const activateChat = (id) => {
    activeId = id;
    renderTabs();
    renderMessages();
    openDrawer();
    setTimeout(() => input?.focus(), 80);
  };

  const loadPaper = async (chat) => {
    if (chat.paper) return chat.paper;
    const response = await fetch(`${prefix}data/papers/${encodeURIComponent(chat.id)}.json`);
    if (!response.ok) throw new Error("paper data not found");
    chat.paper = await response.json();
    return chat.paper;
  };

  const stopwords = new Set("a an the and or of for to in on with is are was were be been being this that these those what how why when where which who whom can could should would does do did from about into over under than then also more most less least between within without using use used paper authors author study result results method methods propose proposed show shows shown".split(" "));
  const words = (value) => value.toLowerCase().match(/[a-z0-9]+/g)?.filter((word) => word.length > 2 && !stopwords.has(word)) || [];

  const IGNORED_SECTION = /appendix|acknowledg|reference|checklist|prompt|supplement|broader impact|ethics|reproducibility/i;
  const CODE_LIKE = /\{[^}]+\}|DO NOT|Task Description|Setting Description|Main Task|Side Task|system message/i;

  const retrieve = (paper, query) => {
    const terms = words(query);
    if (!terms.length) return null;
    const ranked = [];
    for (const section of paper.sections || []) {
      const heading = section.heading || "Paper";
      if (IGNORED_SECTION.test(heading)) continue;
      const text = section.text || "";
      if (!text || CODE_LIKE.test(text.slice(0, 500))) continue;
      const lower = text.toLowerCase();
      let score = 0;
      for (const term of terms) {
        score += (lower.split(term).length - 1) * 2;
        if (heading.toLowerCase().includes(term)) score += 7;
      }
      if (/method|approach|architecture|experiment|result|finding|contribution/i.test(heading)) score += 2;
      if (score <= 0) continue;
      const sentences = text
        .split(/(?<=[.!?])\s+/)
        .map((sentence) => sentence.trim())
        .filter((sentence) => sentence.length > 40 && sentence.length < 700 && !CODE_LIKE.test(sentence));
      const best = sentences
        .map((sentence) => {
          const sentenceLower = sentence.toLowerCase();
          const hits = terms.reduce((total, term) => total + (sentenceLower.includes(term) ? 1 : 0), 0);
          return { sentence, hits, bonus: /we (propose|present|introduce|show|find|use)|our (method|approach|results)/i.test(sentence) ? 2 : 0 };
        })
        .sort((a, b) => (b.hits * 3 + b.bonus) - (a.hits * 3 + a.bonus))[0];
      if (best && best.hits > 0) {
        ranked.push({ section: { ...section, heading }, score, sentence: best.sentence });
      }
    }
    ranked.sort((a, b) => b.score - a.score);
    return ranked[0] || null;
  };

  const buildContext = (paper, query) => {
    const terms = words(query);
    const sections = (paper.sections || [])
      .filter((section) => !IGNORED_SECTION.test(section.heading || ""))
      .filter((section) => section.text && !CODE_LIKE.test(section.text.slice(0, 500)))
      .map((section) => {
        const lower = `${section.heading || ""} ${section.text}`.toLowerCase();
        const score = terms.reduce((total, term) => total + (lower.split(term).length - 1), 0);
        return { section, score };
      })
      .sort((a, b) => b.score - a.score)
      .slice(0, 6);
    const parts = [
      `Paper: ${paper.title}`,
      `Authors: ${(paper.authors || []).join(", ")}`,
      `Institutions: ${(paper.institutions || []).join(" · ")}`,
      `arXiv: ${paper.url}`,
      `Abstract: ${paper.abstract || ""}`,
      "",
    ];
    for (const { section } of sections) {
      parts.push(`## ${section.heading || "Paper"}\n${section.text}`);
    }
    return parts.join("\n").slice(0, 12000);
  };

  const answerQuestion = async (chat, query) => {
    chat.messages.push({ role: "user", text: query });
    renderMessages();
    const loading = { role: "assistant", text: "Reading the paper…" };
    chat.messages.push(loading);
    renderMessages();
    try {
      const paper = await loadPaper(chat);
      const history = chat.messages
        .filter((message) => !message.loading && message.text)
        .slice(-6)
        .map((message) => ({ role: message.role, content: message.text }));
      let reply = null;
      if (AI_BASE) {
        try {
          const response = await fetch(`${AI_BASE}/chat`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              language: "en",
              mode: "ainews",
              stream: true,
              context: buildContext(paper, query),
              messages: history,
            }),
          });
          if (response.ok && response.body) {
            let received = false;
            await readSSE(response, (delta) => {
              if (!received) {
                loading.loading = false;
                loading.text = "";
                received = true;
              }
              loading.text += delta;
              renderMessages();
            });
            if (received) reply = loading.text.trim() || null;
          }
        } catch (error) {
          reply = null;
        }
      }
      chat.messages.pop();
      if (reply) {
        chat.messages.push({
          role: "assistant",
          text: reply,
          cite: `AI answer grounded in ${paper.title} · ${paper.url}`,
        });
      } else {
        const hit = retrieve(paper, query);
        if (!hit) {
          chat.messages.push({
            role: "assistant",
            text: "I couldn't find a passage about that in the paper. Try naming the method, dataset, metric or section you want to understand.",
          });
        } else {
          chat.messages.push({
            role: "assistant",
            text: `According to the paper, in “${hit.section.heading}”: ${hit.sentence}`,
            cite: `Grounded in ${paper.title} · ${paper.url}`,
          });
        }
      }
    } catch (error) {
      chat.messages.pop();
      chat.messages.push({ role: "assistant", text: "I couldn't load the paper text for this episode." });
    }
    renderMessages();
  };

  for (const button of document.querySelectorAll(".ask-ai")) {
    button.addEventListener("click", () => {
      const id = button.dataset.paper;
      if (!id) return;
      if (!chats.has(id)) {
        chats.set(id, {
          id,
          title: button.dataset.title || id,
          paper: null,
          messages: [{ role: "assistant", text: `What would you like to understand about “${button.dataset.title}”?` }],
        });
      }
      activateChat(id);
    });
  }

  form?.addEventListener("submit", (event) => {
    event.preventDefault();
    const query = input?.value.trim();
    if (!query || !activeId) return;
    input.value = "";
    answerQuestion(chats.get(activeId), query);
  });

  closeChat?.addEventListener("click", hideDrawer);
  overlay?.addEventListener("click", hideDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      hideDrawer();
      closeSubscribe();
    }
  });
})();

  // --- Search past papers ---
  const searchPrefix = document.body.dataset.prefix || "";
  const searchInput = document.querySelector("#site-search");
  const searchResults = document.querySelector("#search-results");
  let searchIndex = null;
  let searchRequest = null;

  const escapeSearchHtml = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[char]));

  const searchText = (entry) => [
    entry.title,
    entry.abstract,
    entry.keywords.join(" "),
    entry.authors.join(" "),
    entry.institutions.join(" "),
    entry.fields.map((field) => `${field.label} ${field.text}`).join(" "),
  ].join(" ").toLowerCase();

  const loadSearchIndex = async () => {
    if (searchIndex) return searchIndex;
    if (searchRequest) return searchRequest;
    searchRequest = fetch(`${searchPrefix}assets/search-index.json`)
      .then((response) => response.ok ? response.json() : { items: [] })
      .then((payload) => {
        searchIndex = payload;
        return payload;
      })
      .catch(() => ({ items: [] }));
    return searchRequest;
  };

  const hideSearch = () => {
    if (!searchResults || !searchInput) return;
    searchResults.classList.remove("is-open");
    searchResults.innerHTML = "";
    searchInput.setAttribute("aria-expanded", "false");
  };

  const showSearchResults = async () => {
    if (!searchInput || !searchResults) return;
    const query = searchInput.value.trim().toLowerCase();
    if (!query) { hideSearch(); return; }
    const data = await loadSearchIndex();
    const terms = query.split(/\s+/).filter(Boolean);
    const ranked = [];
    for (const entry of data.items || []) {
      const haystack = searchText(entry);
      if (!terms.every((term) => haystack.includes(term))) continue;
      const title = entry.title.toLowerCase();
      const keywords = entry.keywords.join(" ").toLowerCase();
      const score = terms.reduce((total, term) => {
        let value = haystack.includes(term) ? 1 : 0;
        if (title.includes(term)) value += 12;
        if (keywords.includes(term)) value += 5;
        return total + value;
      }, 0);
      ranked.push({ entry, score });
    }
    ranked.sort((a, b) => b.score - a.score || b.entry.date.localeCompare(a.entry.date));
    if (!ranked.length) {
      searchResults.innerHTML = `<div class="search-empty">No papers found for “${escapeSearchHtml(searchInput.value.trim())}”.</div>`;
    } else {
      searchResults.innerHTML = ranked.slice(0, 12).map(({ entry }) => {
        const fieldText = entry.fields.map((field) => field.text).join(" ");
        const snippet = (fieldText || entry.abstract || "").slice(0, 190);
        return `<a class="search-result" href="${searchPrefix}${entry.episode_url}#${entry.anchor}">
          <span class="search-result-date">${escapeSearchHtml(entry.date_label)}</span>
          <strong>${escapeSearchHtml(entry.title)}</strong>
          <span class="search-result-snippet">${escapeSearchHtml(snippet)}${snippet.length >= 190 ? "…" : ""}</span>
        </a>`;
      }).join("");
    }
    searchResults.classList.add("is-open");
    searchInput.setAttribute("aria-expanded", "true");
  };

  searchInput?.addEventListener("focus", () => { void loadSearchIndex(); });
  searchInput?.addEventListener("input", () => { void showSearchResults(); });
  searchInput?.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { searchInput.blur(); hideSearch(); }
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest?.(".search-shell")) hideSearch();
  });
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const typing = target instanceof HTMLElement && (
      target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable
    );
    if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      searchInput?.focus();
    }
  });
