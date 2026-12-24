function safeUrl(raw) {
  try {
    const parsed = new URL(raw, window.location.origin);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function artifactSlugFromHref(raw) {
  const s = String(raw || "").trim();
  const m1 = s.match(/^artifact:\/\/([a-z0-9-]+)$/i);
  if (m1) return m1[1].toLowerCase();
  const m2 = s.match(/^(?:file:\/\/\/workspace\/)?artifacts\/([a-z0-9-]+)(?:\/data\.json)?$/i);
  if (m2) return m2[1].toLowerCase();
  return null;
}

function appendInline(parent, text, depth = 0) {
  if (!text) return;
  if (depth > 4) {
    parent.append(document.createTextNode(text));
    return;
  }
  const pattern = /(`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\n]+)\)|\*\*([^*\n]+?(?:\*[^*\n]+?)*)\*\*|\*([^*\n]+?)\*)/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match[0].length === 0) {
      pattern.lastIndex += 1;
      continue;
    }
    if (match.index > last) {
      parent.append(document.createTextNode(text.slice(last, match.index)));
    }
    if (match[2] !== undefined) {
      const code = document.createElement("code");
      code.textContent = match[2];
      parent.append(code);
    } else if (match[3] !== undefined && match[4] !== undefined) {
      const slug = artifactSlugFromHref(match[4]);
      if (slug) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inline-artifact-link";
        btn.dataset.artifactSlug = slug;
        btn.textContent = match[3];
        parent.append(btn);
      } else {
        const href = safeUrl(match[4]);
        if (href) {
          const a = document.createElement("a");
          a.href = href;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = match[3];
          parent.append(a);
        } else {
          parent.append(document.createTextNode(match[3]));
        }
      }
    } else if (match[5] !== undefined) {
      const strong = document.createElement("strong");
      appendInline(strong, match[5], depth + 1);
      parent.append(strong);
    } else if (match[6] !== undefined) {
      const em = document.createElement("em");
      appendInline(em, match[6], depth + 1);
      parent.append(em);
    }
    last = pattern.lastIndex;
  }
  if (last < text.length) {
    parent.append(document.createTextNode(text.slice(last)));
  }
}

function isBlockStarter(line) {
  const trimmed = line.trim();
  if (!trimmed) return true;
  if (line.trimStart().startsWith("```")) return true;
  if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s+/g, ""))) return true;
  if (/^#{1,6}\s+/.test(line)) return true;
  if (line.startsWith(">")) return true;
  if (/^\s*([-*]|\d+\.)\s+/.test(line)) return true;
  return false;
}

function copyTextFallback(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => execCopy(text));
  }
  return Promise.resolve(execCopy(text));
}

function execCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.append(ta);
  ta.select();
  try {
    document.execCommand("copy");
  } catch {
    // ignore
  }
  ta.remove();
}

export function renderMarkdown(container, source) {
  container.replaceChildren();
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const startI = i;
    const line = lines[i];
    const trimmed = line.trim();

    if (line.trimStart().startsWith("```")) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trimStart().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      const codeText = codeLines.join("\n");
      const wrap = document.createElement("div");
      wrap.className = "code-block-wrap";
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "code-copy-btn";
      copyBtn.textContent = "Copy";
      copyBtn.setAttribute("aria-label", "Copy code block");
      copyBtn.addEventListener("click", async () => {
        await copyTextFallback(codeText);
        copyBtn.textContent = "Copied ✓";
        window.setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1600);
      });
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = codeText;
      pre.append(code);
      wrap.append(copyBtn, pre);
      container.append(wrap);
      continue;
    }

    if (!trimmed) {
      i += 1;
      continue;
    }

    if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s+/g, ""))) {
      container.append(document.createElement("hr"));
      i += 1;
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const level = Math.min(heading[1].length, 4);
      const h = document.createElement(`h${level}`);
      appendInline(h, heading[2]);
      container.append(h);
      i += 1;
      continue;
    }

    if (line.startsWith(">")) {
      const bq = document.createElement("blockquote");
      const quoteLines = [];
      while (i < lines.length && lines[i].startsWith(">")) {
        quoteLines.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      appendInline(bq, quoteLines.join(" "));
      container.append(bq);
      continue;
    }

    if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
      const ordered = /^\s*\d+\.\s+/.test(line);
      const list = document.createElement(ordered ? "ol" : "ul");
      const itemRe = ordered ? /^\s*\d+\.\s+(.*)$/ : /^\s*[-*]\s+(.*)$/;
      while (i < lines.length && itemRe.test(lines[i])) {
        const m = lines[i].match(itemRe);
        const li = document.createElement("li");
        appendInline(li, m[1]);
        list.append(li);
        i += 1;
      }
      container.append(list);
      if (i <= startI) i = startI + 1;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1])) {
      const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const wrap = document.createElement("div");
      wrap.className = "table-wrapper";
      wrap.tabIndex = 0;
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", "Data table");
      const table = document.createElement("table");
      const thead = document.createElement("thead");
      const trH = document.createElement("tr");
      const plainHeaders = [];
      for (const hText of headers) {
        const th = document.createElement("th");
        th.scope = "col";
        appendInline(th, hText);
        plainHeaders.push((th.textContent || "").trim());
        trH.append(th);
      }
      thead.append(trH);
      table.append(thead);
      const tbody = document.createElement("tbody");
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const tr = document.createElement("tr");
        const cells = parseRow(lines[i]);
        cells.forEach((cell, colIdx) => {
          const td = document.createElement("td");
          if (plainHeaders[colIdx]) td.dataset.label = plainHeaders[colIdx];
          appendInline(td, cell);
          tr.append(td);
        });
        tbody.append(tr);
        i += 1;
      }
      table.append(tbody);
      wrap.append(table);
      container.append(wrap);
      continue;
    }

    const paraLines = [line];
    i += 1;
    while (i < lines.length && !isBlockStarter(lines[i])) {
      if (lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1])) {
        break;
      }
      paraLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    appendInline(p, paraLines.join(" "));
    container.append(p);

    if (i <= startI) i = startI + 1;
  }
}
