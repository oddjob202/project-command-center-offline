(async function scanChatGPT({ tools, text }, {
  folder, receiver = folder + "/receive.py", python = "/usr/bin/python3", inventory, concurrency = 4,
}) {
  function unpack(response) {
    if (response.isError) {
      const description = response.content.find(item => item.type === "text")?.text ?? "";
      const error = new Error("Desktop history request failed.");
      error.rateLimited = /rate limit|too many requests|HTTP 429/i.test(description);
      if (error.rateLimited) rateLimited = true;
      throw error;
    }
    if (response.structuredContent) return response.structuredContent;
    return JSON.parse(response.content.find(item => item.type === "text")?.text ?? "{}");
  }

  async function list(archived) {
    const found = [];
    const cursors = new Set();
    let cursor;
    do {
      const page = unpack(await tools.mcp__codex_app__list_threads({
        source: "chatgpt", mode: "history", limit: 50, archived, ...(cursor ? { cursor } : {}),
      }));
      if (!Array.isArray(page.threads)) throw new Error("Desktop history listing is incomplete.");
      found.push(...page.threads.map(thread => ({ ...thread, archived })));
      cursor = page.nextCursor;
      if (cursor && cursors.has(cursor)) throw new Error("Desktop history listing repeated a page.");
      cursors.add(cursor);
    } while (cursor);
    return found;
  }

  let rateLimited = false;
  const all = inventory ?? (await Promise.all([list(false), list(true)])).flat();
  const threads = [...new Map(all.map(thread => [thread.id, thread])).values()];
  const output = folder + "/chatgpt.jsonl";
  const destination = JSON.stringify(output);
  const node = await tools.mcp__node_repl__js({
    code: `var pccScanFs = await import("node:fs/promises");
      var pccScanRows = new Map();
      try {
        const existing = await pccScanFs.readFile(${destination}, "utf8");
        for (const line of existing.split("\\n")) if (line) {
          const row = JSON.parse(line);
          if (row.state === "complete") pccScanRows.set(row.id, String(row.update_time));
        }
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
      nodeRepl.write("ready");`,
    title: "Checking private scan progress",
  });
  if (node.isError) throw new Error("Private scan staging is unavailable.");
  const done = new Set();
  for (let offset = 0; offset < threads.length; offset += 300) {
    const group = threads.slice(offset, offset + 300);
    const pairs = group.map(thread => [thread.id, String(thread.updatedAt)]);
    const check = await tools.mcp__node_repl__js({
      code: `nodeRepl.write(${JSON.stringify(pairs)}.map(([id, updated]) => pccScanRows.get(id) === updated ? "1" : "0").join(""));`,
      title: "Matching saved scan checkpoints",
    });
    const saved = check.content.find(item => item.type === "text")?.text;
    if (check.isError || saved?.length !== group.length) throw Error("Reading scan checkpoints failed.");
    group.forEach((item, index) => { if (saved[index] === "1") done.add(item.id); });
  }
  const remaining = threads.filter(thread => !done.has(thread.id));
  text({ discovered: threads.length, remaining: remaining.length, archived: threads.filter(t => t.archived).length });

  const patterns = [
    /-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|$)/gi,
    /\b(?:sk-(?:proj-|ant-)?[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{15,}|github_pat_[a-z0-9_]{15,}|xox[baprs]-[a-z0-9-]{12,}|(?:AKIA|ASIA)[0-9A-Z]{16})\b/gi,
    /\beyJ[a-z0-9_-]+\.eyJ[a-z0-9_-]+\.[a-z0-9_-]+\b/gi,
    /\bbearer[ \t]+[a-z0-9_.+/=-]{8,}/gi,
    /\b(?:https?|ssh|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis):\/\/[^\s/@:]+:[^\s/@]+@/gi,
    /\b(?:[a-z0-9]+[-_])*(?:api[-_ ]?key|access[-_ ]?token|refresh[-_ ]?token|client[-_ ]?secret|password|passwd|secret|token)["']?[ \t]*[:=][ \t]*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)/gi,
  ];
  const redact = value => patterns.reduce((current, pattern) =>
    current.replace(pattern, "[redacted]"), value).replace(/\0/g, "");

  function packMessage(item) {
    const content = item.type === "agentMessage" ? item.text : item.type === "userMessage"
      ? item.content?.filter(part => part.type === "text" && typeof part.text === "string").map(part => part.text).join("\n")
      : null;
    if (typeof content !== "string" || !content.trim()) return null;
    const clipped = content.length >= 20000 || /\[truncated\]|\[output truncated\]|… \(truncated\)$/i.test(content.slice(-75));
    return { message: { role: item.type === "userMessage" ? "user" : "assistant", content: redact(content) }, clipped };
  }

  async function request(thread, pagination) {
    if (rateLimited) throw Object.assign(new Error("History is rate limited."), { rateLimited: true });
    let error;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const page = unpack(await tools.mcp__codex_app__read_thread({
          threadId: thread.id, includeTurns: true, includeOutputs: false, maxOutputCharsPerItem: 20000,
          itemLimit: 100, turnLimit: attempt ? 3 : 10, ...pagination,
        }));
        if (!Array.isArray(page.turns)) throw new Error("Thread response omitted turns.");
        return page;
      } catch (problem) {
        if (problem.rateLimited) throw problem;
        error = problem;
        await new Promise(resolve => setTimeout(resolve, (attempt + 1) * 400));
      }
    }
    throw error;
  }

  async function read(thread) {
    const messages = [];
    const row = {
      id: thread.id, title: redact(thread.title ?? ""), update_time: thread.updatedAt,
      create_time: thread.createdAt, is_archived: !!thread.archived, messages, state: "partial", clipped: 0,
    };
    const turns = [];
    const pageTokens = new Set();
    let cursor, readComplete = false;
    try {
      do {
        const page = await request(thread, cursor ? { cursor } : {});
        for (const turn of page.turns) {
          const items = [...(turn.items ?? [])];
          let itemCursor = turn.nextItemCursor;
          const itemTokens = new Set();
          while (itemCursor) {
            if (itemTokens.has(itemCursor)) throw Error("Repeated item page.");
            itemTokens.add(itemCursor);
            const next = await request(thread, { itemCursor });
            const match = next.turns.find(candidate => candidate.id === turn.id);
            if (!match) throw Error("Missing item page.");
            items.push(...(match.items ?? []));
            itemCursor = match.nextItemCursor;
          }
          turns.push(items);
        }
        cursor = page.page?.nextCursor;
        if (page.page?.hasMore && !cursor) throw Error("Missing turn cursor.");
        if (cursor && pageTokens.has(cursor)) throw Error("Repeated turn page.");
        pageTokens.add(cursor);
      } while (cursor);
      readComplete = true;
    } catch (error) {
      row.state = turns.length ? "partial" : error.rateLimited ? "pending" : "failed";
    }
    const seen = new Set();
    for (const items of turns.reverse()) {
      for (const item of items) {
        const result = packMessage(item);
        if (!result || (item.id && seen.has(item.id))) continue;
        if (item.id) seen.add(item.id);
        if (result.clipped) row.clipped++;
        messages.push(result.message);
      }
    }
    if (readComplete) row.state = "complete";
    return row;
  }

  const shellQuote = value => "'" + value.replace(/'/g, "'\\''") + "'";
  async function openStream(path) {
    const pipe = await tools.exec_command({
      cmd: "stty -echo -icanon -ixon -icrnl min 1 time 0\n" +
        "exec " + shellQuote(python) + " -B " + shellQuote(receiver) + " " + shellQuote(path),
      tty: true, yield_time_ms: 1000, max_output_tokens: 300,
    });
    if (!pipe.session_id || !pipe.output.includes("READY")) throw Error("Private scan stream could not start.");
    return pipe.session_id;
  }

  async function append(rows, sessionId) {
    const chunk = rows.map(row => JSON.stringify(row)).join("\n") + "\n";
    for (let start = 0; start < chunk.length;) {
      let end = Math.min(chunk.length, start + 240000);
      if (/^[\uD800-\uDBFF]$/.test(chunk[end - 1])) end--;
      const result = await tools.write_stdin({
        session_id: sessionId, chars: chunk.slice(start, end), yield_time_ms: 10, max_output_tokens: 100,
      });
      if (result.exit_code !== undefined) throw Error("Writing the private scan file failed.");
      start = end;
    }
  }

  async function closeStream(sessionId) {
    const finish = await tools.write_stdin({
      session_id: sessionId, chars: "END\n", yield_time_ms: 1000, max_output_tokens: 150,
    });
    if (!finish.output.includes("COMPLETE")) throw Error("Private scan stream did not finish.");
  }

  const manifest = await openStream(folder + "/inventory.jsonl");
  for (let offset = 0; offset < threads.length; offset += 300) {
    const rows = threads.slice(offset, offset + 300).map(thread => ({
      id: thread.id, title: redact(thread.title ?? ""), update_time: thread.updatedAt,
      create_time: thread.createdAt, is_archived: !!thread.archived, messages: [], state: "pending", clipped: 0,
    }));
    await append(rows, manifest);
  }
  await closeStream(manifest);
  const pipe = await openStream(output);
  const totals = { scanned: 0, complete: 0, partial: 0, failed: 0, pending: 0, messages: 0, clipped: 0 };
  let next = 0;
  let queued = [];
  let writing = Promise.resolve();
  let reported = 0;
  function flush() {
    const page = queued;
    queued = [];
    writing = writing.then(async () => {
      await append(page, pipe);
      for (const row of page) {
        totals.scanned++;
        totals[row.state]++;
        totals.messages += row.messages.length;
        totals.clipped += row.clipped;
      }
      if (totals.scanned - reported >= 100) {
        reported = totals.scanned;
        text({ ...totals, previouslyCompleted: done.size, discovered: threads.length });
      }
    });
    return writing;
  }
  async function worker() {
    while (next < remaining.length && !rateLimited) {
      const index = next++;
      queued.push(await read(remaining[index]));
      if (queued.length >= 8) await flush();
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, remaining.length) }, worker));
  if (queued.length) await flush();
  await writing;
  text({ ...totals, previouslyCompleted: done.size, discovered: threads.length });
  await closeStream(pipe);
  totals.rateLimited = rateLimited;
  totals.remaining = remaining.length - totals.complete;
  text(totals);
  return totals;
})
