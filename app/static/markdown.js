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

function workspacePreviewPath(raw) {
  const m = String(raw || "").match(/^file:\/\/\/workspace\/((?:uploads|artifacts)\/[^#?]+)/);
  if (!m) return null;
  const rel = m[1];
  if (rel.includes("..")) return null;
  return rel;
}

function renderMathNode(tex, displayMode) {
  const el = document.createElement(displayMode ? "div" : "span");
  el.className = displayMode ? "math-block" : "math-inline";
  if (typeof window !== "undefined" && window.katex && typeof window.katex.render === "function") {
    try {
      window.katex.render(tex, el, {
        displayMode,
        throwOnError: false,
        strict: false,
        trust: false,
      });
      return el;
    } catch {
      // fall through to plain text
    }
  }
  el.textContent = displayMode ? `$$${tex}$$` : `$${tex}$`;
  return el;
}

function appendInline(parent, text) {
  const pattern = /(`([^`]+)`|\\\$|\[([^\]]+)\]\(([^)]+)\)|\$\$([^$]+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<!\\)\$(?!\s)((?:\\.|[^$\\`])+?)(?<!\s)\$(?!\d)|\*\*((?:(?!\*\*).)+?)\*\*|\*((?:(?!\*).)+?)\*)/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      parent.append(document.createTextNode(text.slice(last, match.index)));
    }
    if (match[2] !== undefined) {
      const code = document.createElement("code");
      code.textContent = match[2];
      parent.append(code);
    } else if (match[1] === "\\$") {
      parent.append(document.createTextNode("$"));
    } else if (match[3] !== undefined && match[4] !== undefined) {
      const wsPath = workspacePreviewPath(match[4]);
      if (wsPath) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inline-workspace-link";
        btn.dataset.workspacePath = wsPath;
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
      parent.append(renderMathNode(match[5].trim(), true));
    } else if (match[6] !== undefined) {
      parent.append(renderMathNode(match[6].trim(), true));
    } else if (match[7] !== undefined) {
      parent.append(renderMathNode(match[7].trim(), false));
    } else if (match[8] !== undefined) {
      parent.append(renderMathNode(match[8].trim(), false));
    } else if (match[9] !== undefined) {
      const strong = document.createElement("strong");
      appendInline(strong, match[9]);
      parent.append(strong);
    } else if (match[10] !== undefined) {
      const em = document.createElement("em");
      appendInline(em, match[10]);
      parent.append(em);
    }
    last = pattern.lastIndex;
  }
  if (last < text.length) {
    parent.append(document.createTextNode(text.slice(last)));
  }
}

export function renderMarkdown(container, source) {
  container.replaceChildren();
  const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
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
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = codeLines.join("\n");
      pre.append(code);
      container.append(pre);
      continue;
    }

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s+/g, ""))) {
      container.append(document.createElement("hr"));
      i += 1;
      continue;
    }

    // Block math: $$ ... $$ or \[ ... \]
    if (trimmed === "$$" || trimmed === "\\[") {
      const closeTok = trimmed === "$$" ? "$$" : "\\]";
      const mathLines = [];
      i += 1;
      while (i < lines.length && lines[i].trim() !== closeTok) {
        mathLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      container.append(renderMathNode(mathLines.join("\n").trim(), true));
      continue;
    }

    const singleBlockDollar = trimmed.match(/^\$\$(.+)\$\$$/);
    if (singleBlockDollar) {
      container.append(renderMathNode(singleBlockDollar[1].trim(), true));
      i += 1;
      continue;
    }

    const singleBlockBracket = trimmed.match(/^\\\[(.+)\\\]$/);
    if (singleBlockBracket) {
      container.append(renderMathNode(singleBlockBracket[1].trim(), true));
      i += 1;
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const h = document.createElement(`h${heading[1].length}`);
      appendInline(h, heading[2]);
      container.append(h);
      i += 1;
      continue;
    }

    if (line.startsWith("> ")) {
      const bq = document.createElement("blockquote");
      const quoteLines = [];
      while (i < lines.length && lines[i].startsWith("> ")) {
        quoteLines.push(lines[i].slice(2));
        i += 1;
      }
      appendInline(bq, quoteLines.join(" "));
      container.append(bq);
      continue;
    }

    if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
      const ordered = /^\s*\d+\.\s+/.test(line);
      const list = document.createElement(ordered ? "ol" : "ul");
      const itemRe = ordered ? /^\s*\d+\.\s+(.+)$/ : /^\s*[-*]\s+(.+)$/;
      while (i < lines.length && itemRe.test(lines[i])) {
        const m = lines[i].match(itemRe);
        const li = document.createElement("li");
        appendInline(li, m[1]);
        list.append(li);
        i += 1;
      }
      container.append(list);
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1])) {
      const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const table = document.createElement("table");
      const thead = document.createElement("thead");
      const trH = document.createElement("tr");
      for (const hText of headers) {
        const th = document.createElement("th");
        appendInline(th, hText);
        trH.append(th);
      }
      thead.append(trH);
      table.append(thead);
      const tbody = document.createElement("tbody");
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const tr = document.createElement("tr");
        for (const cell of parseRow(lines[i])) {
          const td = document.createElement("td");
          appendInline(td, cell);
          tr.append(td);
        }
        tbody.append(tr);
        i += 1;
      }
      table.append(tbody);
      container.append(table);
      continue;
    }

    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trimStart().startsWith("```") &&
      !/^([-*_])\1{2,}$/.test(lines[i].trim().replace(/\s+/g, "")) &&
      lines[i].trim() !== "$$" &&
      lines[i].trim() !== "\\[" &&
      !/^\$\$(.+)\$\$$/.test(lines[i].trim()) &&
      !/^\\\[(.+)\\\]$/.test(lines[i].trim()) &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !lines[i].startsWith("> ") &&
      !/^\s*([-*]|\d+\.)\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    appendInline(p, paraLines.join(" "));
    container.append(p);
  }
}
