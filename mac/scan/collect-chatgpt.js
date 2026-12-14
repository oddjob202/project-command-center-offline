(async function scanChatGPT({ tools, text }, options) {
  const { workspace, python = "python3", database, inventory, hourly = false, save = false } = options;
  const failure = "Workspace verification failed. Stop and choose Open Codex again in the intended Command Center.";
  if (typeof workspace !== "string" || !/^[0-9a-f]{16}$/.test(workspace) ||
      "folder" in options || "receiver" in options) throw Error(failure);
  const shellQuote = value => "'" + value.replace(/'/g, "'\\''") + "'";
  // Check before listing any history, even when resuming from an inventory.
  // Only the verified scanner can choose the checkpoint and receiver paths.
  const check = await tools.exec_command({
    cmd: shellQuote(python) + " -B scan_library.py --prepare --collector --workspace " + workspace +
      (database ? " --database " + shellQuote(database) : ""),
    max_output_tokens: 2000,
  });
  if (check.exit_code !== 0) throw Error(failure);
  let target;
  try { target = JSON.parse(check.output); } catch { throw Error(failure); }
  if (target?.workspace !== workspace || !target.folder?.startsWith("/") ||
      !target.receiver?.startsWith("/")) throw Error(failure);
  const { folder, receiver } = target;

  const deadline = Date.now() + 45 * 60 * 1000;
  function limited(problem) {
    return problem?.rateLimited || problem?.status === 429 ||
      /rate[ _-]?limit|too many requests|\b429\b/i.test(String(problem?.message ?? problem));
  }

  function unpack(response) {
    if (response.isError) {
      const description = response.content?.find(item => item.type === "text")?.text ?? "";
      const error = new Error("Desktop history request failed.");
      error.rateLimited = limited(description);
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
  const output = folder + "/chatgpt.jsonl";
  const destination = JSON.stringify(output);

  function time(value) {
    const number = Number(value);
    if (Number.isFinite(number) && number > 0) return number < 253402300800 ? number * 1000 : number;
    return typeof value === "string" ? Date.parse(value) || 0 : 0;
  }
  function activity(thread) {
    return time(thread.updatedAt) || time(thread.createdAt);
  }
  function newestFirst(all) {
    const unique = new Map();
    for (const thread of all) {
      if (typeof thread.id !== "string" || !thread.id) throw Error("Invalid history listing.");
      const previous = unique.get(thread.id);
      if (!previous || activity(thread) >= activity(previous)) unique.set(thread.id, thread);
    }
    return [...unique.values()].sort((a, b) => activity(b) - activity(a) ||
      time(b.createdAt) - time(a.createdAt) || a.id.localeCompare(b.id));
  }

  async function checkpoints(threads) {
    const node = await tools.mcp__node_repl__js({
      code: `var pccScanFs = await import("node:fs/promises");
        var pccScanRows = new Map();
        try {
          const file = await pccScanFs.open(${destination}, "r");
          try {
            // Some line readers also split on Unicode separators inside JSON
            // strings. Only the literal LF written by the receiver ends a row.
            let tail = "";
            function remember(line) {
              const row = JSON.parse(line);
              if (row.state === "complete" || row.state === "partial") {
                pccScanRows.set(row.id, [String(row.update_time), row.state === "complete" ? true : row.next_cursor || null]);
              }
            }
            for await (const chunk of file.createReadStream({encoding: "utf8", autoClose: false})) {
              const lines = (tail + chunk).split("\\n");
              tail = lines.pop();
              for (const line of lines) if (line) remember(line);
            }
            if (tail) remember(tail);
          } finally {
            await file.close();
          }
        } catch (error) {
          if (error.code !== "ENOENT") throw error;
        }
        nodeRepl.write("ready");`,
      title: "Checking private scan progress",
    });
    if (node.isError) throw new Error("Private scan staging is unavailable.");
    const done = new Set(), resume = new Map();
    for (let offset = 0; offset < threads.length; offset += 300) {
      const group = threads.slice(offset, offset + 300);
      const pairs = group.map(thread => [thread.id, String(thread.updatedAt)]);
      const check = await tools.mcp__node_repl__js({
        code: `nodeRepl.write(JSON.stringify(${JSON.stringify(pairs)}.map(([id, updated]) => {
          const saved = pccScanRows.get(id);
          return saved?.[0] === updated ? saved[1] : null;
        })));`,
        title: "Matching saved scan checkpoints",
      });
      let saved;
      try { saved = JSON.parse(check.content.find(item => item.type === "text")?.text); } catch {}
      if (check.isError || !Array.isArray(saved) || saved.length !== group.length) throw Error("Reading scan checkpoints failed.");
      group.forEach((item, index) => {
        if (saved[index] === true) done.add(item.id);
        else if (typeof saved[index] === "string" && saved[index]) resume.set(item.id, saved[index]);
      });
    }
    return { done, resume };
  }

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
        if (limited(problem)) {
          rateLimited = true;
          throw Object.assign(new Error("History is rate limited."), { rateLimited: true });
        }
        error = problem;
        await new Promise(resolve => setTimeout(resolve, (attempt + 1) * 400));
      }
    }
    throw error;
  }

  async function read(thread, resumeCursor) {
    const messages = [];
    const row = {
      id: thread.id, title: redact(thread.title ?? ""), update_time: thread.updatedAt,
      create_time: thread.createdAt, is_archived: !!thread.archived, messages, state: "partial", clipped: 0,
    };
    const turns = [];
    const pageTokens = new Set();
    let cursor = resumeCursor, readComplete = false;
    if (cursor) pageTokens.add(cursor);
    try {
      do {
        const page = await request(thread, cursor ? { cursor } : {});
        const batch = [];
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
          batch.push(items);
        }
        turns.push(...batch);
        cursor = page.page?.nextCursor;
        if (page.page?.hasMore && !cursor) throw Error("Missing turn cursor.");
        if (cursor && pageTokens.has(cursor)) throw Error("Repeated turn page.");
        pageTokens.add(cursor);
      } while (cursor);
      readComplete = true;
    } catch (error) {
      // An expired continuation may be retried once from the newest page.
      if (resumeCursor && !turns.length && !error.rateLimited) return read(thread);
      row.state = turns.length ? "partial" : error.rateLimited ? "pending" : "failed";
      if (turns.length && error.rateLimited && cursor) row.next_cursor = cursor;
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
    if (resumeCursor && (readComplete || turns.length)) row.from_cursor = resumeCursor;
    return row;
  }

  async function waitFor(reply, marker) {
    // A large local checkpoint or a busy external drive can take longer than
    // the first tool yield. Keep the same receiver instead of starting another.
    let output = reply.output;
    for (let tries = 0; tries < 5 && reply.session_id && !output.includes(marker) && !output.includes("BUSY"); tries++) {
      reply = await tools.write_stdin({
        session_id: reply.session_id, chars: "", yield_time_ms: 5000, max_output_tokens: 100,
      });
      output += reply.output;
    }
    if (output.includes("BUSY")) throw Error("This library is already syncing.");
    if (!output.includes(marker)) {
      if (reply.session_id) await tools.write_stdin({ session_id: reply.session_id, chars: "CANCEL\n" });
      throw Error("Private scan stream did not finish.");
    }
    return reply;
  }

  async function openStream(path) {
    const pipe = await waitFor(await tools.exec_command({
      cmd: "stty -echo -icanon -ixon -icrnl min 1 time 0 && " +
        "exec " + shellQuote(python) + " -B " + shellQuote(receiver) + " " + shellQuote(path),
      tty: true, yield_time_ms: 1000, max_output_tokens: 300,
    }), "READY");
    if (!pipe.session_id) throw Error("Private scan stream could not start.");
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
    await waitFor(await tools.write_stdin({
      session_id: sessionId, chars: "END\n", yield_time_ms: 1000, max_output_tokens: 150,
    }), "COMPLETE");
  }

  async function saveInventory(threads) {
    const manifest = await openStream(folder + "/inventory.jsonl");
    for (let offset = 0; offset < threads.length; offset += 300) {
      const rows = threads.slice(offset, offset + 300).map(thread => ({
        id: thread.id, title: redact(thread.title ?? ""), update_time: thread.updatedAt,
        create_time: thread.createdAt, is_archived: !!thread.archived, messages: [], state: "pending", clipped: 0,
      }));
      await append(rows, manifest);
    }
    await closeStream(manifest);
  }

  async function saveResults(pipe, totals) {
    await waitFor(await tools.write_stdin({
      session_id: pipe, chars: "FLUSH\n", yield_time_ms: 1000, max_output_tokens: 100,
    }), "SAVED");
    const args = shellQuote(python) + " -B scan_library.py --workspace " + workspace +
      (database ? " --database " + shellQuote(database) : "") +
      " --codex --refresh-images --chatgpt " + shellQuote(output) + " --chatgpt-inventory " + shellQuote(folder + "/inventory.jsonl") +
      " --read-count " + totals.complete + (hourly ? " --hourly" : "") + (rateLimited ? " --rate-limited" : "");
    let job = await tools.exec_command({ cmd: args, yield_time_ms: 30000, max_output_tokens: 1000 });
    let log = job.output;
    while (job.session_id) {
      job = await tools.write_stdin({ session_id: job.session_id, chars: "", yield_time_ms: 30000, max_output_tokens: 1000 });
      log += job.output;
    }
    if (log.includes("Workspace verification failed")) throw Error(failure);
    if (job.exit_code !== 0) throw Error("Local import failed. Checkpoints are saved.");
    const counts = {};
    for (const line of log.trim().split("\n")) {
      const data = JSON.parse(line);
      for (const source of ["chatgpt", "codex", "images"]) {
        if (data[source] && Object.values(data[source]).every(Number.isInteger)) counts[source] = data[source];
      }
    }
    if (!counts.chatgpt || !counts.codex) throw Error("Incomplete local scan report.");
    text(counts);
  }

  const pipe = await openStream(output);
  const totals = { scanned: 0, complete: 0, partial: 0, failed: 0, pending: 0, messages: 0, clipped: 0 };
  try {
    let threads;
    try {
      threads = newestFirst(inventory ?? [...await list(false), ...await list(true)]);
    } catch (error) {
      if (!limited(error)) throw Error("Desktop history listing is incomplete.");
      // Do not replace a good inventory with a partial listing.
      rateLimited = true;
      totals.rateLimited = true;
      totals.listingIncomplete = true;
      if (save) {
        const previous = await tools.exec_command({ cmd: "test -s " + shellQuote(folder + "/inventory.jsonl") });
        if (previous.exit_code === 0) await saveResults(pipe, totals);
      }
      text(totals);
      return totals;
    }
    const { done, resume } = await checkpoints(threads);
    const remaining = threads.filter(thread => !done.has(thread.id));
    text({ discovered: threads.length, remaining: remaining.length, archived: threads.filter(t => t.archived).length });
    await saveInventory(threads);

    // One read at a time. Persist each result before trying the next chat.
    for (const thread of remaining) {
      if (rateLimited || Date.now() >= deadline) break;
      const row = await read(thread, resume.get(thread.id));
      await append([row], pipe);
      totals.scanned++;
      totals[row.state]++;
      totals.messages += row.messages.length;
      totals.clipped += row.clipped;
      if (totals.scanned % 100 === 0) text({ ...totals, previouslyCompleted: done.size, discovered: threads.length });
    }
    totals.rateLimited = rateLimited;
    totals.remaining = remaining.length - totals.complete;
    totals.previouslyCompleted = done.size;
    totals.discovered = threads.length;
    if (save) await saveResults(pipe, totals);
    text(totals);
    return totals;
  } finally {
    await closeStream(pipe);
  }
})
